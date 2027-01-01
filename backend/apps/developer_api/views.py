"""Developer API views: the public send request (API key only) and the dashboard's keys and
activity list (JWT only, admin and owner). docs/contracts/developer-api.md."""

from django.db.models import Exists, OuterRef
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import exceptions, mixins, status
from rest_framework.decorators import action
from rest_framework.parsers import JSONParser
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.tenants.models import Membership
from common.roles import Role
from common.routers import UUID_LOOKUP_REGEX
from common.tenancy import WORKSPACE_HEADER, WorkspaceScopedGenericViewSet

from . import keys, services, throttling
from .authentication import ApiKeyAuthentication, ApiKeyPrincipal
from .models import ApiKey, ApiRequest
from .policy import ApiError
from .serializers import (
    DeveloperApiKeyCreatedSerializer,
    DeveloperApiKeyCreateSerializer,
    DeveloperApiKeySerializer,
    DeveloperApiRequestSerializer,
    DeveloperMessageAcceptedSerializer,
    DeveloperMessageRequestSerializer,
)


class WorkspaceHeaderNotAllowed(ApiError):
    default_code = "workspace_header_not_allowed"
    default_detail = (
        f"Don't send {WORKSPACE_HEADER} to the UpChatz API: the API key decides the workspace."
    )


class HasApiKey(BasePermission):
    def has_permission(self, request, view) -> bool:
        return isinstance(request.user, ApiKeyPrincipal)


PUBLIC_ERRORS = {
    400: OpenApiResponse(
        description=(
            "`invalid`, `invalid_phone`, `permission_required`, `marketing_permission_required`, "
            "`workspace_header_not_allowed`, `language_required`, "
            "`template_category_not_supported`, `template_not_supported`, `wrong_value_count`"
        )
    ),
    401: OpenApiResponse(description="`invalid_api_key`"),
    404: OpenApiResponse(description="`template_not_found`, `phone_number_not_found`"),
    409: OpenApiResponse(
        description=(
            "`reference_conflict`, `trial_required`, `plan_ended`, `feature_not_available`, "
            "`template_not_approved`, `whatsapp_not_connected`, `phone_number_not_registered`, "
            "`contact_opted_out`, `quota_exceeded`"
        )
    ),
    429: OpenApiResponse(description="`throttled`; wait `Retry-After` seconds"),
}


class MessageView(APIView):
    """``POST /api/v1/developer/messages/``: send one approved template to one person."""

    authentication_classes = (ApiKeyAuthentication,)
    permission_classes = (HasApiKey,)
    parser_classes = (JSONParser,)
    throttle_classes = ()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if WORKSPACE_HEADER in request.headers:
            raise WorkspaceHeaderNotAllowed()
        throttling.check_key_and_workspace(request.auth)

    @extend_schema(
        operation_id="developer_messages_send",
        request=DeveloperMessageRequestSerializer,
        responses={202: DeveloperMessageAcceptedSerializer, **PUBLIC_ERRORS},
        description=(
            "Send one approved WhatsApp template to one person, from your server only "
            "(`Authorization: Bearer upc_live_…`). Accepted means queued, not delivered. The "
            "same `reference` with the same body returns the first result (`replayed: true`) "
            "and sends nothing; with a different body it is a 409 `reference_conflict`."
        ),
    )
    def post(self, request):
        attempt = services.start(request.auth, None)
        try:
            attempt = services.start(request.auth, request.data)
            serializer = DeveloperMessageRequestSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            result = services.submit(attempt, serializer.validated_data)
        except exceptions.APIException as exc:
            services.log_refusal(attempt, exc)
            raise
        body = DeveloperMessageAcceptedSerializer(result).data
        return Response(body, status=status.HTTP_202_ACCEPTED)


class ApiKeyViewSet(
    WorkspaceScopedGenericViewSet,
    mixins.ListModelMixin,
):
    """The workspace's API keys (admin and owner). Create shows the full key once."""

    queryset = ApiKey.objects.all()
    serializer_class = DeveloperApiKeySerializer
    pagination_class = None
    lookup_value_regex = UUID_LOOKUP_REGEX
    read_role = Role.ADMIN
    write_role = Role.ADMIN
    filter_backends = ()

    def get_queryset(self):
        membership = Membership.objects.filter(
            workspace_id=OuterRef("workspace_id"), user_id=OuterRef("created_by_id")
        )
        return (
            super()
            .get_queryset()
            .select_related("created_by", "cancelled_by")
            .annotate(created_by_is_member=Exists(membership))
            .order_by("-created_at")
        )

    @extend_schema(
        request=DeveloperApiKeyCreateSerializer,
        responses={201: DeveloperApiKeyCreatedSerializer},
        description=(
            "Create a key. The response's `key` is the only time the full key is shown. "
            "409 `api_key_limit` at 10 active keys."
        ),
    )
    def create(self, request):
        serializer = DeveloperApiKeyCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new = keys.create_key(
            self.workspace, name=serializer.validated_data["name"], created_by=request.user
        )
        api_key = self.get_queryset().get(pk=new.api_key.pk)
        body = DeveloperApiKeyCreatedSerializer(api_key, context={"secret": new.secret}).data
        return Response(body, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=None,
        responses={200: DeveloperApiKeySerializer},
        description="Cancel the key now. Cancelling a cancelled key changes nothing.",
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        api_key = self.get_object()
        keys.cancel_key(api_key, by=request.user)
        return Response(DeveloperApiKeySerializer(self.get_queryset().get(pk=api_key.pk)).data)


class ApiRequestViewSet(WorkspaceScopedGenericViewSet, mixins.ListModelMixin):
    """Requests made with the workspace's keys, newest first (admin and owner)."""

    serializer_class = DeveloperApiRequestSerializer
    queryset = ApiRequest.objects.select_related("message")
    read_role = Role.ADMIN
    filter_backends = ()

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "outcome", str, enum=["accepted", "refused"], description="Only these."
            ),
            OpenApiParameter("reference", str, description="Only this reference."),
        ]
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        queryset = super().get_queryset()
        outcome = self.request.query_params.get("outcome")
        if outcome in ApiRequest.Outcome.values:
            queryset = queryset.filter(outcome=outcome)
        reference = self.request.query_params.get("reference")
        if reference:
            queryset = queryset.filter(reference=reference)
        return queryset
