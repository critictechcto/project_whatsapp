"""Entitlements: plan limits and features per subscription status."""

import json

import pytest
from rest_framework.renderers import JSONRenderer

from apps.billing import entitlements, services
from apps.billing.entitlements import (
    ANALYTICS,
    API_ACCESS,
    CAMPAIGNS,
    COMMERCE,
    CONTACTS,
    FEATURES,
    MEMBERS,
    METRICS,
    WHATSAPP_NUMBERS,
    QuotaExceeded,
)
from apps.billing.models import Plan, Subscription, UsageRecord
from apps.billing.plans import DEFAULT_PLANS
from apps.billing.tests.helpers import legacy_plan
from apps.contacts.factories import ContactFactory
from apps.tenants.factories import MembershipFactory
from apps.whatsapp.factories import PhoneNumberFactory
from common.exceptions import Conflict, api_exception_handler

pytestmark = pytest.mark.django_db


def set_status(workspace, status: str, plan: str = "complete") -> None:
    subscription = services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status=status, plan_id=plan)
    entitlements.clear_cache(workspace)


def test_entitlement_keys():
    assert entitlements.METRICS == ("whatsapp_numbers", "members", "contacts")
    assert set(entitlements.FEATURES) == {
        entitlements.CAMPAIGNS,
        entitlements.SCHEDULED_CAMPAIGNS,
        entitlements.KEYWORD_AUTOMATIONS,
        entitlements.API_ACCESS,
        entitlements.COMMERCE,
        entitlements.CHATBOT_FLOWS,
        entitlements.ANALYTICS,
    }
    assert entitlements.COMMERCE == "commerce"
    assert entitlements.ANALYTICS == "analytics"
    assert entitlements.CAMPAIGNS == "campaigns"


def test_unknown_keys_are_programming_errors(workspace):
    with pytest.raises(ValueError):
        entitlements.has_feature(workspace, "teleport")
    with pytest.raises(ValueError):
        entitlements.remaining_quota(workspace, "planets")
    with pytest.raises(ValueError):
        entitlements.check_quota(workspace, "planets")
    with pytest.raises(ValueError):
        entitlements.record_usage(workspace, CONTACTS, 1, key="")


def test_a_complete_trial_includes_every_built_feature(workspace):
    assert entitlements.get_entitlements(workspace).plan_slug == "complete"
    assert [f for f in FEATURES if entitlements.has_feature(workspace, f)] == [
        f for f in FEATURES if f != API_ACCESS
    ]
    assert entitlements.remaining_quota(workspace, WHATSAPP_NUMBERS) == 2
    assert entitlements.remaining_quota(workspace, CONTACTS) is None


@pytest.mark.parametrize(
    ("plan", "features"),
    [
        ("seller", [COMMERCE, ANALYTICS, "chatbot_flows"]),
        ("marketer", [CAMPAIGNS, "scheduled_campaigns", "keyword_automations", ANALYTICS]),
        (
            "complete",
            [
                CAMPAIGNS,
                "scheduled_campaigns",
                "keyword_automations",
                COMMERCE,
                ANALYTICS,
                "chatbot_flows",
            ],
        ),
    ],
)
def test_each_plan_gates_its_features_and_never_limits_contacts(workspace, plan, features):
    set_status(workspace, "active", plan=plan)
    ContactFactory.create_batch(2, workspace=workspace)

    assert [f for f in FEATURES if entitlements.has_feature(workspace, f)] == features
    assert entitlements.remaining_quota(workspace, CONTACTS) is None
    entitlements.check_quota(workspace, "contacts", 10**6)


def test_every_current_plan_has_unlimited_contacts():
    assert [spec["slug"] for spec in DEFAULT_PLANS] == ["marketer", "seller", "complete"]
    assert all(spec["limits"]["contacts"] is None for spec in DEFAULT_PLANS)
    assert not any(API_ACCESS in spec["features"] for spec in DEFAULT_PLANS)


def test_a_legacy_growth_subscription_keeps_its_limits_and_features(workspace):
    legacy_plan("growth")
    set_status(workspace, "active", plan="growth")
    ContactFactory.create_batch(2, workspace=workspace)

    assert entitlements.get_entitlements(workspace).plan_slug == "growth"
    assert entitlements.has_feature(workspace, API_ACCESS)
    assert entitlements.has_feature(workspace, COMMERCE)
    assert entitlements.remaining_quota(workspace, WHATSAPP_NUMBERS) == 2
    assert entitlements.remaining_quota(workspace, CONTACTS) == 24998
    with pytest.raises(QuotaExceeded):
        entitlements.check_quota(workspace, CONTACTS, amount=24999)


@pytest.mark.parametrize("status", ["trialing", "active", "pending"])
def test_entitled_statuses_get_the_plan(workspace, status):
    set_status(workspace, status, plan="seller")
    ContactFactory.create_batch(2, workspace=workspace)

    # Seller includes the store, analytics and chatbot flows.
    assert [f for f in FEATURES if entitlements.has_feature(workspace, f)] == [
        COMMERCE,
        ANALYTICS,
        "chatbot_flows",
    ]
    assert entitlements.remaining_quota(workspace, WHATSAPP_NUMBERS) == 1
    assert entitlements.remaining_quota(workspace, MEMBERS) == 2  # the owner uses one of three
    assert entitlements.remaining_quota(workspace, CONTACTS) is None
    entitlements.check_quota(workspace, MEMBERS, amount=2)
    with pytest.raises(QuotaExceeded):
        entitlements.check_quota(workspace, MEMBERS, amount=3)


@pytest.mark.parametrize("status", ["halted", "cancelled", "expired"])
def test_restricted_statuses_freeze_usage(workspace, status):
    set_status(workspace, status, plan="seller")
    PhoneNumberFactory(waba__workspace=workspace)

    assert not any(entitlements.has_feature(workspace, feature) for feature in FEATURES)
    for metric in METRICS:
        assert entitlements.remaining_quota(workspace, metric) == 0
    entitlements.check_quota(workspace, CONTACTS, amount=0)
    with pytest.raises(QuotaExceeded) as excinfo:
        entitlements.check_quota(workspace, WHATSAPP_NUMBERS)

    exc = excinfo.value
    assert (exc.metric, exc.limit, exc.used) == ("whatsapp_numbers", 1, 1)
    assert status in str(exc)


def test_unlimited_limits(workspace):
    Plan.objects.filter(slug="complete").update(
        limits={"whatsapp_numbers": None, "members": 5, "contacts": None}
    )

    assert entitlements.remaining_quota(workspace, CONTACTS) is None
    assert entitlements.remaining_quota(workspace, WHATSAPP_NUMBERS) is None
    entitlements.check_quota(workspace, CONTACTS, amount=10**9)
    entitlements.check_quota(workspace, WHATSAPP_NUMBERS, amount=10**9)


def test_quota_exceeded_error_envelope_has_details(workspace):
    MembershipFactory.create_batch(4, workspace=workspace)  # 5 members: Complete's limit

    with pytest.raises(QuotaExceeded) as excinfo:
        entitlements.check_quota(workspace, MEMBERS)

    exc = excinfo.value
    assert isinstance(exc, Conflict)
    assert exc.status_code == 409
    assert exc.get_codes() == "quota_exceeded"
    response = api_exception_handler(exc, {})
    assert response.status_code == 409
    assert json.loads(JSONRenderer().render(response.data)) == {
        "error": {
            "code": "quota_exceeded",
            "message": (
                "Your plan allows 5 team members and this workspace has 5. "
                "Upgrade your plan to add more."
            ),
            "details": {"metric": "members", "limit": 5, "used": 5},
        }
    }


def test_plain_quota_exceeded_keeps_the_default_envelope():
    response = api_exception_handler(QuotaExceeded(), {})

    assert response.data["error"]["code"] == "quota_exceeded"
    assert response.data["error"]["details"] is None
    assert QuotaExceeded().get_codes() == "quota_exceeded"


def test_the_plan_lookup_is_memoised_per_workspace_instance(workspace, django_assert_num_queries):
    assert entitlements.has_feature(workspace, CAMPAIGNS)

    with django_assert_num_queries(0):
        assert entitlements.has_feature(workspace, CAMPAIGNS)
        assert entitlements.get_entitlements(workspace).plan_slug == "complete"

    set_status(workspace, "expired")
    assert not entitlements.has_feature(workspace, CAMPAIGNS)


def test_record_usage_is_idempotent_on_key(workspace, other_workspace):
    entitlements.record_usage(workspace, CONTACTS, 5, key="contacts:import:1")
    entitlements.record_usage(workspace, CONTACTS, 7, key="contacts:import:1")
    entitlements.record_usage(other_workspace, CONTACTS, 1, key="contacts:import:1")

    assert list(
        UsageRecord.objects.filter(workspace=workspace).values_list("amount", flat=True)
    ) == [5]
    assert UsageRecord.objects.filter(workspace=other_workspace).count() == 1
    with pytest.raises(ValueError):
        entitlements.record_usage(workspace, CONTACTS, 1, key="k" * 256)


# --- awaiting_payment (docs/contracts/billing-paid-trial.md, "Status semantics") --------------


def test_awaiting_payment_turns_features_off_and_blocks_sending(workspace):
    set_status(workspace, entitlements.AWAITING_PAYMENT)
    ContactFactory.create_batch(2, workspace=workspace)

    current = entitlements.get_entitlements(workspace)
    assert current.status == "awaiting_payment"
    assert current.restricted
    assert current.can_send is False
    assert entitlements.can_send(workspace) is False
    assert not any(entitlements.has_feature(workspace, feature) for feature in FEATURES)
    # Members and contacts stay at current usage, like the restricted baseline.
    assert entitlements.remaining_quota(workspace, MEMBERS) == 0
    assert entitlements.remaining_quota(workspace, CONTACTS) == 0
    assert entitlements.effective_limit(workspace, MEMBERS, 1) == 1
    assert entitlements.effective_limit(workspace, CONTACTS, 2) == 2
    with pytest.raises(QuotaExceeded) as excinfo:
        entitlements.check_quota(workspace, CONTACTS)
    assert (excinfo.value.metric, excinfo.value.limit, excinfo.value.used) == ("contacts", 2, 2)
    assert "Start your trial" in str(excinfo.value)
    with pytest.raises(QuotaExceeded):
        entitlements.check_quota(workspace, MEMBERS)


def test_awaiting_payment_allows_one_whatsapp_number(workspace):
    set_status(workspace, entitlements.AWAITING_PAYMENT)

    assert entitlements.remaining_quota(workspace, WHATSAPP_NUMBERS) == 1
    assert entitlements.effective_limit(workspace, WHATSAPP_NUMBERS, 0) == 1
    entitlements.check_quota(workspace, WHATSAPP_NUMBERS)
    with pytest.raises(QuotaExceeded) as excinfo:
        entitlements.check_quota(workspace, WHATSAPP_NUMBERS, amount=2)
    assert (excinfo.value.limit, excinfo.value.used) == (1, 0)

    PhoneNumberFactory(waba__workspace=workspace)

    assert entitlements.remaining_quota(workspace, WHATSAPP_NUMBERS) == 0
    with pytest.raises(QuotaExceeded) as excinfo:
        entitlements.check_quota(workspace, WHATSAPP_NUMBERS)
    exc = excinfo.value
    assert (exc.metric, exc.limit, exc.used) == ("whatsapp_numbers", 1, 1)
    response = api_exception_handler(exc, {})
    assert response.status_code == 409
    assert json.loads(JSONRenderer().render(response.data))["error"] == {
        "code": "quota_exceeded",
        "message": "Start your trial or choose a plan to add more WhatsApp numbers.",
        "details": {"metric": "whatsapp_numbers", "limit": 1, "used": 1},
    }


def test_awaiting_payment_number_limit_is_never_below_usage(workspace):
    PhoneNumberFactory.create_batch(2, waba__workspace=workspace)
    set_status(workspace, entitlements.AWAITING_PAYMENT)

    assert entitlements.effective_limit(workspace, WHATSAPP_NUMBERS, 2) == 2
    assert entitlements.remaining_quota(workspace, WHATSAPP_NUMBERS) == 0
    entitlements.check_quota(workspace, WHATSAPP_NUMBERS, amount=0)
    with pytest.raises(QuotaExceeded) as excinfo:
        entitlements.check_quota(workspace, WHATSAPP_NUMBERS)
    assert (excinfo.value.limit, excinfo.value.used) == (2, 2)


@pytest.mark.parametrize("status", ["trialing", "active", "pending"])
def test_entitled_statuses_can_send(workspace, status):
    set_status(workspace, status)

    assert entitlements.can_send(workspace) is True
    assert entitlements.send_block_reason(workspace) is None
    assert entitlements.get_entitlements(workspace).can_send is True


def test_awaiting_payment_reason_is_trial_required(workspace):
    set_status(workspace, entitlements.AWAITING_PAYMENT)

    assert entitlements.send_block_reason(workspace) == "trial_required"


@pytest.mark.parametrize("status", ["halted", "cancelled", "expired"])
def test_ended_access_blocks_sending_with_plan_ended(workspace, status):
    """docs/contracts/billing-paid-trial.md, "When access ends"."""
    set_status(workspace, status)

    current = entitlements.get_entitlements(workspace)
    assert current.can_send is False
    assert current.send_block_reason == "plan_ended"
    assert entitlements.can_send(workspace) is False
    assert entitlements.send_block_reason(workspace) == "plan_ended"


@pytest.mark.parametrize("status", ["halted", "cancelled", "expired"])
def test_restricted_statuses_get_no_free_number(workspace, status):
    """The one-number allowance is for awaiting_payment only; the restricted baseline is usage."""
    set_status(workspace, status)

    assert entitlements.effective_limit(workspace, WHATSAPP_NUMBERS, 0) == 0
    assert entitlements.remaining_quota(workspace, WHATSAPP_NUMBERS) == 0
    with pytest.raises(QuotaExceeded) as excinfo:
        entitlements.check_quota(workspace, WHATSAPP_NUMBERS)
    assert (excinfo.value.limit, excinfo.value.used) == (0, 0)


def test_status_sets_are_unchanged():
    assert {"trialing", "active", "pending"} == entitlements.ENTITLED_STATUSES
    assert {"halted", "cancelled", "expired"} == entitlements.RESTRICTED_STATUSES
    assert entitlements.AWAITING_PAYMENT not in entitlements.ENTITLED_STATUSES
    assert entitlements.AWAITING_PAYMENT not in entitlements.RESTRICTED_STATUSES
