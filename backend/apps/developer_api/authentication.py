"""API key authentication for the public API only (docs/contracts/developer-api.md, "Keys").

Dashboard views keep JWT only, and the public views use only this class, so a key never opens
the dashboard and a dashboard token never opens the public API. The key is never logged or put
in an error message.
"""

from dataclasses import dataclass

from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header

from . import keys, throttling
from .models import ApiKey


class InvalidApiKey(exceptions.AuthenticationFailed):
    default_code = "invalid_api_key"
    default_detail = (
        "The API key is missing, wrong or cancelled. Send it as 'Authorization: Bearer <key>'."
    )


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


class ApiKeyAuthentication(BaseAuthentication):
    keyword = b"bearer"

    def authenticate(self, request):
        throttling.check_ip(request)
        parts = get_authorization_header(request).split()
        raw = ""
        if len(parts) == 2 and parts[0].lower() == self.keyword:
            try:
                raw = parts[1].decode("ascii")
            except UnicodeDecodeError:
                raw = ""
        api_key = keys.find_active_key(raw) if raw else None
        if api_key is None:
            throttling.record_failure(request)
            raise InvalidApiKey()
        keys.touch_last_used(api_key)
        return ApiKeyPrincipal(api_key), api_key

    def authenticate_header(self, request) -> str:
        # Makes DRF answer 401 (not 403) and tells clients how to send the key.
        return 'Bearer realm="upchatz-api"'
