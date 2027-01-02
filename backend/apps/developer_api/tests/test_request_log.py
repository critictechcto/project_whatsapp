"""The request log and the dashboard's activity list."""

import json
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.developer_api import keys, request_log, services
from apps.developer_api.models import ApiAccessFailure, ApiRequest
from apps.inbox.models import Message
from apps.message_templates.models import MessageTemplate
from common.roles import Role
from common.testing import assert_tenant_isolated

from .conftest import PHONE, URL, error, key_client, payload

pytestmark = pytest.mark.django_db

ACTIVITY = "/api/v1/developer/requests/"
SECRET_VALUES = ("Asha Rao", "Example Store", PHONE, "919876543210")


def row_dump(row) -> str:
    return json.dumps({f.attname: str(getattr(row, f.attname)) for f in row._meta.fields})


def test_an_accepted_request_is_logged_with_its_request_id(api, new_key, template):
    response = api.post(
        URL, payload(), format="json", HTTP_USER_AGENT="ExampleShop/1.0\r\nX-Evil: 1"
    )
    assert response.status_code == 202
    request_id = response.headers["X-Request-Id"]
    assert response.json()["id"] == request_id
    row = ApiRequest.objects.get(pk=request_id)
    assert row.outcome == "accepted"
    assert str(row.request_id) == request_id
    assert row.ip == "127.0.0.1"
    assert row.new_ip is True
    assert row.user_agent == "ExampleShop/1.0 X-Evil: 1"
    assert row.method == "POST" and row.path == URL
    assert row.http_status == 202 and row.duration_ms is not None
    assert row.key_name == "Website" and row.key_prefix == new_key.api_key.prefix
    assert row.phone_masked == "+9198******10"
    assert row.template_name == "welcome"
    assert row.message_id is not None
    for value in SECRET_VALUES:
        assert value not in row_dump(row)
    assert new_key.secret not in row_dump(row)


def test_a_refused_request_is_logged_after_its_rollback(api, template):
    MessageTemplate.objects.filter(pk=template.pk).update(status=MessageTemplate.Status.PAUSED)
    response = api.post(URL, payload(), format="json")
    assert response.status_code == 409
    request_id = response.headers["X-Request-Id"]
    assert error(response)["details"]["request_id"] == request_id
    row = ApiRequest.objects.get(pk=request_id)
    assert row.outcome == "refused"
    assert row.error_code == "template_not_approved"
    assert row.http_status == 409
    assert row.reference == "user-1001-welcome"
    assert row.message_id is None
    for value in SECRET_VALUES:
        assert value not in row_dump(row)


def test_a_refusal_inside_the_accept_transaction_is_still_logged(api, workspace, template):
    """Refused after the reference row was written (the daily cap): the rollback removes that
    row, and the log row is written afterwards."""
    services.set_daily_limit(workspace, 1)
    api.post(URL, payload(reference="one"), format="json")
    response = api.post(URL, payload(reference="two"), format="json")
    assert response.status_code == 429
    assert not ApiRequest.objects.filter(reference="two", outcome="accepted").exists()
    grouped = ApiRequest.objects.get(error_code="daily_limit_reached")
    assert grouped.count == 1 and grouped.ip == "127.0.0.1"


def test_validation_errors_keep_the_request_id_in_the_details(api, template):
    response = api.post(URL, payload(phone="not a phone"), format="json")
    assert error(response)["details"]["request_id"] == response.headers["X-Request-Id"]
    response = api.post(URL, payload(values=["a"]), format="json")
    details = error(response)["details"]
    assert details["request_id"] == response.headers["X-Request-Id"]
    assert details["expected"] == 2


def test_a_log_failure_never_breaks_the_send(api, template):
    with mock.patch.object(request_log, "_fill_accepted", side_effect=RuntimeError("db")):
        response = api.post(URL, payload(), format="json")
    assert response.status_code == 202
    assert Message.objects.count() == 1
    with mock.patch.object(request_log, "_single", side_effect=RuntimeError("db")):
        response = api.post(URL, payload(reference="x", template="nope"), format="json")
    assert response.status_code == 404


def test_new_ip_is_flagged_once_per_key(api, template):
    api.post(URL, payload(reference="a"), format="json", REMOTE_ADDR="203.0.113.5")
    api.post(URL, payload(reference="b"), format="json", REMOTE_ADDR="203.0.113.5")
    api.post(URL, payload(reference="c"), format="json", REMOTE_ADDR="2001:db8::1")
    flags = dict(ApiRequest.objects.values_list("reference", "new_ip"))
    assert flags == {"a": True, "b": False, "c": True}


def test_a_spoofed_forwarded_for_never_changes_the_logged_ip(api, new_key, template):
    api.post(URL, payload(), format="json", HTTP_X_FORWARDED_FOR="198.51.100.66")
    assert ApiRequest.objects.get().ip == "127.0.0.1"
    new_key.api_key.refresh_from_db()
    assert new_key.api_key.last_used_ip == "127.0.0.1"


def test_the_trusted_header_is_used_only_when_configured(settings, api, new_key, template):
    settings.CLIENT_IP_HEADER = "do-connecting-ip"
    api.post(URL, payload(reference="a"), format="json", HTTP_DO_CONNECTING_IP=" 203.0.113.9 ")
    api.post(URL, payload(reference="b"), format="json", HTTP_DO_CONNECTING_IP="garbage")
    ips = dict(ApiRequest.objects.values_list("reference", "ip"))
    assert ips == {"a": "203.0.113.9", "b": "127.0.0.1"}
    settings.CLIENT_IP_HEADER = ""
    api.post(URL, payload(reference="c"), format="json", HTTP_DO_CONNECTING_IP="203.0.113.10")
    assert ApiRequest.objects.get(reference="c").ip == "127.0.0.1"


# --- Flooding -----------------------------------------------------------------------------------


def test_unknown_keys_are_grouped_per_ip_and_minute(template):
    bad = key_client("upc_live_" + "u" * 43)
    for _ in range(15):
        assert bad.post(URL, payload(), format="json").status_code in (401, 429)
    rows = ApiAccessFailure.objects.all()
    assert rows.count() <= 2  # unknown_key, then ip_blocked once the IP limit is reached
    assert sum(rows.values_list("count", flat=True)) == 15
    assert not ApiRequest.objects.exists()  # never in any workspace's log


def test_throttled_requests_are_grouped(settings, api, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"key": 1}
    for index in range(10):
        api.post(URL, payload(reference=f"r{index}"), format="json")
    grouped = ApiRequest.objects.get(error_code="throttled")
    assert grouped.count == 9 and grouped.ip == "127.0.0.1"
    assert ApiRequest.objects.count() == 2


def test_grouped_rows_keep_the_ip_up_to_a_cap(settings, api, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"key": 0}
    for index in range(request_log.MAX_GROUP_IPS + 5):
        api.post(URL, payload(), format="json", REMOTE_ADDR=f"198.51.100.{index}")
    rows = ApiRequest.objects.filter(error_code="throttled")
    assert rows.exclude(ip="other").count() == request_log.MAX_GROUP_IPS
    assert rows.get(ip="other").count == 5


def test_a_cancelled_key_is_logged_in_its_workspace_with_the_ip(api, new_key, user, template):
    keys.cancel_key(new_key.api_key, by=user)
    for _ in range(3):
        response = api.post(URL, payload(), format="json", REMOTE_ADDR="203.0.113.77")
        assert response.status_code == 401
    row = ApiRequest.objects.get()
    assert row.error_code == "invalid_api_key" and row.count == 3
    assert row.ip == "203.0.113.77"
    assert row.error_message == "The key was cancelled."


# --- Activity list ------------------------------------------------------------------------------


def test_the_activity_list_shows_ip_and_filters(api, auth_client, template):
    api.post(URL, payload(reference="a"), format="json", REMOTE_ADDR="203.0.113.1")
    api.post(URL, payload(reference="b", template="nope"), format="json", REMOTE_ADDR="192.0.2.4")
    items = auth_client().get(ACTIVITY).json()["results"]
    assert [item["reference"] for item in items] == ["b", "a"]
    assert items[0]["ip"] == "192.0.2.4" and items[0]["new_ip"] is True
    assert items[0]["status"] == "refused" and items[0]["error_code"] == "template_not_found"
    assert items[1]["status"] == "queued" and items[1]["phone_masked"] == "+9198******10"
    assert "phone" not in items[1]

    by_ip = auth_client().get(ACTIVITY, {"ip": "203.0.113.1"}).json()["results"]
    assert [item["reference"] for item in by_ip] == ["a"]
    refused = auth_client().get(ACTIVITY, {"outcome": "refused"}).json()["results"]
    assert [item["reference"] for item in refused] == ["b"]


def test_a_failed_message_shows_its_reason(api, auth_client, template):
    api.post(URL, payload(), format="json")
    Message.objects.update(status="failed", error_code="131026", error_message="Undeliverable")
    item = auth_client().get(ACTIVITY).json()["results"][0]
    assert item["status"] == "failed"
    assert item["error_code"] == "131026"


def test_a_message_waiting_after_the_speed_limit_shows_no_error(api, auth_client, template):
    api.post(URL, payload(), format="json")
    Message.objects.update(
        status="queued", error_code="130429", error_message="Waiting: Meta's speed limit."
    )
    item = auth_client().get(ACTIVITY).json()["results"][0]
    assert item["status"] == "queued"
    assert (item["error_code"], item["error_message"]) == ("", "")


@pytest.mark.parametrize("role", [Role.AGENT, Role.VIEWER])
def test_the_activity_list_is_for_owners_and_admins(auth_client, role):
    assert auth_client(role).get(ACTIVITY).status_code == 403
    assert auth_client(Role.ADMIN).get(ACTIVITY).status_code == 200


def test_the_activity_list_is_tenant_isolated(api, auth_client, other_workspace, template):
    api.post(URL, payload(), format="json")
    key_client("upc_live_" + "u" * 43).post(URL, payload(), format="json")
    row = ApiRequest.objects.get()
    assert_tenant_isolated(
        auth_client(workspace=other_workspace), object_id=row.pk, list_url=ACTIVITY
    )
    ids = {item["id"] for item in auth_client().get(ACTIVITY).json()["results"]}
    assert ids == {str(row.pk)}  # platform-only rows never show


# --- Retention ----------------------------------------------------------------------------------


def test_the_clean_up(api, template):
    api.post(URL, payload(reference="old"), format="json")
    api.post(URL, payload(reference="old-refused", template="nope"), format="json")
    api.post(URL, payload(reference="new"), format="json")
    key_client("upc_live_" + "u" * 43).post(URL, payload(), format="json")
    old = timezone.now() - timedelta(days=91)
    ApiRequest.objects.filter(reference__startswith="old").update(created_at=old)
    ApiAccessFailure.objects.update(created_at=timezone.now() - timedelta(days=31))

    from apps.developer_api.tasks import prune_requests

    result = prune_requests()
    assert result == {
        "stripped": 1,
        "deleted_log": 1,
        "deleted_references": 0,
        "deleted_failures": 1,
    }
    assert ApiRequest.objects.get(reference="new").stripped is False
    stripped = ApiRequest.objects.get(stripped=True)
    assert stripped.ip == "" and stripped.user_agent == "" and stripped.api_key_id is None
    assert not ApiAccessFailure.objects.exists()
