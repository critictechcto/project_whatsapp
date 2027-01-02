"""A campaign message Meta gave no clear answer for: the recipient is failed and "Not confirmed"
(never delivered, never resent by itself); one that never left UpChatz is retried and sent."""

import pytest

from apps.campaigns import services
from apps.campaigns.models import CampaignRecipient
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message
from apps.whatsapp.client.errors import NeverSentError, error_from_response

from .conftest import BASE

pytestmark = pytest.mark.django_db


def run(message):
    return dispatch_message.apply(args=[str(message.pk)], throw=False).get()


def test_no_clear_answer_fails_the_recipient_as_not_confirmed(
    queued, fake_graph, commit, auth_client
):
    campaign, [recipient] = queued(1)
    fake_graph.fail("send_message", error_from_response(504, None))

    with commit():
        assert run(recipient.message) == Message.Status.FAILED
        assert run(recipient.message) is None  # redelivered: not sent again

    assert len(fake_graph.calls_to("send_message")) == 1
    recipient.refresh_from_db()
    campaign.refresh_from_db()
    assert (recipient.status, recipient.error_code) == ("failed", "network_unknown")
    assert campaign.stats["failed"] == 1
    assert campaign.stats["delivered"] == 0 and campaign.stats["sent"] == 0

    client = auth_client()
    reasons = client.get(f"{BASE}/{campaign.pk}/failure-reasons/").json()
    assert reasons == {
        "total_failed": 1,
        "total_unconfirmed": 1,
        "reasons": [{"error_code": "network_unknown", "count": 1}],
    }
    rows = client.get(f"{BASE}/{campaign.pk}/recipients/?error_code=network_unknown").json()
    assert [row["id"] for row in rows["results"]] == [str(recipient.pk)]


def test_code_1_fails_the_recipient_as_not_confirmed(queued, fake_graph, commit):
    campaign, [recipient] = queued(1)
    error = error_from_response(500, {"error": {"message": "Possible server error", "code": 1}})
    fake_graph.fail("send_message", error)

    with commit():
        run(recipient.message)

    recipient.refresh_from_db()
    assert (recipient.status, recipient.error_code) == ("failed", "meta_unconfirmed")
    assert services.failure_reasons(campaign)["total_unconfirmed"] == 1
    assert len(fake_graph.calls_to("send_message")) == 1


def test_never_sent_is_retried_and_the_recipient_sent(queued, fake_graph, commit):
    campaign, [recipient] = queued(1)
    fake_graph.fail("send_message", NeverSentError("Connection refused"))

    with commit():
        run(recipient.message)

    recipient.refresh_from_db()
    assert (recipient.status, recipient.error_code) == (CampaignRecipient.Status.SENT, "")
    assert len(fake_graph.sent_messages) == 1
    assert services.failure_reasons(campaign)["total_failed"] == 0
