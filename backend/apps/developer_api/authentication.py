"""API key authentication for the public API only (docs/contracts/developer-api.md, "Keys").

Dashboard views keep JWT only, and the public views use only this class, so a key never opens
the dashboard and a dashboard token never opens the public API. The key is never logged or put
in an error message. What happened is left on the request (``auth_state``) for the request log.
"""

from dataclasses import dataclass, field
from urllib.parse import unquote_plus

from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header

from . import keys, throttling
from .client_ip import client_ip
from .models import ApiKey
from .policy import ApiError


class InvalidApiKey(exceptions.AuthenticationFailed):
    default_code = "invalid_api_key"
    default_detail = (
        "The API key is missing, wrong or cancelled. Send it as 'Authorization: Bearer <key>'."
    )


class ApiKeyInWrongPlace(ApiError):
    default_code = "api_key_in_wrong_place"
    default_detail = (
        "Send the API key only in the Authorization header, never in the URL or the body. If "
        "the key was in a URL, cancel it in UpChatz and create a new one."
    )


@dataclass
class AuthState:
    """What authentication found, for the request log (never the key itself)."""

    ip: str = ""  # "" when the address is unknown
    reason: str = ""  # a keys.* reason, "ip_blocked" or "key_in_wrong_place"
    api_key: ApiKey | None = None  # usable, or cancelled (reason keys.CANCELLED)
    extra: dict = field(default_factory=dict)


def auth_state(request) -> AuthState:
    django_request = getattr(request, "_request", request)
    state = getattr(django_request, "developer_api_auth", None)
    if state is None:
        state = AuthState(ip=client_ip(django_request))
        django_request.developer_api_auth = state
    return state


@dataclass(frozen=True, slots=True)
class ApiKeyPrincipal:
    """``request.user`` on the public API: the key, never a dashboard user."""

    api_key: ApiKey

    is_authenticated = True
    is_anonymous = False
    is_active = True
    is_staff = False
    is_superuser = False

    @property
    def workspace(self):
        return self.api_key.workspace

    @property
    def pk(self):
        return None


def key_in_wrong_place(request) -> bool:
    """A key-like value in the URL query or the body (checked on the raw bytes)."""
    django_request = getattr(request, "_request", request)
    query = unquote_plus(django_request.META.get("QUERY_STRING", "") or "")
    if keys.KEY_PREFIX in query:
        return True
    try:
        body = django_request.body
    except Exception:
        return False
    return keys.KEY_PREFIX.encode() in body


class ApiKeyAuthentication(BaseAuthentication):
    keyword = b"bearer"

    def authenticate(self, request):
        """The key first: a valid key goes on whatever its IP did (junk keys from a shared IP
        never block it) and is counted against its per-minute limits straight away, so every
        later refusal is rate limited too. Only failed lookups meet the failed-key limit per IP."""
        state = auth_state(request)
        parts = get_authorization_header(request).split()
        raw = ""
        if len(parts) == 2 and parts[0].lower() == self.keyword:
            try:
                raw = parts[1].decode("ascii")
            except UnicodeDecodeError:
                raw = "?"
        elif parts:
            raw = "?"  # some other scheme or shape: not an UpChatz key
        api_key, reason = keys.lookup(raw)
        state.api_key, state.reason = api_key, reason
        if reason == keys.OK:
            throttling.check_key_and_workspace(api_key)
            if key_in_wrong_place(request):
                raise ApiKeyInWrongPlace()
            keys.touch_last_used(api_key, state.ip)
            return ApiKeyPrincipal(api_key), api_key

        try:
            throttling.check_ip(request)
        except throttling.RateLimited:
            if api_key is None:
                state.reason = "ip_blocked"
            raise
        throttling.record_failure(request)
        if key_in_wrong_place(request):
            if api_key is None:
                state.reason = "key_in_wrong_place"
            raise ApiKeyInWrongPlace()
        raise InvalidApiKey()

    def authenticate_header(self, request) -> str:
        # Makes DRF answer 401 (not 403) and tells clients how to send the key.
        return 'Bearer realm="upchatz-api"'
