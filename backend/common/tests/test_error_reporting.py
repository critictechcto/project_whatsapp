"""Nothing about customers leaves in an error report.

Every case runs the real SDK pipeline, through the same init function as production, into a
transport that records the serialized envelopes. ``leaks()`` then searches those bytes for the
planted values. ``test_the_old_options_leak_every_planted_value`` proves that search works.
"""

import json
import logging
import sys
import uuid

import httpx
import pytest
import sentry_sdk
from asgiref.sync import async_to_sync
from celery import shared_task
from channels.testing import HttpCommunicator
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import include, path
from rest_framework.views import APIView
from sentry_sdk.integrations.celery import CeleryIntegration
from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.transport import Transport

from apps.contacts.factories import ContactFactory
from apps.whatsapp.client.errors import GraphAPIError
from common import error_reporting
from common.error_reporting import init_error_reporting, is_sensitive_key

FAKE_DSN = "https://fakepublickey@errors.example.invalid/1"
WORKSPACE_ID = "0b0c1e52-6d0f-4b6e-9a55-3d5f1f3f7a10"
CONTACT_ID = "7f0a2f4e-93b5-4d0c-8a55-0c1f7a1b2c3d"

PLANTED = {
    "phone": "9812345670",
    "text": "please wrap the turquoise saree",
    "name": "Kavya Raghunathan",
    "email": "kavya.planted@example.com",
    "token": "EAAGplantedMetaToken",
    "ticket": "plantedWebSocketTicket",
    "url_token": "planted-merchant-url-token",
    "cookie": "plantedRefreshCookie",
    "authorization": "planted.jwt.access",
}
PHONE = f"+91{PLANTED['phone']}"

logger = logging.getLogger("common.tests.error_reporting")


# --- Code that fails with customer data in reach ------------------------------------------------


def _leave_traces():
    """Breadcrumbs and scope data of every kind, each carrying planted values."""
    name, text, token = PLANTED["name"], PLANTED["text"], PLANTED["token"]
    logger.info("Message from %s on %s", name, PHONE)
    logger.warning(f"{name} wrote: {text}")
    logger.info("Saved", extra={"payload": {"customer": [{"name": name}]}, "access_token": token})
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    client.get(f"https://graph.example.com/v24.0/{PHONE}/messages?access_token={token}#{name}")
    sql = f"INSERT INTO contacts_contact VALUES ('{name}', '{PHONE}')"  # noqa: S608
    sentry_sdk.add_breadcrumb(category="query", message=sql)
    sentry_sdk.add_breadcrumb(category="redis", type="redis", message=f"GET 'ws:{token}'")
    sentry_sdk.add_breadcrumb(category=name, message=text, data={name: text, "to": PHONE})
    scope = sentry_sdk.get_isolation_scope()
    scope.set_tag("customer", name)
    scope.set_tag("wa_id", PLANTED["phone"])
    scope.set_extra("note", {"deep": [{"text": text}]})
    scope.set_context("message", {"body": text, "nested": {"from": PHONE}})
    scope.set_user({"id": PHONE, "email": PLANTED["email"], "username": name})
    scope.add_attachment(bytes=text.encode(), filename="message.txt")


def _fail(values):
    row = f"Key (phone)=({PHONE}) already exists for {PLANTED['name']}"
    try:
        raise IntegrityError(f"duplicate key value\nDETAIL: {row}")
    except IntegrityError as exc:
        raise ValueError(f"Could not deliver {values} with {PLANTED['token']}") from exc


class _FailingView(APIView):
    authentication_classes = ()
    permission_classes = ()

    def post(self, request, **kwargs):
        raw_headers = dict(request.headers)
        _leave_traces()
        _fail([request.data, raw_headers])


@shared_task(name="common.deliver_for_test")
def deliver_for_test(number, text, *, contact_name, access_token):
    details = [number, text, contact_name, access_token]
    _leave_traces()
    _fail(details)


urlpatterns = [
    path("api/v1/contacts/<uuid:pk>/messages/", _FailingView.as_view()),
    path("webhooks/payments/merchants/<str:token>/", _FailingView.as_view()),
    path("", include("config.urls")),
]

CONTACT_PATH = f"/api/v1/contacts/{CONTACT_ID}/messages/"


def _post(url_path=CONTACT_PATH, extra_headers=()):
    from config.asgi import application

    body = {
        "phone": PHONE,
        "message": {"text": PLANTED["text"]},
        "name": PLANTED["name"],
        "email": PLANTED["email"],
    }
    query = f"ticket={PLANTED['ticket']}&token={PLANTED['token']}&q={PLANTED['phone']}"
    headers = {
        "content-type": "application/json; charset=utf-8",
        "host": "testserver",
        "cookie": f"upchatz_refresh={PLANTED['cookie']}",
        "authorization": f"Bearer {PLANTED['authorization']}",
        "x-workspace-id": WORKSPACE_ID,
        "x-customer": PLANTED["name"],
        **dict(extra_headers),
    }

    async def send():
        communicator = HttpCommunicator(
            application,
            "POST",
            f"{url_path}?{query}",
            body=json.dumps(body).encode(),
            headers=[(key.encode(), value.encode()) for key, value in headers.items()],
        )
        return await communicator.get_response(timeout=10)

    with override_settings(ROOT_URLCONF=__name__):
        return async_to_sync(send)()


def _run_task():
    return deliver_for_test.apply(
        args=[PHONE, PLANTED["text"]],
        kwargs={"contact_name": PLANTED["name"], "access_token": PLANTED["token"]},
        throw=False,
    )


# --- Recording ----------------------------------------------------------------------------------


class RecordingTransport(Transport):
    def __init__(self):
        super().__init__({"dsn": FAKE_DSN})
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope.serialize().decode())

    def payloads(self, kind="event"):
        """The JSON payloads of the items of one type, read back from the serialized bytes."""
        found = []
        for envelope in self.envelopes:
            lines = envelope.split("\n")[1:]
            for header, payload in zip(lines[::2], lines[1::2], strict=False):
                if header and json.loads(header)["type"] == kind:
                    found.append(json.loads(payload))
        return found

    def leaks(self):
        """Which planted values were sent. Looks for one word of each, so that URL encoding or
        truncation can't hide a leak."""
        sent = "\n".join(self.envelopes).lower()
        words = {name: max(value.split(), key=len).lower() for name, value in PLANTED.items()}
        return {name for name, word in words.items() if word in sent}


@pytest.fixture
def transport():
    """A recorder, with the SDK's client, scopes and hooks put back afterwards.

    Once loaded, the SDK's patches stay in the process, but they do nothing without a client.
    """
    global_scope = sentry_sdk.get_global_scope()
    client, excepthook = global_scope.client, sys.excepthook
    unraisablehook = sys.unraisablehook
    with sentry_sdk.isolation_scope():
        yield RecordingTransport()
    sentry_sdk.get_client().close(timeout=0)
    global_scope.set_client(client)
    sys.excepthook, sys.unraisablehook = excepthook, unraisablehook
    error_reporting._KNOWN_LOG_TEXTS.clear()
    assert not sentry_sdk.get_client().is_active()


@pytest.fixture
def reporting(transport):
    assert init_error_reporting(FAKE_DSN, transport=transport) is True
    return transport


def _event(transport, type_name="ValueError"):
    return next(
        event
        for event in transport.payloads()
        if event.get("exception", {}).get("values", [{}])[-1].get("type") == type_name
    )


def _raising_frame(event):
    return event["exception"]["values"][-1]["stacktrace"]["frames"][-1]


# --- The test can fail --------------------------------------------------------------------------


@pytest.mark.parametrize("fail", [_post, _run_task])
def test_the_old_options_leak_every_planted_value(transport, fail):
    """The options production had before this module: the search must find what they send."""
    sentry_sdk.init(
        dsn=FAKE_DSN,
        integrations=[DjangoIntegration(), CeleryIntegration()],
        send_default_pii=False,
        traces_sample_rate=0.0,
        environment="production",
        transport=transport,
    )

    fail()

    not_in_a_task = {"ticket", "url_token", "cookie", "authorization"}
    expected = PLANTED.keys() - ({"url_token"} if fail is _post else not_in_a_task)
    assert transport.leaks() == expected


# --- Requests and tasks -------------------------------------------------------------------------


def test_request_error_is_useful_and_carries_no_customer_data(reporting):
    response = _post()

    assert response["status"] == 500
    assert reporting.leaks() == set()

    event = _event(reporting)
    cause, error = event["exception"]["values"]
    assert (cause["type"], error["type"]) == ("IntegrityError", "ValueError")
    assert cause["value"] == error["value"] == "[message removed]"
    frame = _raising_frame(event)
    assert frame["filename"].endswith("test_error_reporting.py")
    assert frame["function"] == "_fail"
    assert "raise ValueError" in frame["context_line"]
    assert frame["lineno"] > 0
    assert all("vars" not in frame for frame in error["stacktrace"]["frames"])

    assert event["transaction"] == "/api/v1/contacts/{pk}/messages/"
    assert event["request"] == {
        "method": "POST",
        "url": f"http://testserver{CONTACT_PATH}",
        "headers": {
            "Content-Type": "application/json",
            "X-Workspace-ID": WORKSPACE_ID,
        },
    }
    assert event["tags"]["workspace_id"] == WORKSPACE_ID
    assert "user" not in event
    assert event["environment"] == "production"


def test_breadcrumbs_keep_our_text_only(reporting):
    _post()

    crumbs = _event(reporting)["breadcrumbs"]["values"]
    messages = [crumb.get("message") for crumb in crumbs]
    assert "Message from %s on %s" in messages
    assert "INSERT contacts_contact" in messages
    assert "GET" in messages
    removed = [text for text in messages if text and text.startswith("[log text removed] ")]
    assert len(removed) == 1
    assert "test_error_reporting.py:" in removed[0]
    http = next(crumb for crumb in crumbs if crumb.get("type") == "http")
    assert http["data"]["url"] == "https://graph.example.com/v24.0/[masked]/messages"
    assert http["data"]["http.response.status_code"] == 200


def test_celery_error_is_useful_and_carries_no_customer_data(reporting):
    result = _run_task()

    assert isinstance(result.result, ValueError)
    assert reporting.leaks() == set()
    event = _event(reporting)
    assert event["transaction"] == "common.deliver_for_test"
    assert event["extra"]["celery-job"] == {"task_name": "common.deliver_for_test"}
    assert event["tags"]["celery_task_id"] == result.id
    assert event["exception"]["values"][-1]["mechanism"]["type"] == "celery"
    assert _raising_frame(event)["function"] == "_fail"


def test_url_path_secrets_are_masked(reporting):
    _post(f"/webhooks/payments/merchants/{PLANTED['url_token']}/")

    assert reporting.leaks() == set()
    event = _event(reporting)
    assert event["request"]["url"] == "http://testserver/webhooks/payments/merchants/[masked]/"
    assert event["transaction"] == "/webhooks/payments/merchants/{token}/"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"https://a.example/pay/return/{CONTACT_ID}/", "https://a.example/pay/return/[masked]/"),
        ("https://u:pw@a.example:8443/healthz/?a=b", "https://a.example/healthz/"),
        (f"/api/v1/contacts/{CONTACT_ID}/", f"/api/v1/contacts/{CONTACT_ID}/"),
        ("/admin/contacts/contact/12345/change/", "/admin/contacts/contact/[id]/change/"),
        ("/media/Kavya%20invoice", "/media/[masked]"),
        ("http://[broken/", "[url removed]"),
    ],
)
def test_clean_url(url, expected):
    assert error_reporting._clean_url(url) == expected


# --- Exceptions and logs ------------------------------------------------------------------------


def test_our_own_exception_messages_and_error_codes_are_kept(reporting):
    try:
        try:
            raise GraphAPIError(f"Invalid number {PHONE}", http_status=400, code=131026)
        except GraphAPIError as exc:
            raise LookupError("Nothing to deliver") from exc
    except LookupError as exc:
        sentry_sdk.capture_exception(exc)

    assert reporting.leaks() == set()
    cause, error = reporting.payloads()[0]["exception"]["values"]
    assert error["value"] == "Nothing to deliver"
    assert cause["value"] == "[message removed] (http_status=400, code=131026)"


def test_exception_group_and_notes(reporting):
    error = ValueError(PLANTED["text"])
    error.add_note(PLANTED["name"])
    try:
        raise ExceptionGroup(PLANTED["name"], [error, KeyError(PHONE)])
    except ExceptionGroup as exc:
        sentry_sdk.capture_exception(exc)

    assert reporting.leaks() == set()
    values = reporting.payloads()[0]["exception"]["values"]
    assert {value["type"] for value in values} == {"ExceptionGroup", "ValueError", "KeyError"}


@pytest.mark.django_db
def test_database_error_names_the_constraint_not_the_row(reporting, workspace):
    ContactFactory(workspace=workspace, phone_e164=PHONE, name=PLANTED["name"])
    try:
        with transaction.atomic():
            ContactFactory(workspace=workspace, phone_e164=PHONE, name=PLANTED["name"])
    except IntegrityError as exc:
        assert PLANTED["phone"] in str(exc)
        sentry_sdk.capture_exception(exc)

    assert reporting.leaks() == set()
    event = reporting.payloads()[0]
    value = event["exception"]["values"][0]["value"]
    assert "sqlstate=23505" in value
    assert "table_name=contacts_contact" in value
    assert "constraint_name=" in value
    messages = [crumb.get("message", "") for crumb in event["breadcrumbs"]["values"]]
    assert any(message.startswith("INSERT contacts_contact") for message in messages)


def test_logged_errors(reporting):
    workspace_id = uuid.UUID(WORKSPACE_ID)
    logger.error("Import for workspace %s by %s failed: %s", workspace_id, PHONE, ValueError(PHONE))
    logger.error(f"{PLANTED['name']} could not be reached")
    logger.error("%(text)s after %(tries)d tries", {"text": PLANTED["text"], "tries": 3})

    assert reporting.leaks() == set()
    first, second, third = (event["logentry"] for event in reporting.payloads())
    assert first["message"] == "Import for workspace %s by %s failed: %s"
    assert first["formatted"] == (
        f"Import for workspace {WORKSPACE_ID} by [text removed] failed: ValueError"
    )
    assert second["message"].startswith("[log text removed] test_error_reporting.py:")
    assert third["params"] == {"text": "[Filtered]", "tries": 3}
    assert third["formatted"] == "[Filtered] after 3 tries"
    assert reporting.payloads()[0]["logger"] == logger.name


def test_logged_exception(reporting):
    """As daphne reports a WebSocket consumer that crashed."""
    try:
        _fail([])
    except ValueError as exc:
        logger.error("Exception inside application: %s", exc, exc_info=exc)

    assert reporting.leaks() == set()
    event = _event(reporting)
    assert event["logentry"]["formatted"] == "Exception inside application: ValueError"
    assert _raising_frame(event)["function"] == "_fail"


def test_a_logged_dict_does_not_send_its_keys(reporting):
    logger.error("Unexpected payload %s", {PHONE: "a", PLANTED["phone"]: "b", "Raghunathan": "c"})

    assert reporting.leaks() == set()
    assert reporting.payloads()[0]["logentry"]["formatted"] == "Unexpected payload [dict removed]"


def test_captured_message_and_stack_info(reporting):
    sentry_sdk.capture_message(PLANTED["text"])
    logger.error("Lost", stack_info=True)

    assert reporting.leaks() == set()
    message, stack = reporting.payloads()
    assert message["logentry"] == {"message": "[text removed]"}
    assert stack["threads"]["values"][0]["stacktrace"]["frames"]


def test_scrubbing_leaves_the_applications_objects_alone(reporting):
    payload = {"access_token": PLANTED["token"], "items": [{"phone": PHONE}]}
    logger.error("Rejected", extra={"payload": payload, "workspace_id": WORKSPACE_ID})

    assert payload == {"access_token": PLANTED["token"], "items": [{"phone": PHONE}]}
    assert reporting.leaks() == set()
    event = reporting.payloads()[0]
    assert event["tags"]["workspace_id"] == event["extra"]["workspace_id"] == WORKSPACE_ID


@pytest.mark.parametrize(
    "key",
    [
        "access_token",
        "key_secret",
        "phone_e164",
        "wa_id",
        "customer_phone",
        "upchatz_refresh",
        "Authorization",
        "X-Api-Key",
        "keySecret",
        "display_phone_number",
        "TOKEN_ENCRYPTION_KEYS",
        "contact_name",
        "pin",
        "messageBody",
        "set-cookie",
        "ws-ticket",
    ],
)
def test_sensitive_keys(key):
    assert is_sensitive_key(key)
    nested = error_reporting.scrub_by_key({"a": [{"b": ({key: "value"},)}]})
    assert nested == {"a": [{"b": [{key: "[Filtered]"}]}]}


@pytest.mark.parametrize("key", ["workspace_id", "task_name", "context", "shipping", "status"])
def test_harmless_keys(key):
    assert not is_sensitive_key(key)


# --- Traces, and everything that is switched off ------------------------------------------------


def test_transactions_are_scrubbed(transport):
    init_error_reporting(FAKE_DSN, transport=transport, traces_sample_rate=1.0)
    trace = {
        "sentry-trace": f"{'a' * 32}-{'b' * 16}-1",
        "baggage": f"sentry-trace_id={'a' * 32},sentry-transaction={PLANTED['token']}",
    }

    _post(f"/webhooks/payments/merchants/{PLANTED['url_token']}/", trace)
    _post(f"/{PLANTED['url_token']}/")
    _run_task()

    assert transport.leaks() == set()
    merchant, unknown, task = transport.payloads("transaction")
    assert merchant["transaction"] == "/webhooks/payments/merchants/{token}/"
    assert merchant["contexts"]["trace"]["trace_id"] == "a" * 32
    assert unknown["transaction"] == "/[masked]/"
    assert task["transaction"] == "common.deliver_for_test"
    spans = [span["description"] for span in merchant["spans"] if span["op"] == "http.client"]
    assert spans == ["GET https://graph.example.com/v24.0/[masked]/messages"]


def test_nothing_else_is_sent(reporting):
    sentry_sdk.logger.error(PLANTED["text"])
    sentry_sdk.metrics.count(PLANTED["name"], 1)
    sentry_sdk.capture_event({"type": "check_in", "monitor_slug": PLANTED["name"]})
    sentry_sdk.get_client().flush()
    assert reporting.envelopes == []

    _post()
    sentry_sdk.get_client().flush()
    assert {
        json.loads(line)["type"]
        for envelope in reporting.envelopes
        for line in envelope.split("\n")[1::2]
        if line
    } == {"event"}

    options = sentry_sdk.get_client().options
    assert options["include_local_variables"] is False
    assert options["max_request_body_size"] == "never"
    assert options["send_default_pii"] is False
    assert options["enable_logs"] is False
    assert options["profiles_sample_rate"] is options["profiles_sampler"] is None
    assert options["profile_session_sample_rate"] is None
    assert sentry_sdk.get_client().spotlight is None


def test_trace_headers_are_not_added_to_calls_to_other_services(transport):
    init_error_reporting(FAKE_DSN, transport=transport, traces_sample_rate=1.0)
    seen = []

    def answer(request):
        seen.append(request.headers)
        return httpx.Response(200)

    with sentry_sdk.start_transaction(name="job"):
        httpx.Client(transport=httpx.MockTransport(answer)).get("https://graph.example.com/")

    assert "baggage" not in seen[0]
    assert "sentry-trace" not in seen[0]


# --- When the scrubber or the DSN is broken -----------------------------------------------------


def _crash(*args, **kwargs):
    raise RuntimeError(PLANTED["text"])


@pytest.mark.parametrize("broken", ["_clean_common", "scrub_by_key", "_log_text"])
def test_a_crashing_scrubber_never_sends_the_raw_event(transport, monkeypatch, broken):
    init_error_reporting(FAKE_DSN, transport=transport, traces_sample_rate=1.0)
    monkeypatch.setattr(error_reporting, broken, _crash)

    _post()
    logger.error(PLANTED["text"])

    assert transport.leaks() == set()
    assert _event(transport)["exception"]["values"][-1]["value"] == "[message removed]"
    if broken == "_clean_common":
        event = _event(transport)
        assert event["tags"] == {"scrubber_failed": "true"}
        assert event["logentry"]["message"] == error_reporting.WITHHELD
        assert transport.payloads("transaction") == []


def test_nothing_is_sent_when_even_the_minimal_event_fails(reporting, monkeypatch):
    monkeypatch.setattr(error_reporting, "_clean_error", _crash)
    monkeypatch.setattr(error_reporting, "_match", _crash)

    assert _post()["status"] == 500

    assert reporting.envelopes == []


def test_empty_dsn_is_off_and_silent(transport, caplog):
    assert init_error_reporting("", transport=transport) is False
    assert init_error_reporting("  ", transport=transport) is False
    assert caplog.records == []
    assert not sentry_sdk.get_client().is_active()


@pytest.mark.parametrize(
    "dsn",
    [
        "plantedsecretkey",
        "ftp://plantedsecretkey@errors.example.invalid/1",
        "https://errors.example.invalid/1",
        "https://plantedsecretkey@errors.example.invalid/plantedsecretkey",
        "https://plantedsecretkey@errors.example.invalid:port/1",
    ],
)
def test_invalid_dsn_warns_without_the_value(transport, caplog, dsn):
    assert init_error_reporting(dsn, transport=None) is False

    assert not sentry_sdk.get_client().is_active()
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert record.exc_info is None
    assert "SENTRY_DSN" in caplog.text
    assert "plantedsecretkey" not in caplog.text
    assert "errors.example" not in caplog.text


SECRET_UUID = "0190d1f2-aaaa-4bbb-8ccc-1234567890ab"


@pytest.mark.parametrize("secret", ["plantedword", "x9Kq-planted_7", SECRET_UUID, "planted/orders"])
def test_private_admin_path_is_masked(settings, monkeypatch, secret):
    settings.ADMIN_PATH = f"admin/{secret}/"
    # As if it were mounted: the URLconf then holds the secret as a word.
    words = error_reporting._path_words() | set(secret.split("/"))
    monkeypatch.setattr(error_reporting, "_path_words", lambda: words)
    masked = "/".join("[masked]" for _ in secret.split("/"))

    url = f"https://app.example/admin/{secret}/contacts/contact/"
    assert (
        error_reporting._clean_url(url) == f"https://app.example/admin/{masked}/contacts/contact/"
    )
    route = f"/admin/{secret}/contacts/contact/{{object_id}}/change/"
    assert error_reporting._clean_name(route, "route") == (
        f"/admin/{masked}/contacts/contact/{{object_id}}/change/"
    )
    assert error_reporting._clean_name(f"/admin/{secret}", "url") == f"/admin/{masked}"


@pytest.mark.parametrize(
    "url",
    [
        "https://uptime.example.com/api/v1/heartbeat/plantedtoken",
        f"https://hc.example.com/{SECRET_UUID}",  # a UUID is kept in other URLs
        "https://plantedtoken.hc.example.com/orders",
    ],
)
def test_heartbeat_url_is_never_reported(reporting, settings, url):
    settings.HEARTBEAT_URL = url
    sentry_sdk.add_breadcrumb(type="http", category="httplib", data={"url": url, "method": "GET"})
    try:
        raise RuntimeError(url)
    except RuntimeError:
        sentry_sdk.capture_exception()

    text = "\n".join(reporting.envelopes)
    assert "[heartbeat url]" in text
    assert "planted" not in text
    assert SECRET_UUID not in text
    assert error_reporting._clean_description("http.client", f"GET {url}") == "GET [heartbeat url]"


@pytest.mark.parametrize("value", ["", " ", "lots", "nan", "-0.1", "1.5", "0,1"])
def test_bad_sample_rate_counts_as_zero(value, caplog):
    assert error_reporting._sample_rate(value) == 0.0
    assert "SENTRY_TRACES_SAMPLE_RATE is not a number from 0 to 1" in caplog.text


def test_good_sample_rate_is_used(caplog):
    assert [error_reporting._sample_rate(v) for v in ("0", "0.25", " 1 ", 0.5)] == [
        0.0,
        0.25,
        1.0,
        0.5,
    ]
    assert not caplog.records
