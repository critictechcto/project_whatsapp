"""Fixes from the security and correctness reviews: limits before every refusal, key-first
order, no key in access logs or log lines, bounded bodies, deep JSON, unexpected errors, key
creation throttle, named variables, dispatch codes, demoted creators, rotated secrets."""

import io
import logging
from unittest import mock

import pytest
from django.conf import settings as django_settings

from apps.developer_api import keys, services, views
from apps.developer_api.models import ApiAccessFailure, ApiRequest
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.tenants.models import Membership
from common import access_log
from common.log_redaction import RedactApiKeys
from common.roles import Role

from .conftest import URL, error, key_client, payload, set_plan

pytestmark = pytest.mark.django_db

SECRET = "upc_live_" + "k" * 43


# --- Limits before every refusal (log flood) ----------------------------------------------------


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        (
            {"HTTP_X_WORKSPACE_ID": "5a1d7c9e-3b2f-4e6a-8d10-2c4b6e8f0a11"},
            "workspace_header_not_allowed",
        ),
        ({"QUERY_STRING": "api_key=" + SECRET}, "api_key_in_wrong_place"),
    ],
)
def test_cheap_refusals_are_rate_limited_and_grouped(settings, api, template, extra, code):
    settings.DEVELOPER_API_RATE_LIMITS = {"key": 3}
    statuses = [api.post(URL, payload(), format="json", **extra).status_code for _ in range(5)]
    assert statuses == [400, 400, 400, 429, 429]
    rows = ApiRequest.objects.all()
    assert rows.count() == 2
    assert rows.get(error_code=code).count == 3
    assert rows.get(error_code="throttled").count == 2


def test_non_json_is_rate_limited_and_grouped(settings, api, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"key": 2}
    statuses = [api.post(URL, "phone=1", content_type="text/plain").status_code for _ in range(4)]
    assert statuses == [415, 415, 429, 429]
    assert ApiRequest.objects.get(error_code="unsupported_media_type").count == 2


def test_junk_keys_dont_block_a_valid_key_from_the_same_ip(settings, api, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"ip_failures": 2}
    junk = key_client("upc_live_" + "j" * 43)
    assert [junk.post(URL, payload(), format="json").status_code for _ in range(3)] == [
        401,
        401,
        429,
    ]
    assert api.post(URL, payload(), format="json").status_code == 202
    assert junk.post(URL, payload(), format="json").status_code == 429


# --- No key in logs -----------------------------------------------------------------------------


def test_the_access_log_drops_the_query_string_and_keys():
    from daphne.access import AccessLogGenerator

    assert access_log.install()
    stream = io.StringIO()
    AccessLogGenerator(stream)(
        "http",
        "complete",
        {
            "path": f"/api/v1/developer/messages/{SECRET}/?api_key={SECRET}&x=1",
            "status": 400,
            "method": "POST",
            "client": "203.0.113.5:443",
            "size": 10,
        },
    )
    line = stream.getvalue()
    assert "POST /api/v1/developer/messages/upc_live_[redacted]/" in line
    assert "?" not in line and SECRET not in line and " 400 " in line


def test_the_asgi_app_installs_the_access_log_cleaner():
    from daphne.access import AccessLogGenerator

    import config.asgi  # noqa: F401

    assert getattr(AccessLogGenerator.write_entry, "_upchatz_without_query", False)


def test_log_lines_never_hold_a_key():
    record = logging.LogRecord(
        "django.request", logging.WARNING, __file__, 1, "Not Found: %s", (f"/x/{SECRET}",), None
    )
    assert RedactApiKeys().filter(record)
    assert record.getMessage() == "Not Found: /x/upc_live_[redacted]"
    console = django_settings.LOGGING["handlers"]["console"]
    assert "redact_api_keys" in console["filters"]


# --- Bodies and errors --------------------------------------------------------------------------


def test_a_body_without_a_length_is_refused(api, template):
    response = api.post(URL, payload(), format="json", CONTENT_LENGTH="")
    assert response.status_code == 411
    assert error(response)["code"] == "length_required"
    assert response.headers["X-Request-Id"]


def test_deep_json_is_a_400_with_the_envelope_and_a_log_row(api, template):
    response = api.post(URL, "[" * 15000, content_type="application/json")
    assert response.status_code == 400
    assert error(response)["code"] == "parse_error"
    request_id = response.headers["X-Request-Id"]
    assert error(response)["details"]["request_id"] == request_id
    assert response.headers["Cache-Control"] == "no-store"
    assert ApiRequest.objects.filter(pk=request_id, error_code="parse_error").exists()


def test_an_unexpected_error_still_answers_with_the_request_id(api, template, caplog):
    with mock.patch.object(services, "submit", side_effect=RuntimeError("boom")):
        response = api.post(URL, payload(), format="json")
    assert response.status_code == 500
    assert error(response)["code"] == "server_error"
    request_id = response.headers["X-Request-Id"]
    assert error(response)["details"]["request_id"] == request_id
    assert response.headers["Cache-Control"] == "no-store"
    assert ApiRequest.objects.get(pk=request_id).http_status == 500
    assert SECRET not in caplog.text


def test_oversized_requests_land_in_the_platform_log(api, template):
    response = api.post(URL, payload(values=["x" * 1000] * 17), format="json")
    assert response.status_code == 413
    assert ApiAccessFailure.objects.get().http_status == 413
    assert not ApiRequest.objects.exists()


# --- Key creation -------------------------------------------------------------------------------


def test_key_creation_is_throttled_per_workspace(monkeypatch, auth_client):
    monkeypatch.setattr(views.KeyCreateThrottle, "default_rate", "2/hour")
    client = auth_client()
    codes = [
        client.post("/api/v1/developer/keys/", {"name": f"k{i}"}, format="json").status_code
        for i in range(3)
    ]
    assert codes == [201, 201, 429]
    assert client.get("/api/v1/developer/keys/").status_code == 200


# --- Templates ----------------------------------------------------------------------------------


def test_named_variables_are_refused_before_the_reference_is_used(api, number):
    MessageTemplateFactory(
        waba=number.waba,
        name="named",
        status=MessageTemplate.Status.APPROVED,
        components=[{"type": "BODY", "text": "Hi {{first_name}}, welcome!"}],
    )
    for values in ([], ["Asha"]):
        response = api.post(URL, payload(template="named", values=values), format="json")
        assert response.status_code == 400
        assert error(response)["code"] == "template_not_supported"
        assert "named variables" in error(response)["message"]
    assert not ApiRequest.objects.filter(outcome="accepted").exists()


def _accept(api, **overrides) -> Message:
    response = api.post(URL, payload(**overrides), format="json")
    assert response.status_code == 202, response.content
    return ApiRequest.objects.get(pk=response.json()["id"]).message


def _dispatch(message) -> Message:
    dispatch_message.apply(args=[str(message.pk)])
    message.refresh_from_db()
    return message


def test_a_plan_that_lost_campaigns_stops_a_marketing_template(api, workspace, number, fake_graph):
    MessageTemplateFactory(
        waba=number.waba,
        name="offer",
        category=MessageTemplate.Category.MARKETING,
        status=MessageTemplate.Status.APPROVED,
        components=[{"type": "BODY", "text": "Hi {{1}}", "example": {"body_text": [["A"]]}}],
    )
    message = _accept(api, template="offer", values=["Asha"], marketing_permission=True)
    set_plan(workspace, "seller")
    message = _dispatch(message)
    assert message.status == Message.Status.FAILED
    assert message.error_code == "feature_not_available"
    assert not fake_graph.sent_messages


def test_a_template_that_became_authentication_is_not_supported(api, template, fake_graph):
    message = _accept(api)
    MessageTemplate.objects.filter(pk=template.pk).update(
        category=MessageTemplate.Category.AUTHENTICATION
    )
    message = _dispatch(message)
    assert message.status == Message.Status.FAILED
    assert message.error_code == "template_not_supported"
    assert not fake_graph.sent_messages


# --- Keys ---------------------------------------------------------------------------------------


def test_a_demoted_creator_is_flagged(auth_client, workspace):
    admin = auth_client(Role.ADMIN)
    created = admin.post("/api/v1/developer/keys/", {"name": "Site"}, format="json").json()
    assert created["created_by_is_admin"] is True
    creator_id = keys.ApiKey.objects.get(pk=created["id"]).created_by_id
    Membership.objects.filter(workspace=workspace, user_id=creator_id).update(role=Role.AGENT)
    listed = {item["id"]: item for item in auth_client().get("/api/v1/developer/keys/").json()}
    assert listed[created["id"]]["created_by_is_member"] is True
    assert listed[created["id"]]["created_by_is_admin"] is False


# --- References and the daily cap ---------------------------------------------------------------


def test_references_survive_a_rotated_secret(settings, api, template):
    settings.SECRET_KEY = "old-secret-" + "o" * 40
    first = api.post(URL, payload(), format="json").json()
    settings.SECRET_KEY = "new-secret-" + "n" * 40
    settings.SECRET_KEY_FALLBACKS = ["old-secret-" + "o" * 40]
    again = api.post(URL, payload(), format="json")
    assert again.json()["replayed"] is True and again.json()["id"] == first["id"]
    conflict = api.post(URL, payload(values=["Other", "Value"]), format="json")
    assert error(conflict)["code"] == "reference_conflict"
    assert Message.objects.count() == 1


def test_replays_and_refusals_never_get_past_the_daily_cap(api, workspace, template):
    services.set_daily_limit(workspace, 1)
    assert api.post(URL, payload(reference="one"), format="json").status_code == 202
    for _ in range(3):
        assert api.post(URL, payload(reference="one"), format="json").status_code == 202
        refused = api.post(URL, payload(reference="two"), format="json")
        assert error(refused)["code"] == "daily_limit_reached"
    assert Message.objects.count() == 1
    grouped = ApiRequest.objects.get(error_code="daily_limit_reached")
    assert grouped.count == 3 and grouped.ip == "127.0.0.1"
    assert ApiRequest.objects.filter(outcome="replayed").count() == 3
