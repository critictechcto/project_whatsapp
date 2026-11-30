"""Beat tasks for flows: timers (wait, no_reply, timeout), expiry and the manual-reply handover."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.automations import schedules, tasks
from apps.automations.flows import engine
from apps.automations.models import FlowSession, FlowStepLog
from apps.billing import entitlements
from apps.inbox.factories import MessageFactory
from apps.inbox.models import Message

from .test_flow_engine import BUTTONS, edge, node, publish, start, texts

pytestmark = pytest.mark.django_db

Status = FlowSession.Status


def run(workspace, conversation, graph, **flow_kwargs) -> FlowSession:
    flow = publish(workspace, graph, **flow_kwargs)
    return engine.start_session(flow=flow, conversation=conversation, source="test")


def make_due(session: FlowSession) -> None:
    FlowSession.objects.filter(pk=session.pk).update(
        wait_until=timezone.now() - timedelta(seconds=1)
    )


WAIT = {
    "nodes": [
        start(),
        node("pause", "wait", amount=10, unit="minutes"),
        node("later", "send_message", text="Still there?"),
    ],
    "edges": [edge("start", "next", "pause"), edge("pause", "next", "later")],
}

NO_REPLY = {
    "nodes": [
        start(),
        node(
            "menu",
            "send_buttons",
            text="Pick",
            buttons=[{"id": "a", "title": "A"}],
            no_reply_minutes=60,
        ),
        node("a_msg", "send_message", text="A!"),
        node("nudge", "send_message", text="Just checking in."),
    ],
    "edges": [
        edge("start", "next", "menu"),
        edge("menu", "button:a", "a_msg"),
        edge("menu", "no_reply", "nudge"),
    ],
}

TIMEOUT = {
    "nodes": [
        start(),
        node(
            "ask",
            "ask_question",
            text="Name?",
            save_to={"kind": "contact_name"},
            answer_type="text",
            timeout_minutes=15,
        ),
        node("bye", "send_message", text="Talk later."),
    ],
    "edges": [edge("start", "next", "ask"), edge("ask", "timeout", "bye")],
}


def test_beat_schedule_entries():
    assert schedules.BEAT_SCHEDULE["automations.resume_flow_waits"]["task"] == (
        tasks.resume_flow_waits.name
    )
    assert schedules.BEAT_SCHEDULE["automations.expire_flow_sessions"]["task"] == (
        tasks.expire_flow_sessions.name
    )


def test_wait_resumes_when_due(workspace, conversation):
    session = run(workspace, conversation, WAIT)
    assert tasks.resume_flow_waits.delay().get() == 0  # not due yet

    make_due(session)
    assert tasks.resume_flow_waits.delay().get() == 1

    session.refresh_from_db()
    assert session.status == Status.COMPLETED
    assert texts(conversation) == ["Still there?"]
    assert tasks.resume_flow_waits.delay().get() == 0  # nothing left


def test_no_reply_follows_its_handle(workspace, conversation):
    session = run(workspace, conversation, NO_REPLY)
    make_due(session)

    engine.resume_due_sessions()

    assert texts(conversation)[-1] == "Just checking in."
    session.refresh_from_db()
    assert session.status == Status.COMPLETED


def test_no_reply_without_an_edge_completes(workspace, conversation):
    graph = {"nodes": NO_REPLY["nodes"][:3], "edges": NO_REPLY["edges"][:2]}
    session = run(workspace, conversation, graph)
    make_due(session)

    engine.resume_due_sessions()

    session.refresh_from_db()
    assert session.status == Status.COMPLETED


def test_ask_question_timeout(workspace, conversation):
    session = run(workspace, conversation, TIMEOUT)
    make_due(session)

    engine.resume_due_sessions()

    assert texts(conversation)[-1] == "Talk later."


def test_tick_is_handled_once(workspace, conversation):
    session = run(workspace, conversation, WAIT)
    make_due(session)
    session.refresh_from_db()
    due = session.wait_until

    assert engine.resume_session(session.pk, conversation_id=conversation.pk) is True
    assert engine.resume_session(session.pk, conversation_id=conversation.pk) is False
    assert FlowStepLog.objects.filter(
        session=session, trigger_key=f"tick:{due.isoformat()}"
    ).exists()
    assert texts(conversation) == ["Still there?"]


def test_resume_without_the_feature_ends_the_session(workspace, conversation, monkeypatch):
    session = run(workspace, conversation, WAIT)
    make_due(session)
    monkeypatch.setattr(entitlements, "has_feature", lambda ws, f: f != entitlements.CHATBOT_FLOWS)

    engine.resume_due_sessions()

    session.refresh_from_db()
    assert session.status == Status.EXPIRED
    assert texts(conversation) == []


def test_one_broken_session_does_not_stop_the_others(workspace, conversation, monkeypatch):
    session = run(workspace, conversation, WAIT)
    make_due(session)
    calls = []
    real = engine.resume_session

    def flaky(session_id, **kwargs):
        calls.append(session_id)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return real(session_id, **kwargs)

    monkeypatch.setattr(engine, "resume_session", flaky)

    assert engine.resume_due_sessions() == 0
    assert calls == [session.pk]


def test_expire_sessions(workspace, conversation):
    live = run(workspace, conversation, BUTTONS, session_timeout_minutes=5)
    assert live.status == Status.WAITING_REPLY
    assert tasks.expire_flow_sessions.delay().get() == 0

    FlowSession.objects.filter(pk=live.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert tasks.expire_flow_sessions.delay().get() == 1

    live.refresh_from_db()
    assert live.status == Status.EXPIRED
    assert live.ended_at is not None
    assert FlowStepLog.objects.filter(
        session=live, status=FlowStepLog.Status.SKIPPED, detail="The session timed out."
    ).exists()
    assert tasks.expire_flow_sessions.delay().get() == 0


def test_end_flow_for_manual_reply_task(workspace, conversation):
    session = run(workspace, conversation, BUTTONS)
    reply = MessageFactory(conversation=conversation, source=Message.Source.INBOX)

    assert tasks.end_flow_for_manual_reply.delay(str(conversation.pk), str(reply.pk)).get()

    session.refresh_from_db()
    assert session.status == Status.HANDED_OVER


def test_manual_reply_before_the_session_started_is_ignored(workspace, conversation):
    reply = MessageFactory(conversation=conversation, source=Message.Source.INBOX)
    session = run(workspace, conversation, BUTTONS)

    assert engine.end_for_manual_reply(conversation.pk, reply.pk) is False
    session.refresh_from_db()
    assert session.status == Status.WAITING_REPLY


def test_handle_flow_reply_task(workspace, conversation, inbound):
    session = run(workspace, conversation, BUTTONS)
    tap = inbound("Sales")
    reply_id = f"upc:flow:{session.pk.hex}:menu:sales"

    assert tasks.handle_flow_reply.delay(str(tap.pk), reply_id).get() is True
    assert texts(conversation)[-1] == "Sales it is."
