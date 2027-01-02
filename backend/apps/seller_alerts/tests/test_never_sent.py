"""An order alert whose request never left UpChatz (``NeverSentError``) is retried, and fails
with ``not_sent_connection`` once the retries run out. Seller alerts keep retrying Meta's code 1
on purpose (a missed order alert is worse than a duplicate)."""

import pytest

from apps.seller_alerts import services, tasks
from apps.seller_alerts.models import AlertMessage
from apps.whatsapp.client.errors import NeverSentError, TransientError, error_from_response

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
