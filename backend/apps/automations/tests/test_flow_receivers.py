"""Routing of stored messages to the flow engine (docs/contracts/flows.md, "Order of handling")."""

from types import SimpleNamespace

import pytest

from apps.automations import receivers
from apps.automations.factories import FlowSessionFactory
from apps.automations.models import FlowSession
from apps.inbox import services as inbox_services
from apps.inbox.factories import MessageFactory
from apps.inbox.models import Message

pytestmark = pytest.mark.django_db

FLOW_TAP = "upc:flow:" + "a" * 32 + ":menu:sales"


@pytest.fixture
def queued(monkeypatch):
    """Every task the receiver queues, as ``(name, args)``."""
    calls: list[tuple] = []
    for name in (
        "process_inbound",
        "handle_consent_reply",
        "handle_flow_reply",
        "end_flow_for_manual_reply",
    ):
        fake = SimpleNamespace(
            delay=lambda *args, _name=name, **kwargs: calls.append((_name, args))
        )
        monkeypatch.setattr(receivers, name, fake)
    return calls


def test_flow_tap_goes_to_the_flow_engine(conversation, inbound, commit, queued):
    message = inbound("Sales", type=Message.Type.INTERACTIVE)

    with commit():
        inbox_services.emit_message_recorded(message, conversation, reply_id=FLOW_TAP)
        assert queued == []

    assert queued == [("handle_flow_reply", (str(message.pk), FLOW_TAP))]


def test_consent_tap_goes_first(conversation, inbound, commit, queued):
    message = inbound("Yes", type=Message.Type.INTERACTIVE)
    reply_id = "upc:consent:yes:" + "b" * 32 + ":0"

    with commit():
        inbox_services.emit_message_recorded(message, conversation, reply_id=reply_id)

    assert [name for name, _ in queued] == ["handle_consent_reply"]


def test_commerce_replies_never_reach_flows(conversation, inbound, commit, queued):
    message = inbound("Browse", type=Message.Type.INTERACTIVE)

    with commit():
        inbox_services.emit_message_recorded(message, conversation, reply_id="upc:shop:menu")

    assert queued == []


def test_plain_text_goes_to_process_inbound(conversation, inbound, commit, queued):
    message = inbound("hi")

    with commit():
        inbox_services.emit_message_recorded(message, conversation)

    assert [name for name, _ in queued] == ["process_inbound"]


def test_inbox_reply_hands_a_live_session_over(workspace, conversation, commit, queued):
    FlowSessionFactory(version__flow__workspace=workspace, conversation=conversation)
    reply = MessageFactory(conversation=conversation, source=Message.Source.INBOX)

    with commit():
        inbox_services.emit_message_recorded(reply, conversation)

    assert queued == [("end_flow_for_manual_reply", (str(conversation.pk), str(reply.pk)))]


def test_inbox_reply_without_a_live_session_does_nothing(workspace, conversation, commit, queued):
    FlowSessionFactory(
        version__flow__workspace=workspace,
        conversation=conversation,
        status=FlowSession.Status.COMPLETED,
    )
    reply = MessageFactory(conversation=conversation, source=Message.Source.INBOX)

    with commit():
        inbox_services.emit_message_recorded(reply, conversation)

    assert queued == []


def test_automation_messages_never_hand_over(workspace, conversation, commit, queued):
    FlowSessionFactory(version__flow__workspace=workspace, conversation=conversation)
    sent = MessageFactory(
        conversation=conversation, source=Message.Source.AUTOMATION, source_ref="flow:x"
    )

    with commit():
        inbox_services.emit_message_recorded(sent, conversation)

    assert queued == []


def test_end_to_end_tap_through_the_real_tasks(
    workspace, conversation, inbound, commit, fake_graph
):
    from .test_flow_engine import BUTTONS, button_ids, flow_messages, publish, texts

    publish(workspace, BUTTONS)
    with commit():
        inbox_services.emit_message_recorded(inbound("hi"), conversation)
    reply_id = button_ids(flow_messages(conversation).get())[0]

    with commit():
        tap = inbound("Sales", type=Message.Type.INTERACTIVE)
        inbox_services.emit_message_recorded(tap, conversation, reply_id=reply_id)

    assert texts(conversation)[-1] == "Sales it is."
