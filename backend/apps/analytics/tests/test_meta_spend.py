"""GET /api/v1/analytics/meta-spend/ (docs/contracts/analytics.md, "GET meta-spend/")."""

from datetime import datetime, timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.billing import entitlements
from apps.inbox.factories import ConversationFactory
from apps.whatsapp.factories import PhoneNumberFactory
from common.roles import Role
from common.testing import make_api_client

from .helpers import NOW, backdate, message, set_plan, url

pytestmark = pytest.mark.django_db

RATES = {
    "MARKETING": "0.8631",
    "UTILITY": "0.1150",
    "AUTHENTICATION": "0.1150",
    "SERVICE": "0.1150",
}


@pytest.fixture(autouse=True)
def rate_card(settings):
    settings.WHATSAPP_RATE_CARD_INR = dict(RATES)
    settings.WHATSAPP_FREE_SERVICE_PER_NUMBER = 2
    settings.WHATSAPP_RATES_AS_OF = "2026-10-01"


def priced(conversation, when, category, billable, count=1, **fields):
    for _ in range(count):
        message(conversation, when, pricing_category=category, billable=billable, **fields)


def spend(client, **params):
    response = client.get(url("meta-spend", **params))
    assert response.status_code == 200, response.content
    return response.json()


def by_number(body) -> dict:
    return {row["phone_number_id"]: row for row in body["numbers"]}


def error(response) -> dict:
    return response.json()["error"]


# --- maths -------------------------------------------------------------------------------------


def test_estimates_per_number_and_category(client, workspace, conversation):
    idle = PhoneNumberFactory(waba=conversation.phone_number.waba)
    priced(conversation, "2026-03-02 10:00", "marketing", True, count=3)
    priced(conversation, "2026-03-03 10:00", "marketing", False)
    priced(conversation, "2026-03-04 10:00", "marketing", None)  # Meta hasn't said yet
    priced(conversation, "2026-03-05 10:00", "utility", True)  # 0.1150 INR = 11.5 paise -> 12
    priced(conversation, "2026-03-06 10:00", "service", False, count=3)  # free service
    priced(conversation, "2026-03-07 10:00", "marketing_lite", True)  # no rate on the card
    # Not counted: inbound, no pricing yet, another month.
    message(conversation, "2026-03-08 10:00", inbound=True)
    message(conversation, "2026-03-08 10:00", status="queued")
    priced(conversation, "2026-02-27 10:00", "marketing", True)

    body = spend(client)

    assert body["month"] == "2026-03"
    assert body["time_zone"] == "Asia/Kolkata"
    assert body["rates_as_of"] == "2026-10-01"
    assert body["free_service_per_number"] == 2
    assert body["rates"] == {
        "marketing": "0.8631",
        "utility": "0.1150",
        "authentication": "0.1150",
        "service": "0.1150",
    }
    numbers = by_number(body)
    assert set(numbers) == {str(conversation.phone_number.pk), str(idle.pk)}
    busy = numbers[str(conversation.phone_number.pk)]
    assert busy["display_phone_number"] == conversation.phone_number.display_phone_number
    assert busy["categories"] == [
        # 3 x 0.8631 INR = 258.93 paise -> 259
        {
            "category": "marketing",
            "messages": 5,
            "billable": 3,
            "unknown": 1,
            "estimated_paise": 259,
        },
        {"category": "utility", "messages": 1, "billable": 1, "unknown": 0, "estimated_paise": 12},
        {"category": "service", "messages": 3, "billable": 0, "unknown": 0, "estimated_paise": 0},
        {
            "category": "marketing_lite",
            "messages": 1,
            "billable": 1,
            "unknown": 0,
            "estimated_paise": 0,
        },
    ]
    assert busy["service_free_used"] == 2  # capped at the free allowance, for display
    assert busy["estimated_paise"] == 271
    assert numbers[str(idle.pk)] == {
        "phone_number_id": str(idle.pk),
        "display_phone_number": idle.display_phone_number,
        "categories": [],
        "service_free_used": 0,
        "estimated_paise": 0,
    }
    assert body["total_estimated_paise"] == 271
    assert body["payment_issue"] == {
        "failed_last_7_days": 0,
        "last_failed_at": None,
        "active": False,
    }


def test_rounding_is_per_category_row_half_up(client, conversation, settings):
    settings.WHATSAPP_RATE_CARD_INR = {**RATES, "UTILITY": "0.1150", "AUTHENTICATION": "0.1149"}
    priced(conversation, "2026-03-02 10:00", "utility", True)  # 11.5 -> 12
    priced(conversation, "2026-03-02 10:00", "authentication", True)  # 11.49 -> 11
    priced(conversation, "2026-03-02 10:00", "service", True, count=3)  # 34.5 -> 35

    number = spend(client)["numbers"][0]

    assert [row["estimated_paise"] for row in number["categories"]] == [12, 11, 35]
    assert number["estimated_paise"] == 58
    assert number["service_free_used"] == 2


def test_categories_are_lower_case(client, conversation):
    priced(conversation, "2026-03-02 10:00", "MARKETING", True)
    priced(conversation, "2026-03-02 11:00", "marketing", True)

    number = spend(client)["numbers"][0]

    assert number["categories"] == [
        {
            "category": "marketing",
            "messages": 2,
            "billable": 2,
            "unknown": 0,
            "estimated_paise": 173,
        }
    ]


def test_service_free_used_counts_every_service_message(client, conversation):
    priced(conversation, "2026-03-02 10:00", "service", False)

    number = spend(client)["numbers"][0]

    assert number["service_free_used"] == 1
    assert number["estimated_paise"] == 0


def test_no_numbers_gives_an_empty_report(client):
    body = spend(client)

    assert body["numbers"] == []
    assert body["total_estimated_paise"] == 0


# --- month -------------------------------------------------------------------------------------


def test_month_selects_a_past_month(client, conversation):
    priced(conversation, "2026-02-27 10:00", "marketing", True)
    priced(conversation, "2026-03-02 10:00", "marketing", True, count=2)

    body = spend(client, month="2026-02")

    assert body["month"] == "2026-02"
    assert body["numbers"][0]["categories"][0]["messages"] == 1


def test_twelve_months_back_is_the_limit(client):
    assert spend(client, month="2025-03")["month"] == "2025-03"

    response = client.get(url("meta-spend", month="2025-02"))
    assert response.status_code == 400
    assert error(response)["code"] == "invalid"
    assert "month" in error(response)["details"]


def test_future_month_is_invalid(client):
    response = client.get(url("meta-spend", month="2026-04"))

    assert response.status_code == 400
    assert error(response)["code"] == "invalid"
    assert "month" in error(response)["details"]


@pytest.mark.parametrize("value", ["2026-3", "2026-13", "2026-00", "march", "2026-03-01"])
def test_malformed_month_is_invalid(client, value):
    response = client.get(url("meta-spend", month=value))

    assert response.status_code == 400
    assert error(response)["code"] == "invalid"
    assert "month" in error(response)["details"]


def test_month_boundaries_use_the_workspace_time_zone(client, workspace, conversation):
    # 02:00 IST on 1 March is still 28 February (20:30) in UTC.
    priced(conversation, "2026-03-01 02:00", "marketing", True)

    assert spend(client, month="2026-03")["numbers"][0]["categories"][0]["messages"] == 1
    assert spend(client, month="2026-02")["numbers"][0]["categories"] == []

    workspace.time_zone = "UTC"
    workspace.save(update_fields=["time_zone"])
    utc_march = spend(client, month="2026-03")
    assert utc_march["time_zone"] == "UTC"
    assert utc_march["numbers"][0]["categories"] == []
    assert spend(client, month="2026-02")["numbers"][0]["categories"][0]["messages"] == 1


def test_default_month_is_the_current_month_in_the_workspace_time_zone(
    time_machine, auth_client, workspace
):
    # 20:00 UTC on 31 March is already 1 April in IST.
    time_machine.move_to(NOW.replace(month=4, day=1, hour=1, minute=30), tick=False)
    client = auth_client()

    assert spend(client)["month"] == "2026-04"
    workspace.time_zone = "UTC"
    workspace.save(update_fields=["time_zone"])
    assert spend(client)["month"] == "2026-03"


# --- payment issue -----------------------------------------------------------------------------


def test_payment_issue_counts_131042_failures_in_the_last_7_days(client, conversation):
    def failed(days_ago, code="131042", **fields):
        msg = message(conversation, "2026-03-01 10:00", status="failed", error_code=code, **fields)
        return backdate(msg, timezone.now() - timedelta(days=days_ago), "failed_at")

    latest = failed(2)
    failed(6.9)
    failed(7.1)  # outside the window
    failed(1, code="131026")  # another error
    failed(1, direction="inbound", source="inbound")  # not outbound

    issue = spend(client)["payment_issue"]

    assert issue["failed_last_7_days"] == 2
    assert datetime.fromisoformat(issue["last_failed_at"]) == latest.failed_at
    # Independent of the month shown.
    assert spend(client, month="2025-12")["payment_issue"]["failed_last_7_days"] == 2


# --- access, isolation, caching, queries ---------------------------------------------------------


@pytest.mark.parametrize("plan", ["seller", "marketer", "complete"])
def test_every_plan_can_read(client, workspace, plan):
    set_plan(workspace, plan)

    assert client.get(url("meta-spend")).status_code == 200


def test_no_plan_feature_is_needed(client, monkeypatch):
    # Like legacy Starter or an expired subscription: no analytics, no features at all.
    monkeypatch.setattr(entitlements, "has_feature", lambda workspace, feature: False)

    assert client.get(url("overview")).status_code == 409
    assert client.get(url("meta-spend")).status_code == 200


def test_every_role_can_read(frozen, auth_client):
    assert auth_client(Role.VIEWER).get(url("meta-spend")).status_code == 200


def test_non_members_get_404(frozen, other_workspace, workspace):
    stranger = other_workspace.memberships.get().user

    response = make_api_client(stranger, workspace).get(url("meta-spend"))

    assert response.status_code == 404


def test_tenant_isolation(client, workspace, other_workspace, conversation):
    theirs = ConversationFactory(workspace=other_workspace)
    priced(theirs, "2026-03-02 10:00", "marketing", True, count=4)
    failed = message(theirs, "2026-03-02 10:00", status="failed", error_code="131042")
    backdate(failed, timezone.now() - timedelta(days=1), "failed_at")

    body = spend(client)

    assert [row["phone_number_id"] for row in body["numbers"]] == [
        str(conversation.phone_number.pk)
    ]
    assert str(theirs.phone_number.pk) not in str(body)
    assert body["numbers"][0]["categories"] == []
    assert body["total_estimated_paise"] == 0
    assert body["payment_issue"]["failed_last_7_days"] == 0


def test_cached_for_a_minute(client, conversation):
    assert spend(client)["total_estimated_paise"] == 0
    priced(conversation, "2026-03-02 10:00", "marketing", True)

    assert spend(client)["total_estimated_paise"] == 0  # served from the cache
    cache.clear()
    assert spend(client)["total_estimated_paise"] == 86


# User and membership lookups, then numbers, usage, the payment issue count and the
# unresolved-131042 check (failed messages, then accepted ones).
MAX_QUERIES = 8


@pytest.mark.parametrize("size", [1, 4])
def test_query_count_is_bounded(client, workspace, django_assert_max_num_queries, size):
    for index in range(size):
        conversation = ConversationFactory(workspace=workspace)
        PhoneNumberFactory(waba=conversation.phone_number.waba)  # an idle number too
        for category in ("marketing", "utility", "service", f"other_{index}"):
            priced(conversation, "2026-03-02 10:00", category, True)
            priced(conversation, "2026-03-03 10:00", category, None)
        failed = message(conversation, "2026-03-02 10:00", status="failed", error_code="131042")
        backdate(failed, timezone.now() - timedelta(days=1), "failed_at")
    cache.clear()

    with django_assert_max_num_queries(MAX_QUERIES):
        body = spend(client)

    assert len(body["numbers"]) == size * 2
    assert body["payment_issue"]["failed_last_7_days"] == size
