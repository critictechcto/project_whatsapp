"""An order alert goes out at most once: the row is committed, then claimed before Meta is
called, and a send whose outcome is unknown is never repeated (tasks.py docstring)."""

import threading
from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from apps.orders.models import Order
from apps.seller_alerts import services, tasks
from apps.seller_alerts.models import AlertMessage, AlertRecipient
from apps.whatsapp.client import override_client
from apps.whatsapp.client.errors import (
    GraphAPIError,
    NetworkError,
    RateLimitedError,
    error_from_response,
)
from apps.whatsapp.client.fake import FakeGraphClient

Status = AlertMessage.Status


@pytest.fixture
def confirmed(order):
    order.status = Order.Status.CONFIRMED
    order.save()
    return order


def args_for(recipient, order, event="new_order", new_status="confirmed", actor="system"):
    return [str(recipient.pk), str(order.pk), event, new_status, actor]


def run(recipient, order, **kwargs):
    return tasks.send_alert.apply(args=args_for(recipient, order, **kwargs), throw=False)


def age(message, *, minutes: float) -> None:
    """Make ``message`` look ``minutes`` old (created and last updated then)."""
    then = timezone.now() - timedelta(minutes=minutes)
    AlertMessage.objects.filter(pk=message.pk).update(created_at=then, updated_at=then)


def crash_before_claim(key):
    raise RuntimeError("worker killed before the claim")


def queue_without_claim(recipient, order, monkeypatch, **kwargs) -> AlertMessage:
    """A committed ``queued`` alert whose worker died before its claim."""
    with monkeypatch.context() as patch:
        patch.setattr(tasks, "_claim", crash_before_claim)
        assert run(recipient, order, **kwargs).failed()
    return AlertMessage.objects.get()


class AcceptedThenCrash(FakeGraphClient):
    """Meta accepts the message, then the worker dies before the result is saved."""

    def send_message(self, phone_number_id, message):
        super().send_message(phone_number_id, message)
        raise RuntimeError("worker killed after Meta accepted")


@pytest.mark.django_db
class TestSendOnce:
    def test_a_redelivery_after_success_sends_nothing(self, recipient, confirmed, fake_graph):
        assert run(recipient, confirmed).result == Status.SENT
        assert run(recipient, confirmed).result == "duplicate"

        assert len(fake_graph.sent_messages) == 1
        message = AlertMessage.objects.get()
        assert message.status == Status.SENT
        assert message.payload["mode"] == "template"

    def test_a_worker_arriving_during_the_send_skips_it(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        """The claim race, in one connection: a second worker runs while the first is at
        Meta, finds the row ``sending`` and skips it."""
        real_send = fake_graph.send_message
        seen: dict[str, object] = {}

        def send_message(phone_number_id, message):
            if "second" not in seen:
                seen["status"] = AlertMessage.objects.get().status
                seen["second"] = run(recipient, confirmed).result
            return real_send(phone_number_id, message)

        monkeypatch.setattr(fake_graph, "send_message", send_message)

        assert run(recipient, confirmed).result == Status.SENT
        assert seen == {"status": Status.SENDING, "second": "duplicate"}
        assert len(fake_graph.sent_messages) == 1

    def test_a_crash_before_the_claim_is_sent_once_by_the_redelivery(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        assert message.status == Status.QUEUED
        assert fake_graph.sent_messages == []

        # The redelivery continues the committed row rather than treating it as handled.
        assert run(recipient, confirmed).result == Status.SENT
        assert run(recipient, confirmed).result == "duplicate"

        assert len(fake_graph.sent_messages) == 1
        assert AlertMessage.objects.get().status == Status.SENT

    def test_a_crash_after_meta_accepted_is_not_sent_again(self, recipient, confirmed):
        meta = AcceptedThenCrash()
        with override_client(meta):
            assert run(recipient, confirmed).failed()
            message = AlertMessage.objects.get()
            assert message.status == Status.SENDING

            assert run(recipient, confirmed).result == "duplicate"
        assert len(meta.sent_messages) == 1

        # Recorded by the sweep once the send is clearly over.
        age(message, minutes=16)
        assert tasks.sweep_alerts()["unknown"] == 1
        message.refresh_from_db()
        assert (message.status, message.error_code) == (Status.FAILED, services.NETWORK_UNKNOWN)
        assert len(meta.sent_messages) == 1

    def test_a_network_error_is_unknown_and_not_retried(self, recipient, confirmed, fake_graph):
        fake_graph.fail("send_message", NetworkError("Could not reach the Graph API"))

        assert run(recipient, confirmed).result == Status.FAILED

        assert len(fake_graph.calls_to("send_message")) == 1
        message = AlertMessage.objects.get()
        assert (message.status, message.error_code) == (Status.FAILED, services.NETWORK_UNKNOWN)
        assert "delivery is unknown" in message.error_message
        assert run(recipient, confirmed).result == "duplicate"
        assert len(fake_graph.calls_to("send_message")) == 1

    def test_a_retryable_refusal_is_released_and_sent_once(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        """Meta refused (nothing sent): the row goes back to the queue with the error, and the
        retry claims it again and sends once."""
        real_send = fake_graph.send_message
        seen = []

        def send_message(phone_number_id, body):
            message = AlertMessage.objects.get()
            seen.append((message.status, message.error_code))
            return real_send(phone_number_id, body)

        monkeypatch.setattr(fake_graph, "send_message", send_message)
        fake_graph.fail("send_message", RateLimitedError("Slow down", code=130429))

        assert run(recipient, confirmed).result == Status.SENT

        assert seen == [(Status.SENDING, ""), (Status.SENDING, "130429")]
        assert len(fake_graph.sent_messages) == 1
        message = AlertMessage.objects.get()
        assert (message.status, message.error_code) == (Status.SENT, "")

    def test_a_retryable_refusal_on_the_last_try_fails(self, recipient, confirmed, fake_graph):
        # Run the last try directly: Celery's eager mode doesn't unwind several nested retries.
        fake_graph.fail("send_message", RateLimitedError("Slow down", code=130429))

        tasks.send_alert.apply(
            args=args_for(recipient, confirmed), retries=tasks.MAX_SEND_RETRIES, throw=False
        )

        assert len(fake_graph.calls_to("send_message")) == 1
        assert fake_graph.sent_messages == []
        message = AlertMessage.objects.get()
        assert (message.status, message.error_code) == (Status.FAILED, "130429")

    def test_a_queued_row_is_closed_when_the_recipient_stopped(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        queue_without_claim(recipient, confirmed, monkeypatch)
        recipient.status = AlertRecipient.Status.OPTED_OUT
        recipient.save()

        assert run(recipient, confirmed).result == "skipped"

        message = AlertMessage.objects.get()
        assert (message.status, message.error_code) == (Status.FAILED, tasks.NOT_SENT)
        assert fake_graph.sent_messages == []


@pytest.mark.django_db
class TestSweep:
    def test_a_queued_alert_no_task_came_back_for_is_sent_once(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch, actor="buyer")
        assert message.payload == {"actor": "buyer"}

        age(message, minutes=11)
        assert tasks.sweep_alerts() == {"unknown": 0, "expired": 0, "resent": 1}
        assert tasks.sweep_alerts() == {"unknown": 0, "expired": 0, "resent": 0}

        assert len(fake_graph.sent_messages) == 1
        message.refresh_from_db()
        assert message.status == Status.SENT

    def test_a_queued_alert_at_9_minutes_is_left_to_its_task(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        age(message, minutes=9)

        assert tasks.sweep_alerts() == {"unknown": 0, "expired": 0, "resent": 0}
        message.refresh_from_db()
        assert message.status == Status.QUEUED
        assert fake_graph.sent_messages == []

    def test_a_stale_queued_alert_expires(self, recipient, confirmed, fake_graph, monkeypatch):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        age(message, minutes=7 * 60)

        assert tasks.sweep_alerts() == {"unknown": 0, "expired": 1, "resent": 0}
        message.refresh_from_db()
        assert (message.status, message.error_code) == (Status.FAILED, tasks.EXPIRED)
        assert fake_graph.sent_messages == []

    def test_an_alert_for_an_order_that_moved_on_expires(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        Order.objects.filter(pk=confirmed.pk).update(status=Order.Status.PACKED)
        age(message, minutes=30)

        assert tasks.sweep_alerts() == {"unknown": 0, "expired": 1, "resent": 0}
        message.refresh_from_db()
        assert (message.status, message.error_code) == (Status.FAILED, tasks.EXPIRED)
        assert fake_graph.sent_messages == []

    def test_a_redelivery_that_claims_first_wins_over_the_sweep(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        """The sweep picked the row, then a redelivered task claimed and sent it before the
        sweep's task ran: the sweep's task finds it sent."""
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        age(message, minutes=11)
        real_task = tasks.send_alert
        results = []

        class RacedTask:
            @staticmethod
            def delay(*args):
                results.append(real_task.apply(args=args_for(recipient, confirmed)).result)
                results.append(real_task.apply(args=list(args)).result)

        monkeypatch.setattr(tasks, "send_alert", RacedTask)

        assert tasks.sweep_alerts()["resent"] == 1

        assert results == [Status.SENT, "duplicate"]
        assert len(fake_graph.sent_messages) == 1

    def test_a_redelivery_during_the_sweeps_send_skips_it(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        age(message, minutes=11)
        real_send = fake_graph.send_message
        seen = []

        def send_message(phone_number_id, body):
            if not seen:
                seen.append(run(recipient, confirmed).result)
            return real_send(phone_number_id, body)

        monkeypatch.setattr(fake_graph, "send_message", send_message)

        assert tasks.sweep_alerts()["resent"] == 1
        assert seen == ["duplicate"]
        assert len(fake_graph.sent_messages) == 1

    def test_an_interrupted_reply_is_unknown(self, recipient, fake_graph):
        reply = AlertMessage.objects.create(
            recipient=recipient,
            workspace_id=recipient.workspace_id,
            kind=AlertMessage.Kind.REPLY,
            to_wa_id=recipient.wa_id,
        )
        age(reply, minutes=16)

        assert tasks.sweep_alerts()["unknown"] == 1
        reply.refresh_from_db()
        assert (reply.status, reply.error_code) == (Status.FAILED, services.NETWORK_UNKNOWN)
        assert fake_graph.sent_messages == []

    def test_beat_schedule(self):
        from apps.seller_alerts.schedules import BEAT_SCHEDULE

        assert BEAT_SCHEDULE["seller_alerts.sweep_alerts"]["task"] == tasks.sweep_alerts.name
        assert BEAT_SCHEDULE["seller_alerts.sweep_alerts"]["options"] == {"expire_seconds": 240}


class SlowMeta(FakeGraphClient):
    """Holds each ``send_message`` until the test releases it."""

    def __init__(self) -> None:
        super().__init__()
        self.at_meta = threading.Event()
        self.release = threading.Event()

    def send_message(self, phone_number_id, message):
        self.at_meta.set()
        assert self.release.wait(timeout=10)
        return super().send_message(phone_number_id, message)


def in_thread(target) -> threading.Thread:
    def body():
        try:
            target()
        finally:
            connection.close()

    thread = threading.Thread(target=body)
    thread.start()
    return thread


@pytest.mark.django_db(transaction=True)
class TestSeparateConnections:
    """Against PostgreSQL with separate connections, as two workers would run."""

    def test_two_workers_at_once_send_one_alert(self, recipient, confirmed):
        meta = SlowMeta()
        results: dict[str, object] = {}
        with override_client(meta):
            first = in_thread(lambda: results.update(first=run(recipient, confirmed).result))
            assert meta.at_meta.wait(timeout=10)
            second = in_thread(lambda: results.update(second=run(recipient, confirmed).result))
            second.join(timeout=15)
            meta.release.set()
            first.join(timeout=15)
        assert not first.is_alive() and not second.is_alive()

        assert results == {"first": Status.SENT, "second": "duplicate"}
        assert len(meta.sent_messages) == 1
        assert AlertMessage.objects.get().status == Status.SENT

    def test_the_row_and_the_claim_are_committed_before_meta_is_called(self, recipient, confirmed):
        """A worker killed during the send can't roll the row back: another connection sees
        it ``sending``, and the redelivery doesn't create a fresh queued row."""
        meta = SlowMeta()
        seen: dict[str, object] = {}
        with override_client(meta):
            worker = in_thread(lambda: run(recipient, confirmed))
            assert meta.at_meta.wait(timeout=10)
            statuses = AlertMessage.objects.values_list("status", flat=True)
            other = in_thread(lambda: seen.update(rows=list(statuses.all())))
            other.join(timeout=15)
            meta.release.set()
            worker.join(timeout=15)

        assert seen == {"rows": [Status.SENDING]}

    def test_a_worker_killed_after_meta_accepted_is_not_sent_again(self, recipient, confirmed):
        meta = AcceptedThenCrash()
        with override_client(meta):
            worker = in_thread(lambda: run(recipient, confirmed))
            worker.join(timeout=15)
            assert AlertMessage.objects.get().status == Status.SENDING

            assert run(recipient, confirmed).result == "duplicate"

        assert AlertMessage.objects.count() == 1
        assert len(meta.sent_messages) == 1


# --- What Meta answered ---------------------------------------------------------------------


@pytest.mark.django_db
class TestMetaAnswer:
    """A Graph error body or HTTP 429 means Meta refused the message (retried); no structured
    answer means it may have been accepted (``network_unknown``, never resent)."""

    @pytest.mark.parametrize(
        "error",
        [
            error_from_response(500, {"error": {"code": 1, "message": "An unknown error"}}),
            error_from_response(503, {"error": {"code": 131000, "message": "Unknown error"}}),
            error_from_response(429, None),
            error_from_response(400, {"error": {"code": 130429, "message": "Rate limit hit"}}),
        ],
        ids=["code_1", "code_131000", "http_429", "code_130429"],
    )
    def test_a_refusal_is_released_and_sent_once(self, recipient, confirmed, fake_graph, error):
        fake_graph.fail("send_message", error)

        assert run(recipient, confirmed).result == Status.SENT
        assert run(recipient, confirmed).result == "duplicate"

        assert len(fake_graph.calls_to("send_message")) == 2
        assert len(fake_graph.sent_messages) == 1

    @pytest.mark.parametrize(
        "error",
        [
            error_from_response(504, None),
            error_from_response(502, "<html>Bad gateway</html>"),
            GraphAPIError("Graph API returned a response that is not JSON.", http_status=200),
        ],
        ids=["http_504_no_body", "http_502_html", "unreadable_2xx"],
    )
    def test_no_clear_answer_is_unknown_and_never_resent(
        self, recipient, confirmed, fake_graph, error
    ):
        fake_graph.fail("send_message", error)

        assert run(recipient, confirmed).result == Status.FAILED
        message = AlertMessage.objects.get()
        assert (message.status, message.error_code) == (Status.FAILED, services.NETWORK_UNKNOWN)
        assert "delivery is unknown" in message.error_message

        assert run(recipient, confirmed).result == "duplicate"
        age(message, minutes=60)
        assert tasks.sweep_alerts() == {"unknown": 0, "expired": 0, "resent": 0}
        assert len(fake_graph.calls_to("send_message")) == 1
        assert fake_graph.sent_messages == []

    def test_a_local_error_before_the_claim_leaves_it_queued(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        def broken(outbound):
            raise ValueError("bad template params")

        with monkeypatch.context() as patch:
            patch.setattr(services, "prepare_send", broken)
            assert run(recipient, confirmed).failed()
        assert AlertMessage.objects.get().status == Status.QUEUED

        assert run(recipient, confirmed).result == Status.SENT
        assert len(fake_graph.sent_messages) == 1


@pytest.mark.django_db
class TestLegacyRows:
    """Rows the code before sending-once left ``queued`` for a retry after a network error or
    a 5xx without a body (``error_code`` was the error type name) may have reached Meta."""

    @pytest.mark.parametrize("code", tasks.LEGACY_UNKNOWN_CODES)
    def test_a_redelivery_never_sends_a_legacy_row(
        self, recipient, confirmed, fake_graph, monkeypatch, code
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        AlertMessage.objects.filter(pk=message.pk).update(error_code=code)

        assert run(recipient, confirmed).result == Status.FAILED

        message.refresh_from_db()
        assert (message.status, message.error_code) == (Status.FAILED, services.NETWORK_UNKNOWN)
        assert fake_graph.sent_messages == []

    @pytest.mark.parametrize("minutes", [1, 30])
    def test_the_sweep_never_sends_a_legacy_row(
        self, recipient, confirmed, fake_graph, monkeypatch, minutes
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        AlertMessage.objects.filter(pk=message.pk).update(error_code="NetworkError")
        age(message, minutes=minutes)

        assert tasks.sweep_alerts() == {"unknown": 1, "expired": 0, "resent": 0}

        message.refresh_from_db()
        assert (message.status, message.error_code) == (Status.FAILED, services.NETWORK_UNKNOWN)
        assert fake_graph.sent_messages == []

    def test_a_legacy_rate_limited_row_is_still_sent(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        AlertMessage.objects.filter(pk=message.pk).update(error_code="130429")

        assert run(recipient, confirmed).result == Status.SENT
        assert len(fake_graph.sent_messages) == 1


@pytest.mark.django_db
class TestSweepEdges:
    def sending(self, recipient, order) -> AlertMessage:
        """A row claimed by a worker that died during the send."""
        meta = AcceptedThenCrash()
        with override_client(meta):
            assert run(recipient, order).failed()
        return AlertMessage.objects.get()

    def test_a_send_at_14_minutes_is_left_alone(self, recipient, confirmed):
        message = self.sending(recipient, confirmed)
        age(message, minutes=14)

        assert tasks.sweep_alerts()["unknown"] == 0
        message.refresh_from_db()
        assert message.status == Status.SENDING

    def test_a_send_at_16_minutes_is_unknown(self, recipient, confirmed):
        message = self.sending(recipient, confirmed)
        age(message, minutes=16)

        assert tasks.sweep_alerts()["unknown"] == 1
        message.refresh_from_db()
        assert (message.status, message.error_code) == (Status.FAILED, services.NETWORK_UNKNOWN)
        assert message.error_message == tasks.INTERRUPTED

    def test_a_queued_alert_at_11_minutes_is_sent_again(
        self, recipient, confirmed, fake_graph, monkeypatch
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        age(message, minutes=11)

        assert tasks.sweep_alerts()["resent"] == 1
        assert len(fake_graph.sent_messages) == 1

    @pytest.mark.parametrize("gone", ["recipient_id", "order_id"])
    def test_an_alert_whose_recipient_or_order_is_gone_expires(
        self, recipient, confirmed, fake_graph, monkeypatch, gone
    ):
        message = queue_without_claim(recipient, confirmed, monkeypatch)
        AlertMessage.objects.filter(pk=message.pk).update(**{gone: None})
        age(message, minutes=11)

        assert tasks.sweep_alerts() == {"unknown": 0, "expired": 1, "resent": 0}
        message.refresh_from_db()
        assert (message.status, message.error_code) == (Status.FAILED, tasks.EXPIRED)
        assert fake_graph.sent_messages == []
