import uuid

from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from apps.whatsapp.models import WhatsAppBusinessAccount
from common.roles import Role
from common.routers import UUID_LOOKUP_REGEX
from common.tenancy import WorkspaceScopedGenericViewSet, WorkspaceScopedMixin

from . import sample_files, samples, services, tasks
from .models import MessageTemplate
from .serializers import (
    MediaSampleSerializer,
    MediaSampleUploadSerializer,
    MessageTemplateSerializer,
    PreviewRequestSerializer,
    PreviewSerializer,
    SyncQueuedSerializer,
    SyncRequestSerializer,
)


class MessageTemplateViewSet(WorkspaceScopedMixin, viewsets.ModelViewSet):
    """WhatsApp message templates of the header workspace.

    Created as local drafts, then submitted to Meta for review. Drafts and rejected templates can
    be edited; everything else is read-only until Meta changes its status.
    """

    queryset = MessageTemplate.objects.select_related("waba", "sample_media")
    serializer_class = MessageTemplateSerializer
    lookup_value_regex = UUID_LOOKUP_REGEX
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    filterset_fields = ("status", "category", "language", "waba")
    search_fields = ("name",)
    ordering_fields = ("created_at",)
    action_roles = {"submit": Role.ADMIN, "preview": Role.VIEWER, "sync": Role.ADMIN}

    def perform_create(self, serializer):
        serializer.instance = services.create_draft(
            workspace=self.workspace, created_by=self.request.user, **serializer.validated_data
        )

    def update(self, request, *args, **kwargs):
        if not self.get_object().is_editable:
            raise services.TemplateNotEditable()
        return super().update(request, *args, **kwargs)

    def perform_update(self, serializer):
        serializer.instance = services.update_template(
            serializer.instance, **serializer.validated_data
        )

    def perform_destroy(self, instance):
        services.delete(instance)

    @extend_schema(request=None, responses={200: MessageTemplateSerializer})
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        """Send a draft or rejected template to Meta for review."""
        template = services.submit(self.get_object())
        return Response(
            MessageTemplateSerializer(template, context=self.get_serializer_context()).data
        )

    @extend_schema(request=PreviewRequestSerializer, responses={200: PreviewSerializer})
    @action(detail=True, methods=["post"])
    def preview(self, request, pk=None):
        """Render the template with body (and header) variables."""
        serializer = PreviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rendered = services.render_preview(
            self.get_object(),
            serializer.validated_data["variables"],
            header_variables=serializer.validated_data["header_variables"],
        )
        return Response(PreviewSerializer(rendered).data)

    @extend_schema(request=SyncRequestSerializer, responses={202: SyncQueuedSerializer})
    @action(detail=False, methods=["post"])
    def sync(self, request):
        """Queue a sync from Meta for one account, or every active account in the workspace."""
        serializer = SyncRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        wabas = WhatsAppBusinessAccount.objects.filter(workspace=self.workspace)
        raw_id = serializer.validated_data.get("waba_id", "").strip()
        if raw_id:
            try:
                wabas = wabas.filter(pk=uuid.UUID(raw_id))
            except ValueError:
                wabas = wabas.filter(waba_id=raw_id)
            waba = wabas.first()
            if waba is None:
                raise exceptions.NotFound("WhatsApp Business Account not found.")
            if not services.is_connected(waba):
                raise services.WabaNotConnected()
            queued = [str(waba.pk)]
        else:
            connected = wabas.filter(status__in=services.CONNECTED_WABA_STATUSES)
            queued = [str(pk) for pk in connected.values_list("pk", flat=True)]

        for waba_pk in queued:
            tasks.sync_waba.delay(waba_pk)
        return Response(
            SyncQueuedSerializer({"queued": queued}).data, status=status.HTTP_202_ACCEPTED
        )


class MediaSampleThrottle(SimpleRateThrottle):
    """Sample uploads each reach Meta: limited per member and per workspace."""

    rate = "30/hour"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class MediaSampleUserThrottle(MediaSampleThrottle):
    scope = "template_samples_user"

    def get_ident(self, request):
        return f"user:{request.user.pk}"


class MediaSampleWorkspaceThrottle(MediaSampleThrottle):
    scope = "template_samples_workspace"
    rate = "60/hour"

    def get_ident(self, request):
        return f"workspace:{request.workspace.pk}"


class MediaSampleViewSet(WorkspaceScopedGenericViewSet):
    """Sample files for Meta's review of templates with an IMAGE, VIDEO or DOCUMENT header.

    The file is checked (type from its content, size per format) and passed to Meta's Resumable
    Upload API. The returned ``header_handle`` goes into the header's ``example.header_handle``.
    A private copy is kept as a workspace file (``media_id``); saved with the template as
    ``sample_media_id``, senders may choose to send it. Nothing is sent by default.
    """

    serializer_class = MediaSampleUploadSerializer
    parser_classes = (MultiPartParser, FormParser)
    filter_backends: list = []
    # Same role as creating a template.
    write_role = Role.ADMIN
    throttle_classes = (MediaSampleUserThrottle, MediaSampleWorkspaceThrottle)

    @extend_schema(
        operation_id="templates_media_samples_create",
        request={"multipart/form-data": MediaSampleUploadSerializer},
        responses={201: MediaSampleSerializer},
    )
    def create(self, request):
        """Upload a sample for a media header's review."""
        try:
            length = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if length > samples.LARGEST + samples.REQUEST_OVERHEAD:
            raise samples.SampleFileTooLarge(
                f"This file is too big. A sample can be up to {samples.LARGEST // samples.MB} MB."
            )
        # The ASGI wrapper (common.upload_limits) refuses an oversized body before Django copies it;
        # this stops multipart parsing past the cap too (WSGI, tests, a missing wrapper).
        limiter = samples.SampleSizeLimitHandler(request._request, max_bytes=samples.LARGEST)
        request._request.upload_handlers.insert(0, limiter)

        serializer = MediaSampleUploadSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        if limiter.exceeded:
            raise samples.SampleFileTooLarge(
                f"This file is too big. A sample can be up to {samples.LARGEST // samples.MB} MB."
            )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        result = samples.upload_sample(
            data["waba"], data["file"], header_format=data["header_format"]
        )
        asset = sample_files.keep(
            workspace=self.workspace,
            upload=data["file"],
            mime_type=result["mime_type"],
            uploaded_by=request.user,
        )
        result["media_id"] = asset.pk if asset else None
        result["file_name"] = asset.file_name if asset else data["file"].name
        return Response(MediaSampleSerializer(result).data, status=status.HTTP_201_CREATED)
