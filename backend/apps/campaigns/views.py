"""Campaign API (docs/contracts/wave-2.md)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status as http_status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from common.email_verification import require_verified_email
from common.roles import Role
from common.schema import EMAIL_NOT_VERIFIED_403
from common.tenancy import WorkspaceScopedGenericViewSet

from . import resend, services
from .models import Campaign, CampaignRecipient
from .schema_enums import CAMPAIGN_STATUSES, RECIPIENT_STATUSES
from .serializers import (
    AudiencePreviewSerializer,
    CampaignFailureReasonsSerializer,
    CampaignRecipientSerializer,
    CampaignSerializer,
    CampaignWriteSerializer,
    LaunchCampaignSerializer,
    ResendFailedPreviewSerializer,
    ResendFailedSerializer,
)

CAMPAIGNS_FEATURE_NOTE = (
    " Needs the plan's `campaigns` feature (409 `feature_not_available`, "
    '`details: {"feature": "campaigns"}`).'
)


# ``CampaignRecipient.error_code`` is at most 64 characters.
ERROR_CODE_MAX_LENGTH = 64


def _conflict(description: str) -> dict:
    return {409: OpenApiResponse(description=description)}


def _status_filter(request, allowed) -> str | None:
    value = request.query_params.get("status")
    if value in (None, ""):
        return None
    if value not in allowed:
        raise ValidationError({"status": [f"Use one of: {', '.join(allowed)}."]})
    return value


class CampaignViewSet(WorkspaceScopedGenericViewSet):
    """Bulk template sends to an audience of opted-in contacts."""

    queryset = Campaign.objects.all()
    serializer_class = CampaignSerializer
    lookup_value_converter = "uuid"
    filter_backends: list = []
    read_role = Role.VIEWER
    write_role = Role.ADMIN
    action_roles = {
        "audience_preview": Role.VIEWER,
        # The same role as creating a campaign, for the preview too.
        "resend_failed_preview": Role.ADMIN,
        "resend_failed": Role.ADMIN,
    }

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related("template", "phone_number__waba", "created_by", "resent_from")
        )

    def validated(self, serializer_class, data=None, **kwargs) -> dict:
        serializer = serializer_class(
            data=self.request.data if data is None else data,
            context=self.get_serializer_context(),
            **kwargs,
        )
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def respond(self, campaign: Campaign, status: int = http_status.HTTP_200_OK) -> Response:
        fresh = self.get_queryset().get(pk=campaign.pk)
        return Response(CampaignSerializer(fresh).data, status=status)

    @extend_schema(
        operation_id="campaigns_list",
        parameters=[OpenApiParameter("status", OpenApiTypes.STR, enum=CAMPAIGN_STATUSES)],
        responses=CampaignSerializer(many=True),
    )
    def list(self, request):
        queryset = self.get_queryset()
        if status := _status_filter(request, CAMPAIGN_STATUSES):
            queryset = queryset.filter(status=status)
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(CampaignSerializer(page, many=True).data)

    @extend_schema(
        operation_id="campaigns_create",
        request=CampaignWriteSerializer,
        responses={
            201: CampaignSerializer,
            **_conflict("`feature_not_available`: the plan lacks `campaigns`"),
        },
        description="Create a draft campaign." + CAMPAIGNS_FEATURE_NOTE,
    )
    def create(self, request):
        services.require_campaigns(self.workspace)
        data = self.validated(CampaignWriteSerializer)
        campaign = services.create_campaign(self.workspace, data, actor=request.user)
        return self.respond(campaign, http_status.HTTP_201_CREATED)

    @extend_schema(operation_id="campaigns_retrieve", responses=CampaignSerializer)
    def retrieve(self, request, pk=None):
        return Response(CampaignSerializer(self.get_object()).data)

    @extend_schema(
        operation_id="campaigns_partial_update",
        request=CampaignWriteSerializer,
        responses={
            200: CampaignSerializer,
            **_conflict(
                "`campaign_not_editable`; `resend_draft_locked`: a resend's audience and "
                "template can't change"
            ),
            **EMAIL_NOT_VERIFIED_403,
        },
        description=(
            "Only draft and scheduled campaigns can change (409 campaign_not_editable). Changing "
            "a scheduled one needs a confirmed email, because it decides what is sent. A resend "
            "(`resent_from` set) keeps its audience and template (409 resend_draft_locked)."
        ),
    )
    def partial_update(self, request, pk=None):
        campaign = self.get_object()
        if campaign.status not in Campaign.EDITABLE_STATUSES:
            raise services.CampaignNotEditable()
        if campaign.status == Campaign.Status.SCHEDULED:
            require_verified_email(request.user)
        body = request.data.dict() if hasattr(request.data, "dict") else request.data
        if not isinstance(body, dict):
            raise ValidationError({"non_field_errors": ["Send a JSON object."]})
        # Nested objects (audience, variable_mapping) are replaced as a whole.
        merged = {**services.write_representation(campaign), **body}
        data = self.validated(CampaignWriteSerializer, data=merged)
        campaign = services.update_campaign(campaign, data, changed=set(body))
        return self.respond(campaign)

    @extend_schema(
        operation_id="campaigns_destroy",
        responses={204: None},
        description="Only drafts can be deleted.",
    )
    def destroy(self, request, pk=None):
        services.delete_campaign(self.get_object())
        return Response(status=http_status.HTTP_204_NO_CONTENT)

    @extend_schema(
        operation_id="campaigns_audience_preview_create",
        request=None,
        responses=AudiencePreviewSerializer,
        description="Count who would receive the campaign and who would be skipped.",
    )
    @action(detail=True, methods=["post"], url_path="audience-preview")
    def audience_preview(self, request, pk=None):
        preview = services.audience_preview(self.get_object())
        return Response(AudiencePreviewSerializer(preview).data)

    @extend_schema(
        operation_id="campaigns_launch_create",
        request=LaunchCampaignSerializer,
        responses={
            200: CampaignSerializer,
            **_conflict(
                "`feature_not_available` (the plan lacks `campaigns`, or `scheduled_campaigns` "
                "for a future send), `invalid_campaign_transition`, `template_not_approved`, "
                "`whatsapp_not_connected`, `nothing_to_resend` (a resend none of whose contacts "
                "qualify any more), `resend_number_disconnected` (a resend's number can't send)"
            ),
            **EMAIL_NOT_VERIFIED_403,
        },
        description=(
            "Schedule or start sending. The template must be approved by Meta. A resend checks "
            "its contacts against its family again and drops those that no longer qualify "
            "(`resend_dropped`; docs/contracts/campaign-resend.md)."
            + CAMPAIGNS_FEATURE_NOTE
            + " Scheduling also needs `scheduled_campaigns` "
            '(`details: {"feature": "scheduled_campaigns"}`).'
        ),
    )
    @action(detail=True, methods=["post"])
    def launch(self, request, pk=None):
        campaign = self.get_object()
        require_verified_email(request.user)
        data = self.validated(LaunchCampaignSerializer)
        scheduled_at = data.get("scheduled_at", services.UNSET)
        campaign = services.launch(campaign, actor=request.user, scheduled_at=scheduled_at)
        return self.respond(campaign)

    @extend_schema(
        operation_id="campaigns_pause_create", request=None, responses=CampaignSerializer
    )
    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        return self.respond(services.pause(self.get_object()))

    @extend_schema(
        operation_id="campaigns_resume_create",
        request=None,
        responses={
            200: CampaignSerializer,
            **_conflict(
                "`feature_not_available` (the plan lacks `campaigns`, or `scheduled_campaigns` "
                "to resume into a future schedule), `invalid_campaign_transition`, "
                "`template_not_approved`, `whatsapp_not_connected`"
            ),
            **EMAIL_NOT_VERIFIED_403,
        },
        description=(
            "Continue a paused campaign: it sends now, or goes back to `scheduled` when it never "
            "started and its send time is still ahead." + CAMPAIGNS_FEATURE_NOTE
        ),
    )
    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        campaign = self.get_object()
        require_verified_email(request.user)
        return self.respond(services.resume(campaign))

    @extend_schema(
        operation_id="campaigns_cancel_create", request=None, responses=CampaignSerializer
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self.respond(services.cancel(self.get_object()))

    @extend_schema(
        operation_id="campaigns_recipients_list",
        parameters=[
            OpenApiParameter("status", OpenApiTypes.STR, enum=RECIPIENT_STATUSES),
            OpenApiParameter(
                "error_code",
                OpenApiTypes.STR,
                description="Only recipients with this error code, such as `130429`.",
            ),
        ],
        responses=CampaignRecipientSerializer(many=True),
    )
    @action(detail=True, methods=["get"])
    def recipients(self, request, pk=None):
        campaign = self.get_object()
        queryset = CampaignRecipient.objects.filter(
            workspace=self.workspace, campaign=campaign
        ).select_related("contact")
        if status := _status_filter(request, RECIPIENT_STATUSES):
            queryset = queryset.filter(status=status)
        if error_code := request.query_params.get("error_code"):
            if len(error_code) > ERROR_CODE_MAX_LENGTH:
                raise ValidationError({"error_code": ["Use an error code of up to 64 characters."]})
            queryset = queryset.filter(error_code=error_code)
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(CampaignRecipientSerializer(page, many=True).data)

    @extend_schema(
        operation_id="campaigns_failure_reasons_retrieve",
        responses=CampaignFailureReasonsSerializer,
        description=(
            "How many recipients failed with each error code, over every failed recipient of the "
            "campaign, largest first."
        ),
    )
    @action(detail=True, methods=["get"], url_path="failure-reasons")
    def failure_reasons(self, request, pk=None):
        data = services.failure_reasons(self.get_object())
        return Response(CampaignFailureReasonsSerializer(data).data)

    @extend_schema(
        operation_id="campaigns_resend_failed_preview_retrieve",
        parameters=[
            OpenApiParameter(
                "error_code",
                OpenApiTypes.STR,
                description="Only the contacts that failed with this code. Omitted: every "
                "failed contact.",
            )
        ],
        responses={
            200: ResendFailedPreviewSerializer,
            **_conflict("`invalid_campaign_transition`: the campaign isn't finished or cancelled"),
        },
        description=(
            "Who a resend to failed contacts would include and leave out, by code and reason, "
            "over the campaign's family: its original and every resend of it, each contact by "
            "its latest attempt (docs/contracts/campaign-resend.md). Changes nothing."
        ),
    )
    @action(detail=True, methods=["get"], url_path="resend-failed/preview")
    def resend_failed_preview(self, request, pk=None):
        error_code = request.query_params.get("error_code") or None
        if error_code and len(error_code) > ERROR_CODE_MAX_LENGTH:
            raise ValidationError({"error_code": ["Use an error code of up to 64 characters."]})
        data = resend.preview(self.get_object(), error_code)
        return Response(ResendFailedPreviewSerializer(data).data)

    @extend_schema(
        operation_id="campaigns_resend_failed_create",
        request=ResendFailedSerializer,
        responses={
            201: CampaignSerializer,
            200: OpenApiResponse(
                CampaignSerializer,
                description="The open draft already made for this campaign and code.",
            ),
            **_conflict(
                "`feature_not_available` (the plan lacks `campaigns`), "
                "`invalid_campaign_transition` (not finished or cancelled), `nothing_to_resend`, "
                "`template_not_approved` (the template was deleted), `resend_number_disconnected`"
            ),
        },
        description=(
            "Make a NEW draft with the original's template, number and values for the family's "
            "failed contacts a resend can help (docs/contracts/campaign-resend.md). Its "
            "`resent_from` is the original, also when made from a resend's page. Nothing is "
            "sent: launch the draft as usual. No campaign is changed. A second request for the "
            "same family and code returns the same draft while it is still a draft."
            + CAMPAIGNS_FEATURE_NOTE
        ),
    )
    @action(detail=True, methods=["post"], url_path="resend-failed")
    def resend_failed(self, request, pk=None):
        source = self.get_object()
        data = self.validated(ResendFailedSerializer)
        draft, created = resend.create_draft(
            source, data.get("error_code") or None, actor=request.user
        )
        return self.respond(
            draft, http_status.HTTP_201_CREATED if created else http_status.HTTP_200_OK
        )
