"""A campaign message waiting after Meta's 130429: how the recipient, the progress counts and
the failure reasons show it, and pause, cancel and opt-out during the wait."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.campaigns import receivers, services
from apps.campaigns.factories import CampaignFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.contacts.models import Contact
from apps.inbox import sending
from apps.inbox.models import Message, SendWait
from apps.inbox.tasks import dispatch_message, dispatch_waiting
from apps.whatsapp.client.errors import RateLimitedError

from .conftest import BASE

pytestmark = pytest.mark.django_db


def speed_limit():
    return RateLimitedError("(#130429) Rate limit hit", http_status=400, code=130429)


def run(message):
    return dispatch_message.apply(args=[str(message.pk)], throw=False).get()


def make_due(message) -> None:
    SendWait.objects.filter(message=message).update(
        next_attempt_at=timezone.now() - timedelta(seconds=30)
    )


@pytest.fixture
def waiting(queued, fake_graph, commit):
    """``waiting()`` -> (running campaign, recipient, message) after one 130429."""

    def make():
        campaign, recipients = queued(1)
        recipient = recipients[0]
        fake_graph.fail("send_message", speed_limit())
        with commit():
            assert run(recipient.message) == Message.Status.QUEUED
        recipient.refresh_from_db()
        campaign.refresh_from_db()
        return campaign, recipient, recipient.message

    return make


def test_a_waiting_recipient_is_queued_with_130429_not_failed(waiting, auth_client):
    campaign, recipient, _ = waiting()

    assert (recipient.status, recipient.error_code) == ("queued", "130429")
    assert campaign.status == Campaign.Status.RUNNING
    assert campaign.stats["queued"] == 1
    assert campaign.stats["failed"] == 0 and campaign.stats["sent"] == 0
    assert services.complete_if_done(campaign.pk) is False  # still running
    assert services.failure_reasons(campaign) == {"total_failed": 0, "reasons": []}

    client = auth_client()
    body = client.get(f"{BASE}/{campaign.pk}/recipients/?status=queued&error_code=130429").json()
    assert [row["id"] for row in body["results"]] == [str(recipient.pk)]
    failed = client.get(f"{BASE}/{campaign.pk}/recipients/?status=failed").json()
    assert failed["results"] == []
    reasons = client.get(f"{BASE}/{campaign.pk}/failure-reasons/").json()
    assert reasons == {"total_failed": 0, "reasons": []}


def test_once_sent_the_recipient_is_sent_and_the_code_cleared(waiting, fake_graph, commit):
    campaign, recipient, message = waiting()
    make_due(message)

    with commit():
        assert run(message) == Message.Status.SENT

    recipient.refresh_from_db()
    campaign.refresh_from_db()
    assert (recipient.status, recipient.error_code) == ("sent", "")
    assert campaign.status == Campaign.Status.COMPLETED
    assert campaign.stats["sent"] == 1 and campaign.stats["queued"] == 0
    assert len(fake_graph.calls_to("send_message")) == 2


def test_failing_after_the_limit_counts_as_a_130429_failure(waiting, commit):
    campaign, recipient, message = waiting()
    SendWait.objects.filter(message=message).update(
        next_attempt_at=timezone.now() - timedelta(hours=2),
        deadline=timezone.now() - timedelta(hours=1),
    )

    with commit():
        assert run(message) == Message.Status.FAILED

    recipient.refresh_from_db()
    assert (recipient.status, recipient.error_code) == ("failed", "130429")
    assert services.failure_reasons(campaign)["reasons"] == [{"error_code": "130429", "count": 1}]


def test_pause_during_the_wait_holds_until_resumed(waiting, fake_graph, commit):
    campaign, recipient, message = waiting()
    services.pause(campaign)
    make_due(message)

    with commit():
        assert run(message) == Message.Status.QUEUED  # held, not sent

    assert len(fake_graph.calls_to("send_message")) == 1
    message.refresh_from_db()
    assert message.status == Message.Status.QUEUED
    wait = SendWait.objects.get(message=message)
    assert wait.next_attempt_at > timezone.now() + timedelta(seconds=50)

    services.resume(campaign)
    make_due(message)
    with commit():
        assert dispatch_waiting() == 1

    recipient.refresh_from_db()
    assert recipient.status == CampaignRecipient.Status.SENT
    assert len(fake_graph.calls_to("send_message")) == 2


def test_cancel_during_the_wait_skips_the_recipient(waiting, fake_graph, commit):
    campaign, recipient, message = waiting()
    services.cancel(campaign)
    make_due(message)

    with commit():
        assert run(message) == Message.Status.FAILED

    assert len(fake_graph.calls_to("send_message")) == 1
    message.refresh_from_db()
    assert message.error_code == "campaign_cancelled"
    recipient.refresh_from_db()
    campaign.refresh_from_db()
    assert recipient.status == CampaignRecipient.Status.SKIPPED
    assert recipient.skip_reason == CampaignRecipient.SkipReason.CANCELLED
    assert campaign.stats["queued"] == 0 and campaign.stats["failed"] == 0
    assert not SendWait.objects.exists()


def test_opt_out_during_the_wait_skips_the_recipient(waiting, fake_graph, commit):
    _, recipient, message = waiting()
    Contact.objects.filter(pk=recipient.contact_id).update(
        marketing_opt_in_status=Contact.OptInStatus.OPTED_OUT, opted_out_at=timezone.now()
    )
    make_due(message)

    with commit():
        assert run(message) == Message.Status.FAILED

    assert len(fake_graph.calls_to("send_message")) == 1
    recipient.refresh_from_db()
    assert recipient.status == CampaignRecipient.Status.SKIPPED
    assert recipient.skip_reason == CampaignRecipient.SkipReason.OPTED_OUT


def test_the_retry_check_reads_only_the_messages_own_workspace(waiting):
    _, _, message = waiting()
    elsewhere = CampaignFactory(status=Campaign.Status.PAUSED)
    assert elsewhere.workspace_id != message.workspace_id
    message.source_ref = str(elsewhere.pk)

    receivers.check_waiting_message(message)  # another workspace's campaign: no hold

    message.source_ref = "not-a-campaign-id"
    receivers.check_waiting_message(message)


def test_the_retry_check_holds_and_stops(waiting):
    campaign, _, message = waiting()

    Campaign.objects.filter(pk=campaign.pk).update(status=Campaign.Status.PAUSED)
    with pytest.raises(sending.RetryHeld):
        receivers.check_waiting_message(message)

    Campaign.objects.filter(pk=campaign.pk).update(status=Campaign.Status.CANCELLED)
    with pytest.raises(receivers.CampaignCancelled):
        receivers.check_waiting_message(message)

    Campaign.objects.filter(pk=campaign.pk).update(status=Campaign.Status.RUNNING)
    receivers.check_waiting_message(message)
