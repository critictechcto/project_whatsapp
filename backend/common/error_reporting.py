"""Error reporting through the Sentry SDK, without customer data.

``init_error_reporting`` is the only place that starts the SDK (``config.settings.prod`` calls it).
Any backend that takes a Sentry DSN works.

Reports leave for a third party, so nothing is sent because it *looks* harmless. Each event is
rebuilt from a short list of allowed fields, and free text is sent only when it is our own code:

- An exception message or log text is kept only when it is a string literal at the line that
  raised or logged it. Otherwise it is replaced, because a database error quotes the row and a
  validation error echoes its input. Error codes, SQLSTATE and constraint names are kept.
- Log parameters, extras, tags and contexts keep UUIDs, small numbers, booleans and a few known
  identifiers. Every other string is replaced.
- URLs lose their query, and path segments survive only if our URLconf (or ``_API_PATH_WORDS``)
  contains them. SQL becomes a verb and table names, a Redis command loses its arguments.
- Request bodies, cookies, local variables and almost all headers are never sent.

Two layers run independently: ``_KeyScrubber`` filters sensitive keys recursively before the SDK
serializes an event, and ``_before_send``/``_before_send_transaction`` rebuild the result. If the
rebuild crashes, a fixed minimal event is sent instead (or nothing, for transactions).
"""

import ast
import logging
import re
import uuid
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sentry_sdk.scrubber import EventScrubber

from common.admin_path import path_segments

logger = logging.getLogger(__name__)

FILTERED = "[Filtered]"
TEXT_REMOVED = "[text removed]"
MESSAGE_REMOVED = "[message removed]"
LOG_TEXT_REMOVED = "[log text removed]"
WITHHELD = "Error report withheld: the scrubber failed"

# Matched anywhere in a key after dropping case and punctuation: access_token, X-Api-Key, keySecret.
_SENSITIVE_PARTS = (
    "accesskey",
    "address",
    "apikey",
    "auth",
    "contactname",
    "cookie",
    "credential",
    "csrf",
    "customername",
    "displayname",
    "dsn",
    "email",
    "encryptionkey",
    "firstname",
    "forwardedfor",
    "fullname",
    "lastname",
    "mobile",
    "msisdn",
    "passwd",
    "password",
    "phone",
    "privatekey",
    "profilename",
    "pwd",
    "realip",
    "recipient",
    "secret",
    "session",
    "signature",
    "ticket",
    "token",
    "upchatzrefresh",
    "username",
    "waid",
)
# Matched only as a whole word of the key, because they occur inside harmless names.
_SENSITIVE_WORDS = frozenset({"body", "caption", "jwt", "otp", "pin", "text"})

_LEVELS = frozenset({"debug", "info", "warning", "error", "critical", "fatal"})
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_SOURCES = frozenset({"component", "custom", "route", "task", "url", "view"})
_SQL_VERBS = frozenset(
    [
        "ALTER",
        "BEGIN",
        "COMMIT",
        "CONNECT",
        "CREATE",
        "DECLARE",
        "DELETE",
        "DROP",
        "FETCH",
        "INSERT",
        "LOCK",
        "RELEASE",
        "ROLLBACK",
        "SAVEPOINT",
        "SELECT",
        "SET",
        "SHOW",
        "TRUNCATE",
        "UPDATE",
        "WITH",
    ]
)
# Keys whose string values are identifiers set by our code or the SDK, never customer text.
_IDENTIFIER_KEYS = frozenset(
    {
        "code.filepath",
        "code.function",
        "code.namespace",
        "db.operation",
        "db.system",
        "http.method",
        "http.request.method",
        "messaging.destination.name",
        "messaging.system",
        "redis.command",
        "task_name",
    }
)
# Never useful after cleaning, so left out instead of replaced.
_SKIPPED_KEYS = frozenset(
    {"asctime", "http.fragment", "http.query", "reason", "sys.argv", "thread.id", "thread.name"}
)
# Static path segments of the APIs we call (Meta, Razorpay, Cashfree, Resend).
_API_PATH_WORDS = frozenset(
    [
        "access_token",
        "cancel",
        "check_batch_request_status",
        "customers",
        "debug_token",
        "deregister",
        "emails",
        "flows",
        "items_batch",
        "links",
        "media",
        "message_templates",
        "messages",
        "oauth",
        "orders",
        "owned_product_catalogs",
        "payment_links",
        "payments",
        "pg",
        "phone_numbers",
        "plans",
        "product_catalogs",
        "products",
        "refunds",
        "register",
        "subscribed_apps",
        "subscriptions",
        "whatsapp_business_profile",
        "whatsapp_commerce_settings",
        "ws",
    ]
)
# The segment after one of these is a capability even when it is a UUID:
# /webhooks/payments/merchants/<token>/ and /pay/return/<payment link>/.
_SECRET_PARENTS = frozenset({"merchants", "return"})

_UUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
_HEX_ID = re.compile(r"[0-9a-f]{16}|[0-9a-f]{32}")
# A name from our code. Not a number, which could be a phone number used as a key.
_KEY = re.compile(r"(?!.*\d{5})[A-Za-z_][\w.\-]{0,63}", re.ASCII)
_IDENTIFIER = re.compile(r"[\w.\-/\\:<>]{1,255}")
_SCHEMA_NAME = re.compile(r"\w{1,63}")
_SQLSTATE = re.compile(r"[0-9A-Z]{5}")
_REDIS_COMMAND = re.compile(r"[A-Za-z][A-Za-z._]{0,40}")
_MECHANISM_SOURCE = re.compile(r"__cause__|__context__|exceptions\[\d+\]")
_TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT[\dZ:.+\-]{1,30}")
_HOST = re.compile(r"[A-Za-z0-9.\-]{1,253}")
_MEDIA_TYPE = re.compile(r"[a-z]+/[a-z0-9.+\-]+")
_LENGTH = re.compile(r"\d{1,12}")
_API_VERSION = re.compile(r"v\d{1,3}(?:\.\d{1,2})?")
_ROUTE_PARAMETER = re.compile(r"\{\w+\}")

# --- Setup ------------------------------------------------------------------------------------


def init_error_reporting(
    dsn: str,
    *,
    environment: str = "production",
    traces_sample_rate: float | str = 0.0,
    transport: Any = None,
) -> bool:
    """Start error reporting. Returns whether it is on.

    An empty DSN keeps it off silently. An invalid one logs a warning and keeps it off, because
    broken error reporting must not stop the app. A sample rate that isn't a number from 0 to 1
    counts as 0, also with a warning. ``transport`` is for tests.
    """
    sample_rate = _sample_rate(traces_sample_rate)
    dsn = (dsn or "").strip()
    if not dsn:
        return False

    import sentry_sdk
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration

    try:
        sentry_sdk.init(
            dsn=dsn,
            transport=transport,
            environment=environment,
            integrations=[DjangoIntegration(), CeleryIntegration(monitor_beat_tasks=False)],
            # What the SDK collects in the first place.
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            # What leaves.
            event_scrubber=_KeyScrubber(),
            before_breadcrumb=_before_breadcrumb,
            before_send=_before_send,
            before_send_transaction=_before_send_transaction,
            # Errors only (plus traces if a sample rate is set). Logs and metrics don't pass
            # before_send, so they are dropped as well as switched off.
            traces_sample_rate=sample_rate,
            trace_lifecycle="static",
            enable_logs=False,
            before_send_log=_drop,
            before_send_metric=_drop,
            profiles_sample_rate=None,
            profile_session_sample_rate=None,
            auto_session_tracking=False,
            # Spotlight and debug can otherwise be switched on by environment variables and would
            # copy events elsewhere. Trace headers would go to Meta and the payment gateways.
            spotlight=False,
            debug=False,
            trace_propagation_targets=[],
        )
    except Exception as exc:
        # The exception text can quote the DSN, so only its type is logged.
        logger.warning(
            "SENTRY_DSN is set but error reporting could not start (%s). It stays off.",
            type(exc).__name__,
        )
        return False
    return True


def _sample_rate(value: float | str) -> float:
    try:
        rate = float(value)
    except ValueError:
        rate = -1.0
    if 0 <= rate <= 1:
        return rate
    logger.warning("SENTRY_TRACES_SAMPLE_RATE is not a number from 0 to 1. Using 0.")
    return 0.0


def _drop(item, hint):
    return None


# --- Hooks ------------------------------------------------------------------------------------


class _KeyScrubber(EventScrubber):
    """First layer: filters values by key, at any depth.

    Works on copies. The SDK's recursive scrubber edits in place, and extras can hold the very
    objects the application is still using.
    """

    def scrub_event(self, event) -> None:
        for key in ("request", "extra", "user", "tags", "contexts", "breadcrumbs", "spans"):
            if key in event:
                try:
                    event[key] = scrub_by_key(event[key])
                except Exception:
                    event.pop(key, None)


def _before_breadcrumb(crumb, hint):
    """Replace log text while the log record is still there to tell our text from data."""
    record = hint.get("log_record")
    if record is None:
        return crumb  # rebuilt in _before_send
    try:
        text = _log_text(record)
        _KNOWN_LOG_TEXTS.add(text)
        return {**crumb, "message": text}
    except Exception:
        return {"type": "log", "timestamp": crumb.get("timestamp"), "message": TEXT_REMOVED}


def _before_send(event, hint):
    try:
        return _clean_error(event, hint)
    except Exception:
        return _minimal_event(event, hint)


def _before_send_transaction(event, hint):
    try:
        return _clean_transaction(event, hint)
    except Exception:
        return None


def _minimal_event(event, hint):
    """What is sent when the scrubber fails: the exception type and no data from the event."""
    try:
        hint.pop("attachments", None)
        clean = {
            "platform": "python",
            "level": "error",
            "logentry": {"message": WITHHELD},
            "tags": {"scrubber_failed": "true"},
            # The SDK reads event_id back from whatever this returns.
            "event_id": _match(_HEX_ID, event.get("event_id")) or uuid.uuid4().hex,
        }
        exc_info = hint.get("exc_info")
        if exc_info:
            clean["exception"] = {
                "values": [{"type": exc_info[0].__name__, "value": MESSAGE_REMOVED}]
            }
        return clean
    except Exception:
        return None


# --- Keys and values --------------------------------------------------------------------------


def is_sensitive_key(key: object) -> bool:
    text = str(key)
    flat = re.sub(r"[^a-z0-9]", "", text.lower())
    if any(part in flat for part in _SENSITIVE_PARTS):
        return True
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text).lower())
    return not _SENSITIVE_WORDS.isdisjoint(words)


def scrub_by_key(value: Any, depth: int = 0) -> Any:
    """A copy of ``value`` with the values of sensitive keys replaced at every level."""
    if depth > 12:  # also ends cycles
        return FILTERED
    if isinstance(value, dict):
        return {
            key: FILTERED if is_sensitive_key(key) else scrub_by_key(item, depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [scrub_by_key(item, depth + 1) for item in value]
    return value


def _clean_value(value: Any, key: str = "") -> Any:
    """``value`` if it can't carry customer data, else a placeholder."""
    if key and is_sensitive_key(key):
        return FILTERED
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        # Long numbers can be phone numbers.
        return value if abs(value) < 1_000_000 else "[number removed]"
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, BaseException):
        return _with_codes(type(value).__name__, value)
    if isinstance(value, str):
        if not value or _UUID.fullmatch(value):
            return value
        if key in _IDENTIFIER_KEYS and _IDENTIFIER.fullmatch(value):
            return value
        return TEXT_REMOVED
    return f"[{type(value).__name__} removed]"


def _clean_mapping(values: Any) -> dict:
    if not isinstance(values, dict):
        return {}
    return {
        key: _clean_url(value) if key == "url" else _clean_value(value, key)
        for key, value in values.items()
        if _match(_KEY, key) and key not in _SKIPPED_KEYS
    }


def _match(pattern: re.Pattern, value: Any) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _clean_time(value: Any) -> Any:
    return value if isinstance(value, int | float) else _match(_TIMESTAMP, value)


def _without_none(values: dict) -> dict:
    return {key: value for key, value in values.items() if value is not None}


# --- Text that is our own code ------------------------------------------------------------------

# Log texts _before_breadcrumb produced, so _before_send can tell them from raw ones. Bounded: each
# is a literal or a file position in the source code.
_KNOWN_LOG_TEXTS: set[str] = set()


@lru_cache(maxsize=256)
def _call_literals(path: str) -> dict[int, set[str]]:
    """Line number to the string literals passed to calls that span that line."""
    literals: dict[int, set[str]] = {}
    try:
        tree = ast.parse(Path(path).read_bytes())
    except (OSError, SyntaxError, ValueError):
        return literals
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        strings = {
            arg.value
            for arg in node.args
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
        }
        if strings:
            for line in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                literals.setdefault(line, set()).update(strings)
    return literals


def _is_literal(text: Any, path: Any, line: Any) -> bool:
    return (
        isinstance(text, str)
        and isinstance(path, str)
        and text in _call_literals(path).get(line, ())
    )


def _log_text(record: logging.LogRecord) -> str:
    """The unformatted log message if it is a literal in the code, else where it was logged."""
    if _is_literal(record.msg, record.pathname, record.lineno):
        return record.msg
    return f"{LOG_TEXT_REMOVED} {record.filename}:{record.lineno}"


def _with_codes(text: str, exc: BaseException | None) -> str:
    """``text`` plus the error codes and database object names ``exc`` carries."""
    codes = []
    try:
        for name in ("http_status", "status_code", "code", "subcode"):
            number = getattr(exc, name, None)
            if type(number) is int and abs(number) < 10_000_000:
                codes.append(f"{name}={number}")
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if type(status) is int and 100 <= status < 600:
            codes.append(f"response={status}")
        sqlstate = _match(_SQLSTATE, getattr(exc, "sqlstate", None))
        if sqlstate:
            codes.append(f"sqlstate={sqlstate}")
        diag = getattr(exc, "diag", None)
        for name in ("table_name", "column_name", "constraint_name"):
            value = _match(_SCHEMA_NAME, getattr(diag, name, None))
            if value:
                codes.append(f"{name}={value}")
    except Exception:
        return text
    return f"{text} ({', '.join(codes)})" if codes else text


# --- URLs, names, SQL and Redis -----------------------------------------------------------------


@lru_cache(maxsize=4)
def _urlconf_words(urlconf: str) -> frozenset[str]:
    from django.urls import get_resolver

    words: set[str] = set()
    pending = [get_resolver(urlconf)]
    while pending:
        node = pending.pop()
        static = re.sub(r"\(\?P<\w+>[^)]*\)|<[^>]*>", " ", str(node.pattern))
        words.update(re.findall(r"[a-z][a-z0-9_\-]*", static))
        pending.extend(getattr(node, "url_patterns", ()))
    return frozenset(words)


def _path_words() -> frozenset[str]:
    try:
        from django.conf import settings

        return _API_PATH_WORDS | _urlconf_words(settings.ROOT_URLCONF)
    except Exception:
        return _API_PATH_WORDS


def _hidden_segments() -> frozenset[str]:
    """The secret part of DJANGO_ADMIN_PATH. It is in the URLconf, but it is no word of ours."""
    try:
        from django.conf import settings

        return frozenset(path_segments(settings.ADMIN_PATH)) - {"admin"}
    except Exception:
        return frozenset()


def _is_heartbeat(host: str) -> bool:
    try:
        from django.conf import settings

        return bool(settings.HEARTBEAT_URL) and host == urlsplit(settings.HEARTBEAT_URL).hostname
    except Exception:
        return False


def _clean_path(path: str, *, is_route: bool = False) -> str:
    words = _path_words()
    hidden = _hidden_segments()
    clean = []
    parent = ""
    for segment in path.split("/"):
        if not segment or (is_route and _ROUTE_PARAMETER.fullmatch(segment)):
            clean.append(segment)
        elif parent in _SECRET_PARENTS or segment in hidden:
            clean.append("[masked]")
        elif segment in words or _API_VERSION.fullmatch(segment) or _UUID.fullmatch(segment):
            clean.append(segment)
        else:
            clean.append("[id]" if segment.isdigit() else "[masked]")
        parent = segment
    return "/".join(clean)


def _clean_url(url: Any) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return "[url removed]"
    path = _clean_path(parts.path)
    if not host:
        return path
    if _is_heartbeat(host):  # HEARTBEAT_URL is a secret, whatever its path looks like
        return "[heartbeat url]"
    scheme = parts.scheme if parts.scheme in {"http", "https", "ws", "wss"} else "unknown"
    return f"{scheme}://{host if _HOST.fullmatch(host) else '[host]'}{path}"


def _clean_name(name: Any, source: Any = None) -> str | None:
    """A transaction, task, view or middleware name."""
    if not isinstance(name, str):
        return None
    if name.startswith("/"):
        return _clean_path(name, is_route=source == "route")
    if name in {"generic ASGI request", "generic WSGI request"}:
        return name
    return _match(_IDENTIFIER, name) or "[name removed]"


@lru_cache(maxsize=1)
def _table_names() -> frozenset[str]:
    from django.apps import apps

    return frozenset(model._meta.db_table for model in apps.get_models(include_auto_created=True))


def _clean_sql(sql: str) -> str:
    """``SELECT contacts_contact``: raw SQL can hold values, so only the known words are kept."""
    try:
        tables = _table_names()
    except Exception:
        tables = frozenset()
    words = re.findall(r"\w+", sql)
    verb = words[0].upper() if words else ""
    found = dict.fromkeys(word for word in words if word in tables)
    return " ".join([verb if verb in _SQL_VERBS else "SQL", *found])


def _clean_redis(command: str) -> str:
    return _match(_REDIS_COMMAND, command.split(" ", 1)[0]) or "redis"


# --- Parts of an event --------------------------------------------------------------------------


def _clean_frames(stacktrace: Any) -> dict | None:
    """File, line, function and the source lines around it. Never local variables."""
    if not isinstance(stacktrace, dict):
        return None
    keys = (
        "filename",
        "abs_path",
        "function",
        "module",
        "lineno",
        "colno",
        "in_app",
        "pre_context",
        "context_line",
        "post_context",
    )
    return {
        "frames": [
            {key: frame[key] for key in keys if key in frame}
            for frame in stacktrace.get("frames") or ()
            if isinstance(frame, dict)
        ]
    }


def _clean_mechanism(mechanism: Any) -> dict | None:
    if not isinstance(mechanism, dict):
        return None
    clean = {
        key: mechanism[key]
        for key in ("handled", "synthetic", "is_exception_group", "exception_id", "parent_id")
        if isinstance(mechanism.get(key), bool | int)
    }
    clean["type"] = _match(_KEY, mechanism.get("type")) or "generic"
    source = _match(_MECHANISM_SOURCE, mechanism.get("source"))
    if source:
        clean["source"] = source
    errno = ((mechanism.get("meta") or {}).get("errno") or {}).get("number")
    if isinstance(errno, int):
        clean["meta"] = {"errno": {"number": errno}}
    return clean


def _clean_exceptions(event: dict, hint: dict) -> dict | None:
    from sentry_sdk.utils import walk_exception_chain

    values = (event.get("exception") or {}).get("values")
    if not values:
        return None
    # The event lists a chain oldest first. Exception groups are numbered differently, so there
    # the codes are left out.
    exc_info = hint.get("exc_info")
    chain = [item[1] for item in walk_exception_chain(exc_info)] if exc_info else []
    if len(chain) != len(values):
        chain = [None] * len(values)

    clean = []
    for value, exc in zip(values, reversed(chain), strict=True):
        stacktrace = _clean_frames(value.get("stacktrace"))
        text = value.get("value")
        if text:
            frames = (stacktrace or {}).get("frames") or [{}]
            if not _is_literal(text, frames[-1].get("abs_path"), frames[-1].get("lineno")):
                text = MESSAGE_REMOVED
        if exc is not None and type(exc).__name__ == value.get("type"):
            text = _with_codes(text or "", exc).strip()
        clean.append(
            _without_none(
                {
                    "type": _match(_IDENTIFIER, value.get("type")) or "Exception",
                    "module": _match(_IDENTIFIER, value.get("module")),
                    "value": text,
                    "mechanism": _clean_mechanism(value.get("mechanism")),
                    "stacktrace": stacktrace,
                }
            )
        )
    return {"values": clean}


def _clean_log_entry(event: dict, hint: dict) -> dict | None:
    record = hint.get("log_record")
    if record is None:
        return {"message": TEXT_REMOVED} if event.get("logentry") or event.get("message") else None
    text = _log_text(record)
    if isinstance(record.args, dict):
        # logger.error("%s", some_dict) ends up here too: its keys are data, so only the names the
        # template uses are kept.
        named = {key: value for key, value in record.args.items() if f"%({key})" in text}
        params: Any = _clean_mapping(named) or ["[dict removed]"]
    else:
        params = [_clean_value(arg) for arg in record.args or ()]
    entry = {"message": text, "formatted": text, "params": params}
    if params:
        # %d with a placeholder fails: the template is enough then.
        with suppress(TypeError, ValueError, KeyError):
            entry["formatted"] = text % (params if isinstance(params, dict) else tuple(params))
    return entry


def _clean_breadcrumbs(event: dict) -> dict | None:
    crumbs = event.get("breadcrumbs")
    crumbs = crumbs.get("values") if isinstance(crumbs, dict) else None
    if not crumbs:
        return None
    clean = []
    for crumb in crumbs:
        if not isinstance(crumb, dict):
            continue
        category = _match(_KEY, crumb.get("category"))
        message = crumb.get("message")
        if message and message not in _KNOWN_LOG_TEXTS:
            if category == "query":
                message = _clean_sql(str(message))
            elif category == "redis":
                message = _clean_redis(str(message))
            else:
                message = TEXT_REMOVED
        clean.append(
            _without_none(
                {
                    "timestamp": _clean_time(crumb.get("timestamp")),
                    "type": _match(_KEY, crumb.get("type")),
                    "level": crumb["level"] if crumb.get("level") in _LEVELS else None,
                    "category": category,
                    "message": message,
                    "data": _clean_mapping(crumb.get("data")) or None,
                }
            )
        )
    return {"values": clean}


def _clean_description(op: str, text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    if op == "http.client":
        method, _, url = text.partition(" ")
        return f"{method if method in _METHODS else 'HTTP'} {_clean_url(url)}"
    if "redis" in op:
        return _clean_redis(text)
    if op == "db" or op.startswith("db."):
        return _clean_sql(text)
    if op.startswith(("event.", "http.server", "middleware.", "queue.", "template.", "view")):
        return _clean_name(text)
    return TEXT_REMOVED  # cache keys, command lines, anything unknown


def _clean_span(span: dict) -> dict:
    op = _match(_KEY, span.get("op")) or "default"
    clean = {
        "op": op,
        "description": _clean_description(op, span.get("description")),
        "origin": _match(_KEY, span.get("origin")),
        "status": _match(_KEY, span.get("status")),
        "start_timestamp": _clean_time(span.get("start_timestamp")),
        "timestamp": _clean_time(span.get("timestamp")),
        "data": _clean_mapping(span.get("data")) or None,
        "tags": _clean_mapping(span.get("tags")) or None,
    }
    for key in ("trace_id", "span_id", "parent_span_id"):
        clean[key] = _match(_HEX_ID, span.get(key))
    return _without_none(clean)


def _clean_contexts(event: dict) -> dict:
    clean = {}
    for name, context in (event.get("contexts") or {}).items():
        if not isinstance(context, dict) or not _KEY.fullmatch(str(name)):
            continue
        if name == "trace":
            # Leaves out the description, which repeats the transaction name, and
            # dynamic_sampling_context, which would become an envelope header and can repeat values
            # from the caller's baggage header.
            clean[name] = _clean_span({**context, "description": None})
        elif name == "runtime":
            clean[name] = context  # the Python version, set by the SDK
        else:
            clean[name] = _clean_mapping(context)
    return clean


def _headers(event: dict) -> dict[str, Any]:
    headers = (event.get("request") or {}).get("headers")
    if not isinstance(headers, dict):
        return {}
    return {str(key).lower(): value for key, value in headers.items()}


def _clean_request(event: dict) -> dict | None:
    request = event.get("request")
    if not isinstance(request, dict):
        return None
    headers = _headers(event)
    media_type = str(headers.get("content-type", "")).split(";", 1)[0].strip().lower()
    return _without_none(
        {
            "method": request["method"] if request.get("method") in _METHODS else None,
            "url": _clean_url(request.get("url")),
            "headers": _without_none(
                {
                    "Content-Type": _match(_MEDIA_TYPE, media_type),
                    "Content-Length": _match(_LENGTH, headers.get("content-length")),
                    "X-Workspace-ID": _match(_UUID, headers.get("x-workspace-id")),
                }
            ),
        }
    )


def _clean_extra(event: dict) -> dict:
    extra = event.get("extra")
    if not isinstance(extra, dict):
        return {}
    clean = _clean_mapping(extra)
    job = extra.get("celery-job")
    if isinstance(job, dict):  # args and kwargs are left out
        clean["celery-job"] = {"task_name": _clean_value(job.get("task_name"), "task_name")}
    return clean


def _clean_common(event: dict, hint: dict) -> dict:
    """The fields errors and transactions share."""
    hint.pop("attachments", None)
    source = (event.get("transaction_info") or {}).get("source")
    tags = _clean_mapping(event.get("tags"))
    workspace_id = (
        tags.get("workspace_id")
        or (event.get("extra") or {}).get("workspace_id")
        or _headers(event).get("x-workspace-id")
    )
    if _match(_UUID, workspace_id):
        tags["workspace_id"] = workspace_id
    user_id = (event.get("user") or {}).get("id")
    clean = {
        "event_id": _match(_HEX_ID, event.get("event_id")),
        "timestamp": _clean_time(event.get("timestamp")),
        "level": event["level"] if event.get("level") in _LEVELS else None,
        "transaction": _clean_name(event.get("transaction"), source),
        "transaction_info": {"source": source} if source in _SOURCES else None,
        "request": _clean_request(event),
        "user": {"id": user_id} if _match(_UUID, user_id) else None,
        "tags": tags,
        "extra": _clean_extra(event),
        "contexts": _clean_contexts(event),
        "breadcrumbs": _clean_breadcrumbs(event),
    }
    # Set by the SDK from our own configuration, the host and the installed packages.
    for key in ("platform", "release", "environment", "dist", "server_name", "sdk", "modules"):
        clean[key] = event.get(key)
    return clean


def _clean_error(event: dict, hint: dict) -> dict | None:
    if event.get("type"):  # check-ins and other kinds we don't use
        return None
    clean = _clean_common(event, hint)
    clean["logger"] = _match(_IDENTIFIER, event.get("logger"))
    clean["logentry"] = _clean_log_entry(event, hint)
    clean["exception"] = _clean_exceptions(event, hint)
    threads = (event.get("threads") or {}).get("values")
    if threads:
        clean["threads"] = {
            "values": [
                {"current": True, "stacktrace": _clean_frames(thread.get("stacktrace"))}
                for thread in threads
            ]
        }
    return _without_none(clean)


def _clean_transaction(event: dict, hint: dict) -> dict:
    clean = _clean_common(event, hint)
    clean["type"] = "transaction"
    clean["start_timestamp"] = _clean_time(event.get("start_timestamp"))
    clean["spans"] = [_clean_span(span) for span in event.get("spans") or () if span]
    return _without_none(clean)
