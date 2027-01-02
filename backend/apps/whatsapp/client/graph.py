"""Real Graph API client over httpx.

Keep method signatures identical to ``GraphClient`` (enforced by the contract test). Tokens,
app secrets and ``appsecret_proof`` values never appear in logs, exception messages or reprs.
"""

import hashlib
import hmac
import re
from typing import Any
from urllib.parse import urlsplit

import httpx
from django.conf import settings

from ..limits import LIMIT_FIELD
from .base import JSON
from .errors import (
    GraphAPIError,
    InvalidParameterError,
    NetworkError,
    NeverSentError,
    TokenInvalidError,
    UnknownOutcomeError,
    error_from_response,
)

# ``whatsapp_business_manager_messaging_limit`` is the business portfolio's messaging limit
# (e.g. ``TIER_250``); ``messaging_limit_tier`` is its deprecated predecessor, still read as a
# fallback. Both are asked for; if Meta refuses a field (error 100 "nonexisting field"), the call is
# retried once without the field it names (both when it names neither), so connecting and syncing
# keep working whichever field Meta removes.
LEGACY_LIMIT_FIELD = "messaging_limit_tier"
BASE_PHONE_NUMBER_FIELDS = (
    "id,display_phone_number,verified_name,quality_rating,code_verification_status,"
    "platform_type,name_status,status,throughput"
)
PHONE_NUMBER_FIELDS = f"{BASE_PHONE_NUMBER_FIELDS},{LEGACY_LIMIT_FIELD},{LIMIT_FIELD}"
WABA_FIELDS = "id,name,currency,timezone_id,message_template_namespace,owner_business_info"
TEMPLATE_FIELDS = "id,name,language,category,status,components,quality_score,rejected_reason"
CATALOG_FIELDS = "id,name"
CATALOG_PRODUCT_FIELDS = "id,retailer_id,name,availability,review_status,review_rejection_reasons"

# Hosts that may receive the customer's token when downloading media.
MEDIA_HOST_SUFFIXES = (".fbsbx.com", ".facebook.com", ".fbcdn.net", ".whatsapp.net")

MAX_PAGES = 50

# httpx errors raised before any byte of the request was written, so the request can't have
# reached Meta. httpcore raises ConnectError and ConnectTimeout only while opening a connection
# (DNS lookup, TCP connect, TLS handshake: ``httpcore/_backends/sync.py`` connect_tcp and
# start_tls), and PoolTimeout only while waiting for a free connection, before one is assigned
# (``httpcore/_synchronization.py`` Event.wait). Everything else stays unknown: WriteError,
# WriteTimeout, ReadError, ReadTimeout and RemoteProtocolError can follow a partly or fully
# written request, which is also what a pooled keep-alive connection closed by Meta raises
# (``httpcore/_sync/http11.py``: a write error is swallowed and the read then fails, or "Server
# disconnected without sending a response"). httpcore never resends such a request itself: the
# pool retries only ConnectionNotAvailable, raised before anything is written.
NEVER_SENT_EXCEPTIONS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

# An upload session id from ``POST /{app_id}/uploads``, e.g. ``upload:MTphdHRh...?sig=ARa...``.
# It becomes the request path, so no slashes, spaces or fragments.
UPLOAD_SESSION_RE = re.compile(r"upload:[A-Za-z0-9_\-=:.%+?&]+")


def fields_without_refused(exc: GraphAPIError) -> str | None:
    """The phone number fields to retry with after Meta refused one of the limit fields ("(#100)
    Tried accessing nonexisting field (…)"), or None when the error is something else."""
    if not isinstance(exc, InvalidParameterError) or exc.code != 100:
        return None
    text = f"{exc.message} {exc.details or ''}".lower()
    if LIMIT_FIELD in text:
        return f"{BASE_PHONE_NUMBER_FIELDS},{LEGACY_LIMIT_FIELD}"
    if LEGACY_LIMIT_FIELD in text:
        return f"{BASE_PHONE_NUMBER_FIELDS},{LIMIT_FIELD}"
    if "nonexisting field" in text:
        return BASE_PHONE_NUMBER_FIELDS
    return None


def appsecret_proof(access_token: str, app_secret: str) -> str:
    return hmac.new(app_secret.encode(), access_token.encode(), hashlib.sha256).hexdigest()


class HttpGraphClient:
    def __init__(
        self, access_token: str | None = None, *, http_client: httpx.Client | None = None
    ) -> None:
        self.access_token = access_token
        self._http = http_client or httpx.Client(timeout=settings.META_GRAPH_TIMEOUT_SECONDS)

    def __repr__(self) -> str:
        bound = "customer" if self.access_token else "app"
        return f"<HttpGraphClient {bound}>"

    # --- Internals ------------------------------------------------------------------------------

    @property
    def base_url(self) -> str:
        return f"{settings.META_GRAPH_BASE_URL.rstrip('/')}/{settings.META_GRAPH_API_VERSION}"

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _customer_auth(self) -> tuple[dict[str, str], dict[str, str]]:
        """Bearer header plus ``appsecret_proof`` query parameter for customer-token calls."""
        if not self.access_token:
            raise TokenInvalidError("No access token is configured for this Graph API call.")
        headers = {"Authorization": f"Bearer {self.access_token}"}
        params = {}
        if settings.META_APP_SECRET:
            params["appsecret_proof"] = appsecret_proof(self.access_token, settings.META_APP_SECRET)
        return headers, params

    def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        try:
            response = self._http.request(method, url, params=params, headers=headers, **kwargs)
        except NEVER_SENT_EXCEPTIONS as exc:
            # The httpx message may embed the URL (and its secrets): report the type only.
            raise NeverSentError(
                f"Could not connect to the Graph API ({type(exc).__name__}); nothing was sent."
            ) from None
        except httpx.TransportError as exc:
            raise NetworkError(f"Could not reach the Graph API ({type(exc).__name__}).") from None
        if not response.is_success:
            try:
                body = response.json()
            except ValueError:
                body = None
            raise error_from_response(response.status_code, body, response.headers)
        return response

    @staticmethod
    def _json(response: httpx.Response) -> JSON:
        try:
            body = response.json()
        except ValueError:
            raise GraphAPIError(
                "Graph API returned a response that is not JSON.", http_status=response.status_code
            ) from None
        if not isinstance(body, dict):
            raise GraphAPIError(
                "Graph API returned an unexpected response.", http_status=response.status_code
            )
        return body

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> JSON:
        headers, auth_params = self._customer_auth()
        response = self._send(
            method,
            self._url(path),
            params={**(params or {}), **auth_params},
            headers=headers,
            **kwargs,
        )
        return self._json(response)

    def _app_call(self, path: str, params: dict[str, Any]) -> JSON:
        if not (settings.META_APP_ID and settings.META_APP_SECRET):
            raise GraphAPIError("META_APP_ID and META_APP_SECRET must be configured.")
        return self._json(self._send("GET", self._url(path), params=params))

    # --- App-level calls ------------------------------------------------------------------------

    def exchange_code(self, code: str) -> JSON:
        return self._app_call(
            "oauth/access_token",
            {
                "client_id": settings.META_APP_ID,
                "client_secret": settings.META_APP_SECRET,
                "code": code,
            },
        )

    def debug_token(self, input_token: str) -> JSON:
        body = self._app_call(
            "debug_token",
            {
                "input_token": input_token,
                "access_token": f"{settings.META_APP_ID}|{settings.META_APP_SECRET}",
            },
        )
        data = body.get("data")
        if not isinstance(data, dict):
            raise GraphAPIError("Graph API debug_token response has no data.")
        return data

    # --- Business account -----------------------------------------------------------------------

    def get_waba(self, waba_id: str) -> JSON:
        return self._call("GET", waba_id, params={"fields": WABA_FIELDS})

    def list_phone_numbers(self, waba_id: str) -> list[JSON]:
        numbers: list[JSON] = []
        page = self._phone_number_call(f"{waba_id}/phone_numbers")
        for _ in range(MAX_PAGES):
            numbers.extend(item for item in page.get("data") or [] if isinstance(item, dict))
            next_url = (page.get("paging") or {}).get("next")
            if not next_url:
                break
            page = self._follow(next_url)
        return numbers

    def _follow(self, next_url: str) -> JSON:
        """Fetch a ``paging.next`` URL; the token is only sent back to the Graph host."""
        if urlsplit(next_url).netloc != urlsplit(self.base_url).netloc:
            raise InvalidParameterError("Graph API paging link points to an unexpected host.")
        headers, auth_params = self._customer_auth()
        # Keep the cursor query of the link and add our auth parameters to it.
        url = httpx.URL(next_url).copy_merge_params(auth_params)
        return self._json(self._send("GET", str(url), headers=headers))

    def get_phone_number(self, phone_number_id: str) -> JSON:
        return self._phone_number_call(phone_number_id)

    def _phone_number_call(self, path: str) -> JSON:
        """Retried at most once, without the limit field Meta refused."""
        try:
            return self._call("GET", path, params={"fields": PHONE_NUMBER_FIELDS})
        except GraphAPIError as exc:
            fields = fields_without_refused(exc)
            if fields is None:
                raise
        return self._call("GET", path, params={"fields": fields})

    def subscribe_app(self, waba_id: str) -> JSON:
        return self._call("POST", f"{waba_id}/subscribed_apps")

    def unsubscribe_app(self, waba_id: str) -> JSON:
        return self._call("DELETE", f"{waba_id}/subscribed_apps")

    def register_phone(self, phone_number_id: str, pin: str) -> JSON:
        return self._call(
            "POST",
            f"{phone_number_id}/register",
            json={"messaging_product": "whatsapp", "pin": pin},
        )

    def deregister_phone(self, phone_number_id: str) -> JSON:
        return self._call("POST", f"{phone_number_id}/deregister")

    # --- Messaging ------------------------------------------------------------------------------

    def send_message(self, phone_number_id: str, message: JSON) -> JSON:
        headers, auth_params = self._customer_auth()
        response = self._send(
            "POST",
            self._url(f"{phone_number_id}/messages"),
            params=auth_params,
            headers=headers,
            json={**message, "messaging_product": "whatsapp"},
        )
        return self._accepted_message(response)

    @staticmethod
    def _accepted_message(response: httpx.Response) -> JSON:
        """A send's success body, which must carry Meta's message id. A success that can't be read
        or has no id is no clear answer (``UnknownOutcomeError``): Meta may have accepted it."""
        try:
            body = response.json()
        except ValueError:
            body = None
        messages = body.get("messages") if isinstance(body, dict) else None
        first = messages[0] if isinstance(messages, list) and messages else None
        if not (isinstance(first, dict) and first.get("id")):
            raise UnknownOutcomeError(
                "Meta answered the send without a message id; it may or may not have been sent.",
                http_status=response.status_code,
            )
        return body

    def mark_read(
        self, phone_number_id: str, wamid: str, *, typing_indicator: bool = False
    ) -> JSON:
        body: JSON = {"messaging_product": "whatsapp", "status": "read", "message_id": wamid}
        if typing_indicator:
            body["typing_indicator"] = {"type": "text"}
        return self._call("POST", f"{phone_number_id}/messages", json=body)

    def upload_media(
        self, phone_number_id: str, *, content: bytes, mime_type: str, filename: str
    ) -> JSON:
        return self._call(
            "POST",
            f"{phone_number_id}/media",
            data={"messaging_product": "whatsapp", "type": mime_type},
            files={"file": (filename, content, mime_type)},
        )

    def upload_template_sample(self, *, content: bytes, mime_type: str, filename: str) -> JSON:
        app_id = str(settings.META_APP_ID or "").strip()
        if not app_id:
            raise GraphAPIError("META_APP_ID is not configured; template samples need it.")
        headers, auth_params = self._customer_auth()
        session = self._json(
            self._send(
                "POST",
                self._url(f"{app_id}/uploads"),
                params={
                    **auth_params,
                    "file_name": filename,
                    "file_length": len(content),
                    "file_type": mime_type,
                },
                headers=headers,
            )
        )
        session_id = str(session.get("id") or "")
        if not UPLOAD_SESSION_RE.fullmatch(session_id):
            raise GraphAPIError("Graph API returned no upload session.")
        # Meta's upload step takes the token with the OAuth scheme, not Bearer.
        upload_headers = {"Authorization": f"OAuth {self.access_token}", "file_offset": "0"}
        body = self._json(
            self._send(
                "POST",
                # The session id may carry its own query (``?sig=``): keep it, add the proof.
                str(httpx.URL(self._url(session_id)).copy_merge_params(auth_params)),
                headers=upload_headers,
                content=content,
            )
        )
        handle = str(body.get("h") or "")
        if not handle:
            raise GraphAPIError("Graph API returned no file handle for the upload.")
        return {"h": handle}

    def get_media(self, media_id: str) -> JSON:
        return self._call("GET", media_id)

    def download_media(self, url: str) -> bytes:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        graph_host = (urlsplit(self.base_url).hostname or "").lower()
        allowed = host == graph_host or any(
            host.endswith(suffix) or host == suffix.lstrip(".") for suffix in MEDIA_HOST_SUFFIXES
        )
        if parts.scheme != "https" or not allowed:
            raise InvalidParameterError("Media URL is not a Meta media host.")
        headers, _ = self._customer_auth()
        return self._send("GET", url, headers=headers).content

    # --- Templates ------------------------------------------------------------------------------

    def list_templates(self, waba_id: str, *, after: str | None = None, limit: int = 100) -> JSON:
        params: dict[str, Any] = {"fields": TEMPLATE_FIELDS, "limit": limit}
        if after:
            params["after"] = after
        return self._call("GET", f"{waba_id}/message_templates", params=params)

    def create_template(self, waba_id: str, template: JSON) -> JSON:
        return self._call("POST", f"{waba_id}/message_templates", json=template)

    def delete_template(self, waba_id: str, *, name: str, template_id: str | None = None) -> JSON:
        params = {"name": name}
        if template_id:
            params["hsm_id"] = template_id
        return self._call("DELETE", f"{waba_id}/message_templates", params=params)

    def edit_message_template(
        self, template_id: str, *, components: list[JSON], category: str | None = None
    ) -> JSON:
        body: JSON = {"components": components}
        if category:
            body["category"] = category
        return self._call("POST", template_id, json=body)

    # --- Commerce: catalogs ---------------------------------------------------------------------

    def _all_pages(self, path: str, params: dict[str, Any] | None = None) -> list[JSON]:
        items: list[JSON] = []
        page = self._call("GET", path, params=params)
        for _ in range(MAX_PAGES):
            items.extend(item for item in page.get("data") or [] if isinstance(item, dict))
            next_url = (page.get("paging") or {}).get("next")
            if not next_url:
                break
            page = self._follow(next_url)
        return items

    def list_waba_catalogs(self, waba_id: str) -> list[JSON]:
        return self._all_pages(f"{waba_id}/product_catalogs", {"fields": CATALOG_FIELDS})

    def list_business_catalogs(self, business_id: str) -> list[JSON]:
        return self._all_pages(
            f"{business_id}/owned_product_catalogs", {"fields": f"{CATALOG_FIELDS},vertical"}
        )

    def create_catalog(self, business_id: str, *, name: str) -> JSON:
        return self._call(
            "POST",
            f"{business_id}/owned_product_catalogs",
            json={"name": name, "vertical": "commerce"},
        )

    def connect_catalog(self, waba_id: str, catalog_id: str) -> JSON:
        return self._call("POST", f"{waba_id}/product_catalogs", json={"catalog_id": catalog_id})

    def batch_catalog_items(self, catalog_id: str, requests: list[JSON]) -> JSON:
        return self._call(
            "POST",
            f"{catalog_id}/items_batch",
            json={"item_type": "PRODUCT_ITEM", "allow_upsert": True, "requests": requests},
        )

    def get_catalog_batch_status(self, catalog_id: str, handle: str) -> JSON:
        return self._call(
            "GET", f"{catalog_id}/check_batch_request_status", params={"handle": handle}
        )

    def list_catalog_products(
        self, catalog_id: str, *, after: str | None = None, limit: int = 100
    ) -> JSON:
        params: dict[str, Any] = {"fields": CATALOG_PRODUCT_FIELDS, "limit": limit}
        if after:
            params["after"] = after
        return self._call("GET", f"{catalog_id}/products", params=params)

    def get_commerce_settings(self, phone_number_id: str) -> JSON:
        body = self._call("GET", f"{phone_number_id}/whatsapp_commerce_settings")
        data = body.get("data")
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise GraphAPIError("Graph API commerce settings response has no data.")
        return data[0]

    def update_commerce_settings(
        self,
        phone_number_id: str,
        *,
        is_cart_enabled: bool | None = None,
        is_catalog_visible: bool | None = None,
    ) -> JSON:
        params = {
            name: "true" if value else "false"
            for name, value in (
                ("is_cart_enabled", is_cart_enabled),
                ("is_catalog_visible", is_catalog_visible),
            )
            if value is not None
        }
        if not params:
            raise InvalidParameterError("No commerce settings to update.")
        return self._call("POST", f"{phone_number_id}/whatsapp_commerce_settings", params=params)
