"""An order alert whose request never left UpChatz (``NeverSentError``) is retried, and fails
with ``not_sent_connection`` once the retries run out; one with no clear answer from Meta is
failed with ``network_unknown`` at once and never resent. Seller alerts keep retrying Meta's code
1 on purpose (a missed order alert is worse than a duplicate)."""

from datetime import timedelta

import httpx
import pytest
from django.utils import timezone

from apps.seller_alerts import services, tasks
from apps.seller_alerts.exceptions import VerificationRecentlySent
from apps.seller_alerts.factories import AlertRecipientFactory
from apps.seller_alerts.models import AlertMessage, AlertRecipient
from apps.whatsapp.client import override_client
from apps.whatsapp.client.errors import (
    NetworkError,
    NeverSentError,
    TransientError,
    UnknownOutcomeError,
    error_from_response,
)
from apps.whatsapp.client.graph import HttpGraphClient
from common.exceptions import UpstreamUnavailable

pytestmark = pytest.mark.django_db

ARGS = ("new_order", "confirmed", "system")


def send(recipient, order, **options):
    return tasks.send_alert.apply(
        args=[str(recipient.pk), str(order.pk), *ARGS], throw=False, **options
    )


def test_never_sent_is_retried_and_the_alert_goes_out_once(recipient, order, fake_graph):
    fake_graph.fail("send_message", NeverSentError("Connection refused"))

    send(recipient, order)

    assert len(fake_graph.calls_to("send_message")) == 2
    assert len(fake_graph.sent_messages) == 1
    message = AlertMessage.objects.get()
    assert (message.status, message.error_code) == (AlertMessage.Status.SENT, "")


def test_never_sent_on_the_last_try_fails_with_not_sent_connection(recipient, order, fake_graph):
    fake_graph.fail("send_message", NeverSentError("Connection refused"))

    send(recipient, order, retries=tasks.MAX_SEND_RETRIES)

    message = AlertMessage.objects.get()
    assert message.status == AlertMessage.Status.FAILED
    assert message.error_code == services.NOT_SENT_CONNECTION == "not_sent_connection"
    assert len(fake_graph.calls_to("send_message")) == 1


def test_a_redelivered_alert_task_after_sending_sends_nothing(recipient, order, fake_graph):
    fake_graph.fail("send_message", NeverSentError("Connection refused"))
    send(recipient, order)

    assert send(recipient, order).get() == "duplicate"

    assert len(fake_graph.sent_messages) == 1


def test_code_1_is_still_retried_for_seller_alerts(recipient, order, fake_graph):
    error = error_from_response(500, {"error": {"message": "Possible server error", "code": 1}})
    assert isinstance(error, TransientError)
    fake_graph.fail("send_message", error)

    send(recipient, order)

    assert len(fake_graph.calls_to("send_message")) == 2
    assert AlertMessage.objects.get().status == AlertMessage.Status.SENT


def test_never_sent_helper():
    assert services.never_sent(NeverSentError("DNS lookup failed"))
    assert not services.never_sent(TransientError("Try later", code=131000))


# --- No clear answer: failed once, never resent --------------------------------------------------


UNKNOWN_OUTCOMES = [
    pytest.param(UnknownOutcomeError("no message id", http_status=200), id="2xx-without-id"),
    pytest.param(error_from_response(502, None), id="5xx-without-code"),
    pytest.param(NetworkError("Read timed out"), id="read-timeout"),
]


@pytest.mark.parametrize("error", UNKNOWN_OUTCOMES)
def test_an_alert_with_no_clear_answer_is_sent_once_and_failed(recipient, order, fake_graph, error):
    fake_graph.fail("send_message", error, times=3)

    send(recipient, order)  # a retry the task queues finds the alert finished

    assert len(fake_graph.calls_to("send_message")) == 1
    message = AlertMessage.objects.get()
    assert (message.status, message.error_code) == (AlertMessage.Status.FAILED, "network_unknown")
    assert message.error_message.startswith("No clear answer from Meta")


@pytest.mark.parametrize("error", UNKNOWN_OUTCOMES)
def test_no_queued_alert_ever_holds_an_exception_name(recipient, order, fake_graph, error):
    fake_graph.fail("send_message", error)
    outbound = services.build_alert(order, services.NEW_ORDER)

    delivery = services.deliver(recipient, outbound, order=order, final=False)

    message = delivery.message
    message.refresh_from_db()
    assert message.status == AlertMessage.Status.FAILED
    assert message.error_code == "network_unknown"
    assert not AlertMessage.objects.filter(
        status=AlertMessage.Status.QUEUED, error_code__in=["UnknownOutcomeError", "NetworkError"]
    ).exists()


def test_a_2xx_without_an_id_from_the_real_client_is_sent_once(recipient, order):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"success": True})

    client = HttpGraphClient(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    with override_client(client):
        send(recipient, order)

    assert len(requests) == 1
    message = AlertMessage.objects.get()
    assert (message.status, message.error_code) == (AlertMessage.Status.FAILED, "network_unknown")


def test_helpers():
    assert services.outcome_unknown(UnknownOutcomeError("x", http_status=502))
    assert services.outcome_unknown(NetworkError("Read timed out"))
    assert not services.outcome_unknown(NeverSentError("Connection refused"))
    assert not services.outcome_unknown(TransientError("Possible server error", code=1))


# --- Verification: an unclear send keeps the cooldown --------------------------------------------


def test_a_verification_with_no_clear_answer_keeps_the_cooldown(workspace, store, fake_graph):
    pending = AlertRecipientFactory(
        workspace=workspace,
        status=AlertRecipient.Status.PENDING,
        verified_at=None,
        verification_sent_at=timezone.now() - timedelta(minutes=6),
    )
    fake_graph.fail("send_message", error_from_response(504, None))

    with pytest.raises(UpstreamUnavailable) as caught:
        services.resend_verification(pending)

    assert "may have arrived" in str(caught.value.detail)
    pending.refresh_from_db()
    assert pending.verification_sent_at is not None
    assert timezone.now() - pending.verification_sent_at < timedelta(minutes=1)
    with pytest.raises(VerificationRecentlySent):
        services.resend_verification(pending)
    assert len(fake_graph.calls_to("send_message")) == 1


def test_a_verification_refused_by_meta_still_allows_a_resend(workspace, store, fake_graph):
    pending = AlertRecipientFactory(
        workspace=workspace,
        status=AlertRecipient.Status.PENDING,
        verified_at=None,
        verification_sent_at=timezone.now() - timedelta(minutes=6),
    )
    fake_graph.fail("send_message", TransientError("Try later", code=131000))

    with pytest.raises(UpstreamUnavailable):
        services.resend_verification(pending)

    pending.refresh_from_db()
    assert pending.verification_sent_at is None


def test_creating_a_recipient_with_no_clear_answer_keeps_it_and_the_cooldown(
    workspace, store, fake_graph
):
    fake_graph.fail("send_message", UnknownOutcomeError("no message id", http_status=200))

    created = services.create_recipient(workspace, name="Ravi", phone_e164="+919876543210")

    created.refresh_from_db()
    assert created.status == AlertRecipient.Status.PENDING
    assert created.verification_sent_at is not None
    with pytest.raises(VerificationRecentlySent):
        services.resend_verification(created)
