"""The ``order_alert_unsent`` alert: order alerts that didn't reach the seller's WhatsApp."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.analytics import alerts
from apps.analytics.models import AlertSeen
from apps.billing import entitlements
from apps.seller_alerts import services as seller_services
from apps.seller_alerts import tasks as seller_tasks
from apps.seller_alerts.factories import AlertMessageFactory, AlertRecipientFactory
from apps.seller_alerts.models import ALL_ALERT_EVENTS, AlertMessage
from common.roles import Role
from common.testing import make_api_client

from .helpers import NOW, url

pytestmark = pytest.mark.django_db

KIND = "order_alert_unsent"
Kind = AlertMessage.Kind
Status = AlertMessage.Status


def get_alerts(client) -> dict:
    response = client.get(url("alerts"))
    assert response.status_code == 200, response.content
    return response.json()


def kinds(body) -> list[str]:
    return [alert["kind"] for alert in body["alerts"]]


def only(body) -> dict:
    matching = [alert for alert in body["alerts"] if alert["kind"] == KIND]
    assert len(matching) == 1, body
    return matching[0]


@pytest.fixture
def recipient(workspace):
    return AlertRecipientFactory(workspace=workspace, name="Meera")


def alert_message(
    recipient,
    code,
    *,
    hours_ago: float = 1,
    waited: timedelta = timedelta(minutes=1),
    kind=Kind.NEW_ORDER,
    status=Status.FAILED,
):
    """An alert to ``recipient`` created ``waited`` before it ended ``status`` with ``code``, which
    was ``hours_ago`` before the frozen now."""
    message = AlertMessageFactory(
        recipient=recipient, kind=kind, status=status, error_code=code, wamid=None
    )
    closed_at = NOW - timedelta(hours=hours_ago)
    AlertMessage.objects.filter(pk=message.pk).update(
        created_at=closed_at - waited, updated_at=closed_at
    )
    message.refresh_from_db()
    return message


def test_the_codes_are_seller_alerts_own():
    assert alerts.ORDER_ALERT_UNKNOWN == seller_services.NETWORK_UNKNOWN
    assert alerts.ORDER_ALERT_NOT_SENT == seller_tasks.NOT_SENT
    assert alerts.ORDER_ALERT_EXPIRED == seller_tasks.EXPIRED
    assert alerts.ORDER_ALERT_EXPIRES_AFTER == seller_tasks.ALERT_EXPIRES_AFTER
    assert {str(kind) for kind in alerts.ORDER_ALERT_KINDS} == set(ALL_ALERT_EVENTS)


def test_a_send_with_no_clear_answer_from_meta(client, recipient):
    message = alert_message(recipient, "network_unknown", hours_ago=2)

    alert = only(get_alerts(client))
    assert alert["level"] == "attention"
    assert alert["area"] == "orders"
    assert alert["setup"] is False
    assert alert["subject"] is None
    assert alert["code"] == "network_unknown"
    assert alert["count"] == 1
    assert alert["since"] is not None
    assert alert["action_role"] == "viewer"
    assert alert["seen_key"] == f"order_alert_unsent:{message.pk}"
    assert alert["key"] == KIND


def test_a_meta_refusal_and_the_count_of_every_kind(client, recipient):
    alert_message(recipient, "131026", hours_ago=3, kind=Kind.NEW_BOOKING)
    alert_message(recipient, "131047", hours_ago=2, kind=Kind.NEEDS_ATTENTION)
    newest = alert_message(recipient, "131026", hours_ago=1, kind=Kind.ORDER_CANCELLED)

    alert = only(get_alerts(client))
    assert alert["code"] == "131026"  # the newest failure's code
    assert alert["count"] == 3
    assert alert["seen_key"] == f"order_alert_unsent:{newest.pk}"


def test_one_that_may_have_reached_the_seller_sets_the_wording(client, recipient):
    alert_message(recipient, "network_unknown", hours_ago=3)
    alert_message(recipient, "131026", hours_ago=1)

    alert = only(get_alerts(client))
    assert alert["code"] == "network_unknown"
    assert alert["count"] == 2


def test_not_sent_is_not_a_problem(client, recipient):
    # The number no longer gets this alert, or the order is gone.
    alert_message(recipient, "not_sent")

    assert KIND not in kinds(get_alerts(client))


def test_expired_counts_only_after_waiting_six_hours(client, recipient):
    # Closed sooner: the order moved on (or the number or order is gone), so the seller knows.
    alert_message(recipient, "expired", waited=timedelta(minutes=20))
    assert KIND not in kinds(get_alerts(client))

    # Never sent in 6 hours (the workers were down): the seller was never told of the order.
    alert_message(recipient, "expired", waited=timedelta(hours=6, minutes=5))
    alert = only(get_alerts(client))
    assert alert["code"] == "expired"
    assert alert["count"] == 1


def test_only_failed_order_alerts(client, recipient):
    alert_message(recipient, "131026", kind=Kind.VERIFY)
    alert_message(recipient, "network_unknown", kind=Kind.REPLY)
    for status in (Status.QUEUED, Status.SENDING, Status.SENT, Status.DELIVERED, Status.READ):
        alert_message(recipient, "", status=status)

    assert KIND not in kinds(get_alerts(client))


def test_failures_older_than_48_hours_do_not_count(client, recipient):
    alert_message(recipient, "131026", hours_ago=49)
    assert KIND not in kinds(get_alerts(client))

    alert_message(recipient, "131026", hours_ago=47)
    assert only(get_alerts(client))["count"] == 1


def test_clears_once_the_window_passes_the_newest_failure(
    client, auth_client, recipient, time_machine
):
    alert_message(recipient, "network_unknown", hours_ago=1)
    assert KIND in kinds(get_alerts(client))

    # A fresh sign-in after each jump: an access token from the frozen start has expired by then.
    time_machine.move_to(NOW + timedelta(hours=46), tick=False)
    assert KIND in kinds(get_alerts(auth_client()))

    time_machine.move_to(NOW + timedelta(hours=47, minutes=1), tick=False)
    assert KIND not in kinds(get_alerts(auth_client()))


def test_clears_when_seen_per_member_until_a_new_failure(client, auth_client, recipient):
    alert_message(recipient, "131026", hours_ago=2)
    first = only(get_alerts(client))

    response = client.post(url("alerts/seen"), {"key": first["seen_key"]}, format="json")
    assert response.status_code == 204
    assert KIND not in kinds(get_alerts(client))
    # Seen is per member.
    assert KIND in kinds(get_alerts(auth_client(Role.AGENT)))

    # A newer failure names a new seen key, so it shows again, with every failure of the window.
    newer = alert_message(recipient, "network_unknown", hours_ago=1)
    again = only(get_alerts(client))
    assert again["seen_key"] == f"order_alert_unsent:{newer.pk}"
    assert again["count"] == 2


@pytest.mark.parametrize("role", [Role.VIEWER, Role.AGENT, Role.ADMIN, Role.OWNER])
def test_every_member_sees_it_and_can_mark_it_seen(auth_client, frozen, recipient, role):
    alert_message(recipient, "131026")
    member = auth_client(role)

    alert = only(get_alerts(member))
    # Orders is readable by every member: nobody is told to ask an admin.
    assert alert["action_role"] == "viewer"
    response = member.post(url("alerts/seen"), {"key": alert["seen_key"]}, format="json")
    assert response.status_code == 204
    assert KIND not in kinds(get_alerts(member))


def test_needs_the_commerce_feature(client, recipient, monkeypatch):
    alert_message(recipient, "131026")
    real = entitlements.has_feature
    monkeypatch.setattr(
        entitlements,
        "has_feature",
        lambda ws, feature: False if feature == entitlements.COMMERCE else real(ws, feature),
    )

    assert KIND not in kinds(get_alerts(client))


def test_tenant_isolation(client, workspace, other_workspace, recipient):
    theirs = AlertRecipientFactory(workspace=other_workspace, name="Arjun")
    other = alert_message(theirs, "131026")

    assert KIND not in kinds(get_alerts(client))
    # Another workspace's alert is not a seen key here.
    response = client.post(
        url("alerts/seen"), {"key": f"order_alert_unsent:{other.pk}"}, format="json"
    )
    assert response.status_code == 400
    assert not AlertSeen.objects.exists()

    # And the other way round: ours don't show there.
    alert_message(recipient, "network_unknown")
    theirs_body = get_alerts(
        make_api_client(other_workspace.memberships.get().user, other_workspace)
    )
    assert only(theirs_body)["count"] == 1
    assert only(get_alerts(client))["count"] == 1


def test_seen_key_must_be_an_order_alert(client, recipient):
    verify = alert_message(recipient, "131026", kind=Kind.VERIFY)

    for key in (f"order_alert_unsent:{verify.pk}", "order_alert_unsent:", "order_alert_unsent:x"):
        response = client.post(url("alerts/seen"), {"key": key}, format="json")
        assert response.status_code == 400, key
    assert not AlertSeen.objects.exists()


def test_query_count_does_not_grow_with_failures(client, recipient):
    get_alerts(client)  # creates the subscription row once
    alert_message(recipient, "131026")
    with CaptureQueriesContext(connection) as small:
        get_alerts(client)

    for index in range(30):
        alert_message(recipient, "network_unknown" if index % 2 else "131026", hours_ago=2)
    with CaptureQueriesContext(connection) as large:
        body = get_alerts(client)

    assert only(body)["count"] == 31
    assert len(large.captured_queries) == len(small.captured_queries)


def test_no_failures_cost_one_query(client, recipient):
    get_alerts(client)
    with CaptureQueriesContext(connection) as none:
        get_alerts(client)
    alert_message(recipient, "131026")
    with CaptureQueriesContext(connection) as some:
        get_alerts(client)

    # The aggregate always runs; the newest row and the seen keys only when there is a failure.
    assert len(some.captured_queries) - len(none.captured_queries) == 2


def test_the_cache_key_carries_the_new_version(client, workspace, recipient, settings):
    settings.ANALYTICS_ALERTS_CACHE_SECONDS = 30
    # What a deploy of the previous version left in the cache: no order alert rule yet.
    cache.set(f"analytics:alerts:v2:{workspace.pk}", ([], 1), 30)
    alert_message(recipient, "131026")

    assert alerts.ALERTS_CACHE_VERSION == 3
    assert KIND in kinds(get_alerts(client))
    assert cache.get(f"analytics:alerts:v3:{workspace.pk}") is not None
