"""The request log (docs/contracts/developer-api.md, "Request log").

Written once per request, after the send's transaction has committed or rolled back, in its own
small writes. A failing write is logged as a warning (never with the key) and never changes the
response. Never records the key, the Authorization header, the body, template values, the
person's name or the full phone.
"""

import logging
import time
import unicodedata
from datetime import datetime

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from . import keys, services
from .authentication import AuthState
from .models import ApiAccessFailure, ApiKey, ApiRequest

logger = logging.getLogger(__name__)

# Codes logged as one row per key, minute, IP and code (with a count), so a flood can't fill
# the database: over a limit, or made with a cancelled key.
GROUPED_CODES = frozenset(
    {
        "throttled",
        "daily_limit_reached",
        "invalid_api_key",
        # Refused before the body is looked at: cheap to repeat, so never one row each.
        "api_key_in_wrong_place",
        "workspace_header_not_allowed",
        "unsupported_media_type",
    }
)
# Distinct IPs with their own grouped row per key a minute; more fold into OTHER_IP.
MAX_GROUP_IPS = 20
# Distinct IPs with their own platform row a minute; more fold into OTHER_IP.
MAX_FAILURE_IPS = 500
OTHER_IP = "other"
USER_AGENT_MAX = 200
PATH_MAX = 200
_REMOVED_CATEGORIES = {"Cc", "Cf", "Zl", "Zp"}


def clean_text(value, limit: int) -> str:
    """Printable text only (no control or format characters), at most ``limit`` characters."""
    text = "".join(
        " " if unicodedata.category(char) in _REMOVED_CATEGORIES else char
        for char in str(value or "")
    )
    return " ".join(text.split())[:limit]


def window_start(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def record(*, request, response, state: AuthState, attempt, result, started: float) -> None:
    """Write the request's log row. Never raises."""
    try:
        _record(request, response, state, attempt, result, started)
    except Exception as exc:
        logger.warning("Developer API request log not written: %s", type(exc).__name__)


def _record(request, response, state, attempt, result, started) -> None:
    django_request = getattr(request, "_request", request)
    status = response.status_code
    data = getattr(response, "data", None)
    error = data.get("error") if isinstance(data, dict) else None
    code = str(error.get("code") or "") if isinstance(error, dict) else ""
    message = str(error.get("message") or "") if isinstance(error, dict) else ""
    common = {
        "ip": state.ip,
        "user_agent": clean_text(django_request.META.get("HTTP_USER_AGENT"), USER_AGENT_MAX),
        "method": clean_text(django_request.method, 8),
        "path": clean_text(django_request.path, PATH_MAX),
        "http_status": status,
    }
    request_id = attempt.request_id if attempt is not None else state.extra.get("request_id")
    api_key = state.api_key
    usable = api_key is not None and state.reason == keys.OK

    if api_key is None:
        _failure(state, request_id, common)
        return
    if result is not None and not result.replayed:
        _fill_accepted(result.request, request_id, common, started)
        return
    if not usable or code in GROUPED_CODES:
        _group(api_key, request_id, code, message, common)
        return
    _single(api_key, attempt, result, request_id, code, message, common, started)


def _duration(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


def _new_ip(api_key: ApiKey, ip: str, exclude=None) -> bool:
    if not ip:
        return False
    seen = ApiRequest.objects.filter(api_key=api_key, ip=ip)
    if exclude is not None:
        seen = seen.exclude(pk=exclude)
    return not seen.exists()


def _fill_accepted(row: ApiRequest, request_id, common: dict, started: float) -> None:
    """The accepted row was created in the accept transaction; add the request details."""
    ApiRequest.objects.filter(pk=row.pk).update(
        **common,
        request_id=request_id,
        new_ip=_new_ip(row.api_key, common["ip"], exclude=row.pk),
        duration_ms=_duration(started),
        updated_at=timezone.now(),
    )


def _single(api_key, attempt, result, request_id, code, message, common, started) -> None:
    replayed = result is not None and result.replayed
    original = result.request if replayed else None
    fields = {
        "workspace_id": api_key.workspace_id,
        "api_key": api_key,
        "key_name": api_key.name,
        "key_prefix": api_key.prefix,
        "request_id": request_id,
        "outcome": ApiRequest.Outcome.REPLAYED if replayed else ApiRequest.Outcome.REFUSED,
        "error_code": code[:64],
        "error_message": message[: services.ERROR_MESSAGE_MAX_LENGTH],
        "new_ip": _new_ip(api_key, common["ip"]),
        "duration_ms": _duration(started),
        **common,
    }
    if attempt is not None:
        fields.update(
            reference=attempt.reference,
            body_hash=attempt.body_hash,
            phone_masked=services.mask_phone(attempt.phone),
            template_name=attempt.template_name,
            template_language=attempt.template_language,
            template_category=attempt.template_category,
            marketing_permission=attempt.marketing_permission,
        )
    if original is not None:
        fields.update(
            message_id=original.message_id,
            template_category=original.template_category or fields.get("template_category", ""),
        )
    if request_id is not None:
        fields["id"] = request_id
    ApiRequest.objects.create(**fields)


def _group(api_key: ApiKey, request_id, code: str, message: str, common: dict) -> None:
    """One row per key, minute, IP and code, with a count (a database upsert)."""
    now = timezone.now()
    window = window_start(now)
    ip = common["ip"]
    seen = set(
        ApiRequest.objects.filter(api_key=api_key, window_start=window)
        .values_list("ip", flat=True)
        .distinct()[: MAX_GROUP_IPS + 2]
    )
    if ip not in seen and len(seen - {OTHER_IP}) >= MAX_GROUP_IPS:
        ip = OTHER_IP
    match = {"api_key": api_key, "window_start": window, "ip": ip, "error_code": code[:64]}
    update = {
        "count": F("count") + 1,
        "request_id": request_id,
        "user_agent": common["user_agent"],
        "http_status": common["http_status"],
        "updated_at": now,
    }
    if ApiRequest.objects.filter(**match).update(**update):
        return
    try:
        with transaction.atomic():
            ApiRequest.objects.create(
                **match,
                workspace_id=api_key.workspace_id,
                key_name=api_key.name,
                key_prefix=api_key.prefix,
                request_id=request_id,
                outcome=ApiRequest.Outcome.REFUSED,
                error_message=("The key was cancelled." if code == "invalid_api_key" else message)[
                    : services.ERROR_MESSAGE_MAX_LENGTH
                ],
                new_ip=ip != OTHER_IP and _new_ip(api_key, ip),
                user_agent=common["user_agent"],
                method=common["method"],
                path=common["path"],
                http_status=common["http_status"],
            )
    except IntegrityError:
        ApiRequest.objects.filter(**match).update(**update)


_FAILURE_REASONS = {
    keys.MISSING: ApiAccessFailure.Reason.MISSING_KEY,
    keys.MALFORMED: ApiAccessFailure.Reason.MALFORMED_KEY,
    keys.UNKNOWN: ApiAccessFailure.Reason.UNKNOWN_KEY,
    keys.INACTIVE_WORKSPACE: ApiAccessFailure.Reason.INACTIVE_WORKSPACE,
    "ip_blocked": ApiAccessFailure.Reason.IP_BLOCKED,
    "key_in_wrong_place": ApiAccessFailure.Reason.KEY_IN_WRONG_PLACE,
}


def _failure(state: AuthState, request_id, common: dict) -> None:
    """Platform-only: one row per IP, minute and reason, with a count (a database upsert)."""
    now = timezone.now()
    window = window_start(now)
    reason = _FAILURE_REASONS.get(state.reason, ApiAccessFailure.Reason.OTHER)
    ip = common["ip"]
    match = {"window_start": window, "ip": ip, "reason": reason}
    update = {
        "count": F("count") + 1,
        "request_id": request_id,
        "user_agent": common["user_agent"],
        "path": common["path"],
        "method": common["method"],
        "http_status": common["http_status"],
        "updated_at": now,
    }
    if ApiAccessFailure.objects.filter(**match).update(**update):
        return
    if ApiAccessFailure.objects.filter(window_start=window).count() >= MAX_FAILURE_IPS:
        match["ip"] = OTHER_IP
        if ApiAccessFailure.objects.filter(**match).update(**update):
            return
    try:
        with transaction.atomic():
            ApiAccessFailure.objects.create(
                **match,
                request_id=request_id,
                user_agent=common["user_agent"],
                path=common["path"],
                method=common["method"],
                http_status=common["http_status"],
            )
    except IntegrityError:
        ApiAccessFailure.objects.filter(**match).update(**update)
