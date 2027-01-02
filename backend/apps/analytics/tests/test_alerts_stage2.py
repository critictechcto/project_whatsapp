"""Workspace alerts for templates, billing, the store and the member's account."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.analytics.models import AlertSeen
from apps.automations.factories import AutomationRuleFactory, FlowFactory, FlowVersionFactory
from apps.automations.models import Flow
from apps.billing import entitlements
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.campaigns.factories import CampaignFactory
from apps.campaigns.models import Campaign
from apps.catalog.factories import MetaCatalogFactory
from apps.catalog.models import MetaCatalog
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.payments.models import PaymentAccount
from apps.whatsapp.factories import PhoneNumberFactory
from common.roles import Role

from .helpers import url

pytestmark = pytest.mark.django_db

TStatus = MessageTemplate.Status
SubStatus = Subscription.Status


def now():
    return timezone.now()


def get_alerts(client) -> dict:
    response = client.get(url("alerts"))
    assert response.status_code == 200, response.content
    return response.json()


def kinds(body) -> list[str]:
    return [alert["kind"] for alert in body["alerts"]]


def only(body, kind) -> dict:
    matching = [alert for alert in body["alerts"] if alert["kind"] == kind]
    assert len(matching) == 1, body
    return matching[0]


@pytest.fixture
def phone(workspace):
    return PhoneNumberFactory(waba__workspace=workspace, is_default=True)


@pytest.fixture
def client(auth_client, phone):
    return auth_client()


def set_subscription(workspace, **fields):
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(**fields)
    entitlements.clear_cache(workspace)


# --- Templates -----------------------------------------------------------------------------------


def template(phone, status, **fields):
    return MessageTemplateFactory(waba=phone.waba, status=status, **fields)


def send_template_action(template_id) -> dict:
    return {"type": "send_template", "config": {"template_id": str(template_id), "body_params": []}}


def test_paused_template_only_while_something_sends_it(client, workspace, phone):
    paused = template(phone, TStatus.PAUSED, name="diwali_offer", language="en")
    assert kinds(get_alerts(client)) == []  # nothing uses it

    CampaignFactory(phone_number=phone, template=paused, status=Campaign.Status.SCHEDULED)
    AutomationRuleFactory(workspace=workspace, actions=[send_template_action(paused.pk)])
    AutomationRuleFactory(
        workspace=workspace, actions=[send_template_action(paused.pk)], is_active=False
    )  # off: doesn't count

    alert = only(get_alerts(client), "template_paused")
    assert alert["level"] == "attention"
    assert alert["area"] == "templates"
    assert alert["count"] == 2
    assert alert["subject"] == {
        "type": "template",
        "id": str(paused.pk),
        "name": "diwali_offer (en)",
    }

    MessageTemplate.objects.filter(pk=paused.pk).update(status=TStatus.APPROVED)
    assert kinds(get_alerts(client)) == []


def test_disabled_template_in_an_active_flow(client, workspace, phone):
    disabled = template(phone, TStatus.DISABLED)
    graph = {
        "nodes": [
            {"id": "start", "type": "start", "config": {}},
            {"id": "t", "type": "send_template", "config": {"template_id": str(disabled.pk)}},
        ],
        "edges": [],
    }
    flow = FlowFactory(workspace=workspace, status=Flow.Status.ACTIVE, draft_graph=graph)
    version = FlowVersionFactory(flow=flow)
    Flow.objects.filter(pk=flow.pk).update(published_version=version)

    assert only(get_alerts(client), "template_disabled")["count"] == 1

    Flow.objects.filter(pk=flow.pk).update(status=Flow.Status.PAUSED)
    assert kinds(get_alerts(client)) == []


def test_rules_and_flows_count_only_with_their_plan_features(client, workspace, phone, monkeypatch):
    paused = template(phone, TStatus.PAUSED)
    AutomationRuleFactory(workspace=workspace, actions=[send_template_action(paused.pk)])  # keyword
    graph = {
        "nodes": [{"id": "t", "type": "send_template", "config": {"template_id": str(paused.pk)}}],
        "edges": [],
    }
    flow = FlowFactory(workspace=workspace, status=Flow.Status.ACTIVE, draft_graph=graph)
    Flow.objects.filter(pk=flow.pk).update(published_version=FlowVersionFactory(flow=flow))
    assert only(get_alerts(client), "template_paused")["count"] == 2

    real = entitlements.has_feature
    off = {entitlements.KEYWORD_AUTOMATIONS, entitlements.CHATBOT_FLOWS}
    monkeypatch.setattr(
        entitlements, "has_feature", lambda ws, feature: feature not in off and real(ws, feature)
    )
    assert kinds(get_alerts(client)) == []  # neither can send it on this plan


def test_recent_rejections_never_push_out_a_paused_template_in_use(client, phone):
    paused = template(phone, TStatus.PAUSED)
    MessageTemplate.objects.filter(pk=paused.pk).update(updated_at=now() - timedelta(days=5))
    CampaignFactory(phone_number=phone, template=paused, status=Campaign.Status.SCHEDULED)
    for _ in range(25):
        template(phone, TStatus.REJECTED)

    body = get_alerts(client)

    assert only(body, "template_paused")["subject"]["id"] == str(paused.pk)


def test_finished_campaigns_do_not_keep_a_paused_template_alert(client, phone):
    paused = template(phone, TStatus.PAUSED)
    CampaignFactory(phone_number=phone, template=paused, status=Campaign.Status.COMPLETED)

    assert kinds(get_alerts(client)) == []


def test_rejected_template_until_the_member_opens_it(client, auth_client, phone):
    rejected = template(phone, TStatus.REJECTED)
    old = template(phone, TStatus.REJECTED)
    MessageTemplate.objects.filter(pk=old.pk).update(updated_at=now() - timedelta(days=30))

    alert = only(get_alerts(client), "template_rejected")
    assert alert["subject"]["id"] == str(rejected.pk)
    assert alert["seen_key"] == f"template_rejected:{rejected.pk}"
    assert alert["action_role"] == "viewer"

    response = client.post(url("alerts/seen"), {"key": alert["seen_key"]}, format="json")
    assert response.status_code == 204
    assert "template_rejected" not in kinds(get_alerts(client))
    assert "template_rejected" in kinds(get_alerts(auth_client(Role.AGENT)))


# --- Billing -------------------------------------------------------------------------------------


def test_trial_not_started_is_a_setup_step_for_the_owner(client, workspace):
    set_subscription(workspace, status=SubStatus.AWAITING_PAYMENT, trial_ends_at=None)

    alert = only(get_alerts(client), "trial_not_started")
    assert alert["level"] == "attention"
    assert alert["setup"] is True
    assert alert["area"] == "billing"
    assert alert["action_role"] == "owner"


def test_plan_ended_is_urgent(client, workspace):
    set_subscription(workspace, status=SubStatus.EXPIRED)

    body = get_alerts(client)

    assert only(body, "plan_ended")["level"] == "urgent"
    assert body["alerts"][0]["kind"] == "plan_ended"


def test_autopay_failed_while_the_charge_is_retried(client, workspace):
    deadline = now() + timedelta(days=2)
    set_subscription(workspace, status=SubStatus.PENDING, payment_grace_ends_at=deadline)

    alert = only(get_alerts(client), "autopay_failed")
    assert alert["level"] == "attention"

    set_subscription(workspace, status=SubStatus.ACTIVE, payment_grace_ends_at=None)
    assert kinds(get_alerts(client)) == []


def test_trial_ending_soon(client, workspace):
    set_subscription(workspace, status=SubStatus.TRIALING, trial_ends_at=now() + timedelta(days=2))
    assert only(get_alerts(client), "trial_ending")["level"] == "attention"

    set_subscription(workspace, trial_ends_at=now() + timedelta(days=10))
    assert kinds(get_alerts(client)) == []


def test_plan_ending_soon_only_when_it_does_not_renew_by_itself(client, workspace):
    ends = now() + timedelta(days=2)
    set_subscription(workspace, status=SubStatus.ACTIVE, current_period_end=ends, prepaid=False)
    assert kinds(get_alerts(client)) == []  # auto-pay renews it

    set_subscription(workspace, prepaid=True)
    assert "plan_ending" in kinds(get_alerts(client))

    set_subscription(workspace, prepaid=False, cancel_at_period_end=True)
    assert "plan_ending" in kinds(get_alerts(client))


def test_billing_alerts_reach_every_member_with_who_can_act(auth_client, workspace, phone):
    set_subscription(workspace, status=SubStatus.CANCELLED)

    alert = only(get_alerts(auth_client(Role.VIEWER)), "plan_ended")

    # Only the owner may change the plan (BillingViewSet.write_role); admins are told to ask.
    assert alert["action_role"] == "owner"


@pytest.mark.parametrize(
    ("fields", "kind"),
    [
        (
            {"status": SubStatus.PENDING, "payment_grace_ends_at": timedelta(days=2)},
            "autopay_failed",
        ),
        ({"status": SubStatus.TRIALING, "trial_ends_at": timedelta(days=2)}, "trial_ending"),
        (
            {"status": SubStatus.ACTIVE, "current_period_end": timedelta(days=2), "prepaid": True},
            "plan_ending",
        ),
    ],
)
def test_billing_actions_belong_to_the_owner(client, workspace, fields, kind):
    set_subscription(
        workspace,
        **{
            name: now() + value if isinstance(value, timedelta) else value
            for name, value in fields.items()
        },
    )

    assert only(get_alerts(client), kind)["action_role"] == "owner"


# --- Store ---------------------------------------------------------------------------------------


def test_store_payment_keys_rejected(client, workspace):
    PaymentAccount.objects.create(workspace=workspace, status=PaymentAccount.Status.INVALID)

    alert = only(get_alerts(client), "store_payment_invalid")
    assert alert["area"] == "store"
    assert alert["code"] == "razorpay"

    PaymentAccount.objects.filter(workspace=workspace).update(status=PaymentAccount.Status.VERIFIED)
    assert kinds(get_alerts(client)) == []


def test_catalog_connection_broken(client, phone):
    catalog = MetaCatalogFactory(
        waba=phone.waba, status=MetaCatalog.Status.PERMISSIONS_MISSING, catalog_name="Sweets"
    )

    alert = only(get_alerts(client), "catalog_problem")
    assert alert["area"] == "catalog"
    assert alert["code"] == "permissions_missing"
    assert alert["subject"] == {"type": "catalog", "id": str(catalog.pk), "name": "Sweets"}

    MetaCatalog.objects.filter(pk=catalog.pk).update(status=MetaCatalog.Status.CONNECTED)
    assert kinds(get_alerts(client)) == []


def test_store_alerts_need_the_commerce_feature(client, workspace, phone, monkeypatch):
    PaymentAccount.objects.create(workspace=workspace, status=PaymentAccount.Status.INVALID)
    MetaCatalogFactory(waba=phone.waba, status=MetaCatalog.Status.ERROR)
    real = entitlements.has_feature
    monkeypatch.setattr(
        entitlements,
        "has_feature",
        lambda ws, feature: False if feature == entitlements.COMMERCE else real(ws, feature),
    )

    assert kinds(get_alerts(client)) == []


# --- Account -------------------------------------------------------------------------------------


def test_unconfirmed_email_is_the_members_own(client, auth_client, user, workspace):
    get_user_model().objects.filter(pk=user.pk).update(email_verified_at=None)

    alert = only(get_alerts(client), "email_not_verified")
    assert alert["level"] == "attention"
    assert alert["setup"] is True
    assert alert["area"] == "account"
    assert "email_not_verified" not in kinds(get_alerts(auth_client(Role.ADMIN)))

    get_user_model().objects.filter(pk=user.pk).update(email_verified_at=now())
    assert kinds(get_alerts(client)) == []


# --- Isolation -----------------------------------------------------------------------------------


def test_tenant_isolation(client, workspace, other_workspace):
    theirs = PhoneNumberFactory(waba__workspace=other_workspace)
    paused = MessageTemplateFactory(waba=theirs.waba, status=TStatus.PAUSED)
    CampaignFactory(phone_number=theirs, template=paused, status=Campaign.Status.SCHEDULED)
    MessageTemplateFactory(waba=theirs.waba, status=TStatus.REJECTED)
    PaymentAccount.objects.create(workspace=other_workspace, status=PaymentAccount.Status.INVALID)
    MetaCatalogFactory(waba=theirs.waba, status=MetaCatalog.Status.ERROR)
    set_subscription(other_workspace, status=SubStatus.EXPIRED)

    assert get_alerts(client)["alerts"] == []
    assert not AlertSeen.objects.exists()
