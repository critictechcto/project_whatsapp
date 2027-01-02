"""Developer API views: the public send request (API key only) and the dashboard's keys,
activity list and settings (JWT only, admin and owner, checked on the server on every request).
docs/contracts/developer-api.md."""

import logging
import time
import uuid

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef
from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import exceptions, mixins, status
from rest_framework.decorators import action
from rest_framework.parsers import JSONParser
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.tenants.models import Membership
from common.roles import Role
from common.routers import UUID_LOOKUP_REGEX
from common.tenancy import WORKSPACE_HEADER, WorkspaceScopedAPIView, WorkspaceScopedGenericViewSet

from . import client_ip, keys, request_log, services, throttling
from .authentication import ApiKeyAuthentication, ApiKeyPrincipal, auth_state
from .models import DEFAULT_DAILY_LIMIT, MAX_DAILY_LIMIT, ApiKey, ApiRequest
from .policy import ApiError
from .serializers import (
    DeveloperApiKeyCreatedSerializer,
    DeveloperApiKeyCreateSerializer,
    DeveloperApiKeySerializer,
    DeveloperApiRequestSerializer,
    DeveloperApiSettingsSerializer,
    DeveloperMessageAcceptedSerializer,
    DeveloperMessageRequestSerializer,
)

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 16 * 1024
NO_STORE = "no-store"


class WorkspaceHeaderNotAllowed(ApiError):
    default_code = "workspace_header_not_allowed"
    default_detail = (
        f"Don't send {WORKSPACE_HEADER} to the UpChatz API: the API key decides the workspace."
    )


class RequestTooLarge(ApiError):
    status_code = 413
    default_code = "request_too_large"
    default_detail = f"The request body can be at most {MAX_BODY_BYTES // 1024} KB."


class LengthRequired(ApiError):
    status_code = 411
    default_code = "length_required"
    default_detail = "Send a Content-Length header with the request body."


class ServerError(ApiError):
    status_code = 500
    default_code = "server_error"
    default_detail = (
        "Something went wrong on our side. Send the same request again with the same reference; "
        "it never sends twice."
    )


class JsonOnly(exceptions.UnsupportedMediaType):
    default_code = "unsupported_media_type"

    def __init__(self):
        super().__init__("", detail="Send the body as JSON with 'Content-Type: application/json'.")


class HasApiKey(BasePermission):
    def has_permission(self, request, view) -> bool:
        return isinstance(request.user, ApiKeyPrincipal)


PUBLIC_ERRORS = {
    400: OpenApiResponse(
        description=(
            "`invalid`, `invalid_phone`, `permission_required`, `marketing_permission_required`, "
            "`workspace_header_not_allowed`, `api_key_in_wrong_place`, `language_required`, "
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
    411: OpenApiResponse(description="`length_required`"),
    413: OpenApiResponse(description="`request_too_large`"),
    415: OpenApiResponse(description="`unsupported_media_type`"),
    429: OpenApiResponse(description="`throttled` or `daily_limit_reached`; see `Retry-After`"),
}


def _declared_size(django_request) -> int | None:
    raw = django_request.META.get("CONTENT_LENGTH") or ""
    try:
        return int(raw) if raw else None
    except ValueError:
        return None


class MessageView(APIView):
    """``POST /api/v1/developer/messages/``: send one approved template to one person."""

    authentication_classes = (ApiKeyAuthentication,)
    permission_classes = (HasApiKey,)
    parser_classes = (JSONParser,)
    throttle_classes = ()

    def dispatch(self, request, *args, **kwargs):
        self.request_id = uuid.uuid4()
        self.started = time.monotonic()
        self.attempt = None
        self.result = None
        self.auth_info = auth_state(request)
        self.auth_info.extra["request_id"] = self.request_id
        return super().dispatch(request, *args, **kwargs)

    def initial(self, request, *args, **kwargs):
        # Before anything reads the body: a body without a declared size (chunked) is refused,
        # and a declared size over the limit is never read.
        django_request = request._request
        size = _declared_size(django_request)
        if request.method == "POST" and size is None:
            raise LengthRequired()
        if size is not None and size > MAX_BODY_BYTES:
            raise RequestTooLarge()
        if size and len(django_request.body) > MAX_BODY_BYTES:
            raise RequestTooLarge()
        # Authentication checks the key, then its per-minute limits, before anything else.
        super().initial(request, *args, **kwargs)
        if WORKSPACE_HEADER in request.headers:
            raise WorkspaceHeaderNotAllowed()
        media_type = (request.content_type or "").split(";", 1)[0].strip().lower()
        if request.method == "POST" and media_type != "application/json":
            raise JsonOnly()

    @extend_schema(
        operation_id="developer_messages_send",
        request=DeveloperMessageRequestSerializer,
        responses={202: DeveloperMessageAcceptedSerializer, **PUBLIC_ERRORS},
        description=(
            "Send one approved WhatsApp template to one person, from your server only "
            "(`Authorization: Bearer upc_live_…`). Accepted means queued, not delivered. The "
            "same `reference` with the same body returns the first result (`replayed: true`) "
            "and sends nothing; with a different body it is a 409 `reference_conflict`. Every "
            "response has an `X-Request-Id` header; errors repeat it in `details.request_id`."
        ),
    )
    def post(self, request):
        self.attempt = services.start(request.auth, None, self.request_id)
        self.attempt = services.start(request.auth, request.data, self.request_id)
        serializer = DeveloperMessageRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.result = services.submit(self.attempt, serializer.validated_data)
        body = DeveloperMessageAcceptedSerializer(
            services.accepted_body(self.result, self.attempt)
        ).data
        return Response(body, status=status.HTTP_202_ACCEPTED)

    def handle_exception(self, exc):
        """JSON nested too deeply is a 400; any other unexpected error still answers with the
        envelope, ``X-Request-Id`` and a log row (it is logged, without the key or the body)."""
        if isinstance(exc, RecursionError):
            exc = exceptions.ParseError("The JSON is nested too deeply.")
        elif not isinstance(exc, exceptions.APIException | Http404 | PermissionDenied):
            logger.exception("Developer API request %s failed", self.request_id)
            exc = ServerError()
        return super().handle_exception(exc)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        request_id = str(self.request_id)
        response["X-Request-Id"] = request_id
        response["Cache-Control"] = NO_STORE
        data = getattr(response, "data", None)
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            details = error.get("details")
            if details is None:
                error["details"] = {"request_id": request_id}
            elif isinstance(details, dict):
                details["request_id"] = request_id
        request_log.record(
            request=request,
            response=response,
            state=self.auth_info,
            attempt=self.attempt,
            result=self.result,
            started=self.started,
        )
        return response


class KeyCreateThrottle(SimpleRateThrottle):
    """Key creates per workspace (20 an hour): each sends an email to every owner and admin.
    Fails open if the cache is down (the caller is a signed-in owner or admin)."""

    scope = "developer_api_key_create"
    default_rate = "20/hour"

    def get_rate(self):
        return self.THROTTLE_RATES.get(self.scope, self.default_rate)

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": f"workspace:{view.workspace.pk}"}

    def allow_request(self, request, view):
        try:
            return super().allow_request(request, view)
        except Exception as exc:
            logger.warning("Developer API key throttle unavailable: %s", type(exc).__name__)
            return True


class NoStoreMixin:
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = NO_STORE
        return response


class ApiKeyViewSet(NoStoreMixin, WorkspaceScopedGenericViewSet, mixins.ListModelMixin):
    """The workspace's API keys (admin and owner). Create shows the full key once."""

    queryset = ApiKey.objects.all()
    serializer_class = DeveloperApiKeySerializer
    pagination_class = None
    lookup_value_regex = UUID_LOOKUP_REGEX
    read_role = Role.ADMIN
    write_role = Role.ADMIN
    filter_backends = ()

    def get_throttles(self):
        return [KeyCreateThrottle()] if self.action == "create" else []

    def get_queryset(self):
        membership = Membership.objects.filter(
            workspace_id=OuterRef("workspace_id"), user_id=OuterRef("created_by_id")
        )
        return (
            super()
            .get_queryset()
            .select_related("created_by", "cancelled_by")
            .annotate(
                created_by_is_member=Exists(membership),
                created_by_is_admin=Exists(membership.filter(role__in=(Role.OWNER, Role.ADMIN))),
            )
            .order_by("-created_at")
        )

    @extend_schema(
        request=DeveloperApiKeyCreateSerializer,
        responses={201: DeveloperApiKeyCreatedSerializer},
        description=(
            "Create a key. The response's `key` is the only time the full key is shown "
            "(`Cache-Control: no-store`). 409 `api_key_limit` at 10 active keys. Every owner and "
            "admin is emailed (never the key)."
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
        description=(
            "Cancel the key now; its messages still queued are not sent. Cancelling a cancelled "
            "key changes nothing."
        ),
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        api_key = self.get_object()
        keys.cancel_key(api_key, by=request.user)
        return Response(DeveloperApiKeySerializer(self.get_queryset().get(pk=api_key.pk)).data)


def _ip_filter_value(value: str) -> str:
    """The stored form of an IP filter: ``unknown`` is the empty address, an address is
    normalised like the logged one (``2001:DB8::1`` finds ``2001:db8::1``)."""
    text = value.strip()[:45]
    if text.lower() == throttling.UNKNOWN_IP:
        return client_ip.UNKNOWN
    if text.lower() == request_log.OTHER_IP:
        return request_log.OTHER_IP
    return client_ip.single_address(text) or text


class ApiRequestViewSet(NoStoreMixin, WorkspaceScopedGenericViewSet, mixins.ListModelMixin):
    """The workspace's request log, newest first (admin and owner)."""

    serializer_class = DeveloperApiRequestSerializer
    queryset = ApiRequest.objects.select_related("message").filter(stripped=False)
    read_role = Role.ADMIN
    write_role = Role.ADMIN
    filter_backends = ()

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "outcome", str, enum=list(ApiRequest.Outcome.values), description="Only these."
            ),
            OpenApiParameter("reference", str, description="Only this reference."),
            OpenApiParameter("key", str, description="Only this key (id)."),
            OpenApiParameter(
                "ip",
                str,
                description=(
                    "Only this IP address (exact), `unknown` for requests whose address couldn't "
                    "be confirmed, or `other` for folded rows."
                ),
            ),
        ]
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        queryset = super().get_queryset()
        params = self.request.query_params
        outcome = params.get("outcome")
        if outcome in ApiRequest.Outcome.values:
            queryset = queryset.filter(outcome=outcome)
        if reference := params.get("reference"):
            queryset = queryset.filter(reference=reference[:100])
        if key := params.get("key"):
            try:
                queryset = queryset.filter(api_key_id=uuid.UUID(key))
            except ValueError:
                queryset = queryset.none()
        if ip := params.get("ip"):
            queryset = queryset.filter(ip=_ip_filter_value(ip))
        return queryset


class ApiSettingsView(NoStoreMixin, WorkspaceScopedAPIView):
    """The workspace's developer API settings: the daily cap (admin and owner)."""

    serializer_class = DeveloperApiSettingsSerializer
    read_role = Role.ADMIN
    write_role = Role.ADMIN

    def _body(self):
        row = services.workspace_settings(self.workspace)
        return DeveloperApiSettingsSerializer(
            {
                "daily_limit": row.daily_limit,
                "daily_limit_default": DEFAULT_DAILY_LIMIT,
                "daily_limit_max": MAX_DAILY_LIMIT,
                "accepted_last_24h": services.accepted_last_24h(self.workspace),
            }
        ).data

    @extend_schema(responses={200: DeveloperApiSettingsSerializer})
    def get(self, request):
        return Response(self._body())

    @extend_schema(
        request=DeveloperApiSettingsSerializer, responses={200: DeveloperApiSettingsSerializer}
    )
    def patch(self, request):
        serializer = DeveloperApiSettingsSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        if "daily_limit" in serializer.validated_data:
            services.set_daily_limit(self.workspace, serializer.validated_data["daily_limit"])
        return Response(self._body())
