from django.conf import settings
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response

from common.email_verification import require_verified_email
from common.roles import Role
from common.routers import UUID_LOOKUP_REGEX
from common.schema import EMAIL_NOT_VERIFIED_403
from common.tenancy import WorkspaceScopedAPIView, WorkspaceScopedGenericViewSet

from . import services, usage
from .models import PhoneNumber, WhatsAppBusinessAccount
from .serializers import (
    EmbeddedSignupSerializer,
    MessagingLimitsSerializer,
    PhoneNumberSerializer,
    RetryRegistrationSerializer,
    SignupConfigSerializer,
    WhatsAppBusinessAccountSerializer,
)

RERUN_ONBOARDING_NOTE = (
    "Runs onboarding again for the whole account: webhooks, then every number that isn't "
    "registered yet. Needs a confirmed email only while the account or one of its numbers hasn't "
    "finished connecting."
)


def _account_queryset():
    return WhatsAppBusinessAccount.objects.prefetch_related("phone_numbers")


def _require_verified_email_to_connect(user, waba: WhatsAppBusinessAccount) -> None:
    """Re-running onboarding finishes connecting an account or number that never went live, which
    needs a confirmed email like Embedded Signup. On a live account it is only maintenance."""
    if services.onboarding_unfinished(waba):
        require_verified_email(user)


class SignupConfigView(WorkspaceScopedAPIView):
    """Public Meta app settings the frontend needs to launch Embedded Signup."""

    queryset = WhatsAppBusinessAccount.objects.all()
    serializer_class = SignupConfigSerializer
    read_role = Role.VIEWER

    @extend_schema(responses={200: SignupConfigSerializer})
    def get(self, request):
        self.membership  # noqa: B018 - resolves the workspace (404 for non-members)
        body = SignupConfigSerializer(
            {
                "app_id": settings.META_APP_ID,
                "config_id": settings.META_EMBEDDED_SIGNUP_CONFIG_ID,
                "graph_api_version": settings.META_GRAPH_API_VERSION,
            }
        ).data
        return Response(body)


class MessagingLimitsView(WorkspaceScopedAPIView):
    """Estimated use of Meta's messaging limit, per business portfolio (every plan, viewer and
    up). An estimate from this workspace's own messages: see docs/contracts/messaging-limits.md.
    Cached for a minute."""

    queryset = PhoneNumber.objects.all()
    serializer_class = MessagingLimitsSerializer
    read_role = Role.VIEWER

    @extend_schema(
        responses={200: MessagingLimitsSerializer},
        description=(
            "Under Meta's current rules a business portfolio can message a limited number of "
            "unique customers outside a customer service window in a moving 24 hours. Meta has "
            "no API for how much is used, so `used` and `remaining` are estimates counted from "
            "this workspace's template messages only."
        ),
    )
    def get(self, request):
        report = usage.messaging_limits(self.workspace)
        return Response(MessagingLimitsSerializer(report).data)


class EmbeddedSignupView(WorkspaceScopedAPIView):
    """Finish Embedded Signup with the code and ids from the frontend's session-info event."""

    queryset = WhatsAppBusinessAccount.objects.all()
    serializer_class = EmbeddedSignupSerializer
    write_role = Role.ADMIN

    @extend_schema(
        request=EmbeddedSignupSerializer,
        responses={201: WhatsAppBusinessAccountSerializer, **EMAIL_NOT_VERIFIED_403},
    )
    def post(self, request):
        require_verified_email(request.user)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        waba = services.complete_embedded_signup(
            workspace=self.workspace,
            user=request.user,
            code=data["code"],
            waba_id=data["waba_id"],
            phone_number_id=data.get("phone_number_id") or None,
            business_id=data.get("business_id") or "",
            coexistence=data.get("coexistence", False),
        )
        body = WhatsAppBusinessAccountSerializer(
            _account_queryset().get(pk=waba.pk), context=self.get_serializer_context()
        ).data
        return Response(body, status=status.HTTP_201_CREATED)


class WhatsAppBusinessAccountViewSet(
    WorkspaceScopedGenericViewSet,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
):
    """Connected WhatsApp Business Accounts. Deleting one disconnects it."""

    queryset = _account_queryset()
    serializer_class = WhatsAppBusinessAccountSerializer
    lookup_value_regex = UUID_LOOKUP_REGEX
    filterset_fields = ("status", "onboarding_status")
    ordering_fields = ("created_at",)
    write_role = Role.ADMIN

    @extend_schema(responses={204: None})
    def destroy(self, request, *args, **kwargs):
        services.disconnect_waba(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=None,
        responses={202: WhatsAppBusinessAccountSerializer, **EMAIL_NOT_VERIFIED_403},
        description=RERUN_ONBOARDING_NOTE,
    )
    @action(detail=True, methods=["post"])
    def resync(self, request, pk=None):
        waba = self.get_object()
        _require_verified_email_to_connect(request.user, waba)
        services.resync_waba(waba)
        waba = self.get_queryset().get(pk=pk)
        return Response(self.get_serializer(waba).data, status=status.HTTP_202_ACCEPTED)


class PhoneNumberViewSet(
    WorkspaceScopedGenericViewSet,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
):
    queryset = PhoneNumber.objects.select_related("waba")
    serializer_class = PhoneNumberSerializer
    lookup_value_regex = UUID_LOOKUP_REGEX
    filterset_fields = ("waba", "registration_status", "quality_rating", "is_default")
    ordering_fields = ("created_at",)
    write_role = Role.ADMIN

    @extend_schema(request=None, responses={200: PhoneNumberSerializer})
    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        phone = services.refresh_phone_number_now(self.get_object())
        return Response(self.get_serializer(phone).data)

    @extend_schema(
        request=RetryRegistrationSerializer,
        responses={
            202: PhoneNumberSerializer,
            **EMAIL_NOT_VERIFIED_403,
            429: OpenApiResponse(
                description=(
                    "`registration_attempts_exceeded`: this number had "
                    f"{services.MAX_REGISTRATION_ATTEMPTS} registration attempts in 72 hours "
                    "(Meta blocks a number after 10). The message says when to try again."
                )
            ),
        },
        description=(
            f"{RERUN_ONBOARDING_NOTE} Send `pin` when Meta refused the PIN "
            "(`last_error_code` 133005): it is sent to Meta and kept only if Meta accepts it."
        ),
    )
    @action(detail=True, methods=["post"], url_path="retry-registration")
    def retry_registration(self, request, pk=None):
        phone = self.get_object()
        serializer = RetryRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        _require_verified_email_to_connect(request.user, phone.waba)
        pin = serializer.validated_data.get("pin") or None
        phone = services.retry_registration(phone, pin=pin)
        return Response(self.get_serializer(phone).data, status=status.HTTP_202_ACCEPTED)

    @extend_schema(request=None, responses={200: PhoneNumberSerializer})
    @action(detail=True, methods=["post"], url_path="set-default")
    def set_default(self, request, pk=None):
        phone = services.set_default_phone_number(self.get_object())
        return Response(self.get_serializer(phone).data)
