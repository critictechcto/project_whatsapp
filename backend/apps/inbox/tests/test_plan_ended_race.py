"""Ending access while a message is being sent (docs/contracts/billing-paid-trial.md, "When access
ends"): dispatch holds a shared lock on the subscription row while it calls Meta, so access can't
end in the middle of a send and no send reaches Meta after the end. Separate connections in
threads, against PostgreSQL."""

import threading
import time

import pytest
from django.db import connection, transaction

from apps.billing import entitlements, transitions
from apps.billing.models import Subscription
from apps.inbox import sending
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message
from apps.whatsapp.client import override_client
from apps.whatsapp.client.fake import FakeGraphClient

pytestmark = pytest.mark.django_db(transaction=True)


class SlowMeta(FakeGraphClient):
    """Holds each ``send_message`` until the test releases it."""

    def __init__(self) -> None:
        super().__init__()
        self.at_meta = threading.Event()
        self.release = threading.Event()
        self.started_at: float | None = None

    def send_message(self, phone_number_id, message):
        self.started_at = time.monotonic()
        self.at_meta.set()
        assert self.release.wait(timeout=10)
        return super().send_message(phone_number_id, message)


def end_one(workspace):
    with transaction.atomic():
        row = Subscription.objects.select_for_update().get(workspace=workspace)
        transitions.end_access(row, "expired")
        row.save()


def end_many(workspace):
    transitions.end_access_rows(Subscription.objects.filter(workspace=workspace), "halted")


@pytest.mark.parametrize("ender", [end_one, end_many], ids=["end_access", "end_access_rows"])
def test_access_ends_only_after_the_send_at_meta_and_nothing_is_sent_after(
    workspace, contact, conversation, ender
):
    Subscription.objects.filter(workspace=workspace).update(status="active")
    entitlements.clear_cache(workspace)
    meta = SlowMeta()
    ended: dict[str, float] = {}
    results: dict[str, object] = {}

    def dispatch():
        try:
            results["first"] = dispatch_message.apply(args=[str(first.pk)], throw=False).result
        finally:
            connection.close()

    def end():
        try:
            ender(workspace)
            ended["at"] = time.monotonic()
        finally:
            connection.close()

    with override_client(meta):
        first, second = (
            sending.send_message(
                workspace=workspace,
                contact=contact,
                conversation=conversation,
                content=sending.TextContent(text),
                source=Message.Source.INBOX,
                dispatch=False,
            )
            for text in ("First", "Second")
        )
        sender = threading.Thread(target=dispatch)
        sender.start()
        assert meta.at_meta.wait(timeout=10)
        ending = threading.Thread(target=end)
        ending.start()
        time.sleep(0.5)

        # The end waits for the send already at Meta.
        assert "at" not in ended
        meta.release.set()
        sender.join(timeout=15)
        ending.join(timeout=15)
        assert not sender.is_alive() and not ending.is_alive()
        assert ended["at"] > meta.started_at

        # Once it has ended, nothing more reaches Meta.
        dispatch_message.apply(args=[str(second.pk)], throw=False)

    first.refresh_from_db()
    second.refresh_from_db()
    assert results["first"] == Message.Status.SENT
    assert first.status == Message.Status.SENT
    assert (second.status, second.error_code, second.error_message) == (
        Message.Status.FAILED,
        "plan_ended",
        "Not sent: your plan had ended",
    )
    assert [m["text"]["body"] for m in meta.sent_messages] == ["First"]


def test_a_send_after_the_end_committed_is_refused_without_waiting(
    workspace, contact, conversation
):
    Subscription.objects.filter(workspace=workspace).update(status="active")
    entitlements.clear_cache(workspace)
    meta = FakeGraphClient()
    with override_client(meta):
        message = sending.send_message(
            workspace=workspace,
            contact=contact,
            conversation=conversation,
            content=sending.TextContent("Late"),
            source=Message.Source.INBOX,
            dispatch=False,
        )
        end_one(workspace)
        dispatch_message.apply(args=[str(message.pk)], throw=False)

    message.refresh_from_db()
    assert (message.status, message.error_code) == ("failed", "plan_ended")
    assert meta.calls_to("send_message") == []
