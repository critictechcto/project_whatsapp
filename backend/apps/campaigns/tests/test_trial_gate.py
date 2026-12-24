"""Campaigns while the subscription is ``awaiting_payment``: launching is refused (the plan's
features are off) and a running campaign pauses instead of failing every recipient."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import entitlements
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.campaigns import services, tasks
from apps.campaigns.factories import CampaignFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message

from .conftest import BASE, tag_audience

pytestmark = pytest.mark.django_db

AWAITING_PAYMENT = "awaiting_payment"


def set_status(workspace, status: str) -> None:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status=status)
    entitlements.clear_cache(workspace)


def recipient_statuses(campaign) -> list[str]:
    return list(
        CampaignRecipient.objects.filter(campaign=campaign)
        .order_by("created_at", "pk")
        .values_list("status", flat=True)
    )


def test_launch_is_refused_with_the_409_envelope(
    auth_client, workspace, number, template, tag, make_contact, fake_graph
):
    make_contact()
    campaign = CampaignFactory(phone_number=number, template=template, audience=tag_audience(tag))
    set_status(workspace, AWAITING_PAYMENT)

    response = auth_client().post(
        f"{BASE}/{campaign.pk}/launch/", {"consent_attested": True}, format="json"
    )

    assert response.status_code == 409, response.content
    assert response.json()["error"]["code"] == "feature_not_available"
    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.DRAFT
    assert not Message.objects.exists()
    assert fake_graph.calls_to("send_message") == []


def test_a_running_campaign_pauses_without_failing_recipients(
    launched, workspace, commit, fake_graph
):
    campaign, _ = launched(2)
    set_status(workspace, AWAITING_PAYMENT)

    with commit():
        assert tasks.send_batch.apply(args=[str(campaign.pk)]).get() == 0

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.PAUSED
    assert campaign.last_error == "Start your trial to send messages. Sending was paused."
    assert recipient_statuses(campaign) == ["pending", "pending"]
    assert not Message.objects.exists()
    assert fake_graph.calls_to("send_message") == []


def test_a_due_scheduled_campaign_pauses(launched, workspace, commit, fake_graph):
    campaign, _ = launched(1, scheduled_at=timezone.now() + timedelta(hours=1))
    set_status(workspace, AWAITING_PAYMENT)
    Campaign.objects.filter(pk=campaign.pk).update(
        scheduled_at=timezone.now() - timedelta(minutes=1)
    )

    with commit():
        assert tasks.start_due.apply().get() == 0

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.PAUSED
    assert campaign.last_error == services.CAMPAIGNS_START_BLOCKED
    assert fake_graph.calls_to("send_message") == []


def test_messages_queued_before_the_gate_fail_at_dispatch(queued, workspace, commit, fake_graph):
    _, recipients = queued(1)
    set_status(workspace, AWAITING_PAYMENT)

    with commit():
        dispatch_message.apply(args=[str(recipients[0].message_id)], throw=False)

    message = Message.objects.get(pk=recipients[0].message_id)
    assert (message.status, message.error_code) == ("failed", "trial_required")
    assert fake_graph.calls_to("send_message") == []


# --- Access ended (docs/contracts/billing-paid-trial.md, "When access ends") --------------------


@pytest.mark.parametrize("status", ["halted", "cancelled", "expired"])
def test_a_running_campaign_pauses_once_access_ended(
    launched, workspace, commit, fake_graph, status
):
    campaign, _ = launched(2)
    set_status(workspace, status)

    with commit():
        assert tasks.send_batch.apply(args=[str(campaign.pk)]).get() == 0

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.PAUSED
    assert campaign.last_error == services.PLAN_ENDED_PAUSED
    assert recipient_statuses(campaign) == ["pending", "pending"]
    assert not Message.objects.exists()
    assert fake_graph.calls_to("send_message") == []


def test_a_due_scheduled_campaign_pauses_with_the_plan_ended_reason(
    launched, workspace, commit, fake_graph
):
    campaign, _ = launched(1, scheduled_at=timezone.now() + timedelta(hours=1))
    set_status(workspace, "expired")
    Campaign.objects.filter(pk=campaign.pk).update(
        scheduled_at=timezone.now() - timedelta(minutes=1)
    )

    with commit():
        assert tasks.start_due.apply().get() == 0

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.PAUSED
    assert campaign.last_error == services.PLAN_ENDED_PAUSED
    assert fake_graph.calls_to("send_message") == []


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ("expired", services.PLAN_ENDED_PAUSED),
        ("awaiting_payment", services.TRIAL_REQUIRED_PAUSED),
    ],
)
def test_a_message_stopped_at_dispatch_pauses_the_campaign_at_once(
    queued, workspace, commit, fake_graph, status, reason
):
    campaign, recipients = queued(2)
    set_status(workspace, status)

    with commit():
        dispatch_message.apply(args=[str(recipients[0].message_id)], throw=False)

    campaign.refresh_from_db()
    assert (campaign.status, campaign.last_error) == (Campaign.Status.PAUSED, reason)
    recipients[0].refresh_from_db()
    assert recipients[0].error_code == ("plan_ended" if status == "expired" else "trial_required")
    assert fake_graph.calls_to("send_message") == []


def test_messages_queued_before_the_end_fail_with_plan_ended(queued, workspace, commit, fake_graph):
    _, recipients = queued(1)
    set_status(workspace, "halted")

    with commit():
        dispatch_message.apply(args=[str(recipients[0].message_id)], throw=False)

    message = Message.objects.get(pk=recipients[0].message_id)
    assert (message.status, message.error_code, message.error_message) == (
        "failed",
        "plan_ended",
        "Not sent: your plan had ended",
    )
    assert fake_graph.calls_to("send_message") == []
