"""Flow runtime: starting, replies, taps, takeover, rules order, guards and idempotency."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.automations import engine as rule_engine
from apps.automations.factories import AutomationRuleFactory, FlowFactory, FlowVersionFactory
from apps.automations.flows import engine, nodes, spec
from apps.automations.models import AutomationRun, Flow, FlowSession, FlowStepLog
from apps.billing import entitlements
from apps.contacts.factories import ContactFactory
from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.inbox.models import Message
from apps.whatsapp.factories import PhoneNumberFactory

pytestmark = pytest.mark.django_db

Status = FlowSession.Status


def node(node_id: str, node_type: str, **config) -> dict:
    return {"id": node_id, "type": node_type, "position": {"x": 0, "y": 0}, "config": config}


def edge(source: str, handle: str, target: str) -> dict:
    return {
        "id": f"{source}-{handle}-{target}".replace(":", "-"),
        "source": source,
        "source_handle": handle,
        "target": target,
    }


def start(*keywords: str) -> dict:
    return node(
        "start",
        "start",
        trigger="keyword",
        keywords=list(keywords or ["hi"]),
        keyword_match="exact",
    )


def publish(workspace, graph: dict, *, trigger="keyword", keywords=("hi",), **kwargs) -> Flow:
    flow = FlowFactory(workspace=workspace, draft_graph=graph, **kwargs)
    version = FlowVersionFactory(flow=flow, number=1)
    flow.published_version = version
    flow.status = Flow.Status.ACTIVE
    flow.trigger = trigger
    flow.keywords = list(keywords)
    flow.keyword_match = "exact"
    flow.save()
    return flow


def flow_messages(conversation):
    return Message.objects.filter(
        conversation=conversation,
        source=Message.Source.AUTOMATION,
        source_ref__startswith="flow:",
    ).order_by("created_at")


def texts(conversation) -> list[str]:
    return [m.text for m in flow_messages(conversation)]


def session_of(conversation) -> FlowSession:
    return FlowSession.objects.filter(conversation=conversation).latest("created_at")


def button_ids(message) -> list[str]:
    return [b["reply"]["id"] for b in message.payload["interactive"]["action"]["buttons"]]


def deliver(inbound, text: str, **kwargs):
    """Store an inbound message and give it to the rule engine (flows first)."""
    message = inbound(text, **kwargs)
    return message, rule_engine.process_inbound(message.pk)


GREETING = {
    "nodes": [start(), node("hello", "send_message", text="Hello {{contact.name}}!")],
    "edges": [edge("start", "next", "hello")],
}

BUTTONS = {
    "nodes": [
        start(),
        node(
            "menu",
            "send_buttons",
            text="Pick one",
            buttons=[{"id": "sales", "title": "Sales"}, {"id": "help", "title": "Support"}],
        ),
        node("sales_msg", "send_message", text="Sales it is."),
        node("help_msg", "send_message", text="Support it is."),
    ],
    "edges": [
        edge("start", "next", "menu"),
        edge("menu", "button:sales", "sales_msg"),
        edge("menu", "button:help", "help_msg"),
    ],
}

ASK = {
    "nodes": [
        start(),
        node(
            "ask",
            "ask_question",
            text="Your email?",
            save_to={"kind": "contact_email"},
            answer_type="email",
            retries=1,
            retry_text="",
        ),
        node("ok", "send_message", text="Thanks, {{contact.email}}."),
        node("bad", "send_message", text="Never mind."),
    ],
    "edges": [
        edge("start", "next", "ask"),
        edge("ask", "answered", "ok"),
        edge("ask", "invalid", "bad"),
    ],
}


# --- Starting ------------------------------------------------------------------------------------


def test_keyword_starts_the_flow_and_skips_rules(workspace, conversation, inbound):
    flow = publish(workspace, GREETING)
    AutomationRuleFactory(workspace=workspace, keywords=["hi"])

    _, runs = deliver(inbound, "Hi")

    assert runs == []
    assert not AutomationRun.objects.exists()
    assert texts(conversation) == ["Hello Priya Sharma!"]
    session = session_of(conversation)
    assert session.status == Status.COMPLETED
    assert session.source == FlowSession.Source.TRIGGER
    assert session.variables["last_reply"] == "Hi"
    flow.refresh_from_db()
    assert flow.run_count == 1
    assert flow.last_triggered_at is not None
    message = flow_messages(conversation).get()
    assert message.source_ref == f"flow:{flow.pk}"
    assert message.idempotency_key.startswith(f"flow:{session.pk}:hello:")


def test_rules_run_when_no_flow_matches(workspace, conversation, inbound):
    publish(workspace, GREETING)
    rule = AutomationRuleFactory(workspace=workspace, keywords=["price"])

    _, runs = deliver(inbound, "price")

    assert [run.rule_id for run in runs] == [rule.pk]
    assert not FlowSession.objects.exists()


def test_inactive_draft_and_other_number_flows_never_start(workspace, conversation, inbound):
    paused = publish(workspace, GREETING)
    paused.status = Flow.Status.PAUSED
    paused.save()
    FlowFactory(workspace=workspace, draft_graph=GREETING, status=Flow.Status.DRAFT)
    other_number = PhoneNumberFactory(workspace=workspace, waba__workspace=workspace)
    publish(workspace, GREETING, phone_number=other_number)

    deliver(inbound, "hi")

    assert not FlowSession.objects.exists()


def test_priority_then_age_picks_the_flow(workspace, conversation, inbound):
    publish(workspace, GREETING, priority=50)
    first = publish(workspace, BUTTONS, priority=10)

    deliver(inbound, "hi")

    assert session_of(conversation).flow_id == first.pk


def test_first_inbound_and_new_contact_triggers(workspace, conversation, inbound):
    flow = publish(workspace, GREETING, trigger="first_inbound", keywords=())
    message = inbound("anything")

    rule_engine.process_inbound(message.pk, is_first_inbound=True, contact_created=False)
    assert session_of(conversation).flow_id == flow.pk

    second = inbound("again")
    rule_engine.process_inbound(second.pk, is_first_inbound=False, contact_created=False)
    assert FlowSession.objects.count() == 1


def test_new_contact_trigger(workspace, conversation, inbound):
    flow = publish(workspace, GREETING, trigger="new_contact", keywords=())
    message = inbound("hello")

    rule_engine.process_inbound(message.pk, is_first_inbound=False, contact_created=True)

    assert session_of(conversation).flow_id == flow.pk


def test_manual_trigger_never_matches(workspace, conversation, inbound):
    publish(workspace, GREETING, trigger="manual", keywords=())

    deliver(inbound, "hi")

    assert not FlowSession.objects.exists()


def test_start_session_runs_the_published_version_not_the_draft(workspace, conversation):
    flow = publish(workspace, GREETING)
    flow.draft_graph = {"nodes": [start()], "edges": []}
    flow.save()

    session = engine.start_session(flow=flow, conversation=conversation, source="test")

    assert session.status == Status.COMPLETED
    assert texts(conversation) == ["Hello Priya Sharma!"]
    assert FlowStepLog.objects.filter(session=session, trigger_key="start").count() == 2


def test_start_session_refuses_inactive_flows(workspace, conversation):
    draft = FlowFactory(workspace=workspace)
    with pytest.raises(engine.FlowNotActive):
        engine.start_session(flow=draft, conversation=conversation, source="test")

    other = publish(workspace, GREETING, phone_number=PhoneNumberFactory(workspace=workspace))
    with pytest.raises(engine.FlowNotActive):
        engine.start_session(flow=other, conversation=conversation, source="test")


def test_start_session_refuses_another_workspaces_flow(workspace, other_workspace, conversation):
    foreign = publish(other_workspace, GREETING)

    with pytest.raises(engine.FlowNotActive):
        engine.start_session(flow=foreign, conversation=conversation, source="test")


def test_start_session_without_the_plan_feature(workspace, conversation, monkeypatch):
    flow = publish(workspace, GREETING)
    monkeypatch.setattr(entitlements, "has_feature", lambda ws, f: f != entitlements.CHATBOT_FLOWS)

    with pytest.raises(engine.FlowsNotInPlan):
        engine.start_session(flow=flow, conversation=conversation, source="test")


def test_start_session_replaces_the_live_session(workspace, conversation):
    waiting = publish(workspace, BUTTONS)
    first = engine.start_session(flow=waiting, conversation=conversation, source="test")
    assert first.status == Status.WAITING_REPLY

    engine.start_session(
        flow=publish(workspace, GREETING), conversation=conversation, source="test"
    )

    first.refresh_from_db()
    assert first.status == Status.REPLACED
    assert first.ended_at is not None


# --- Replies -------------------------------------------------------------------------------------


def test_button_tap_follows_its_handle(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")
    session = session_of(conversation)
    menu = flow_messages(conversation).get()
    assert button_ids(menu) == [
        f"upc:flow:{session.pk.hex}:menu:sales",
        f"upc:flow:{session.pk.hex}:menu:help",
    ]
    assert session.status == Status.WAITING_REPLY

    tap = inbound("Support", type=Message.Type.INTERACTIVE)
    assert engine.handle_tap(tap.pk, button_ids(menu)[1]) is True

    session.refresh_from_db()
    assert texts(conversation)[-1] == "Support it is."
    assert session.status == Status.COMPLETED


def test_typed_button_title_counts_as_a_tap(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")

    deliver(inbound, "  sales ")

    assert texts(conversation)[-1] == "Sales it is."


def test_unmatched_reply_is_reprompted_then_the_session_completes(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")

    for _ in range(spec.MAX_REPROMPTS):
        deliver(inbound, "what?")
    assert flow_messages(conversation).count() == 1 + spec.MAX_REPROMPTS
    assert session_of(conversation).status == Status.WAITING_REPLY

    deliver(inbound, "still what?")
    assert session_of(conversation).status == Status.COMPLETED
    assert flow_messages(conversation).count() == 1 + spec.MAX_REPROMPTS


def test_unmatched_reply_follows_other_when_connected(workspace, conversation, inbound):
    graph = {
        "nodes": [*BUTTONS["nodes"], node("fallback", "send_message", text="Let me get someone.")],
        "edges": [*BUTTONS["edges"], edge("menu", "other", "fallback")],
    }
    publish(workspace, graph)
    deliver(inbound, "hi")

    deliver(inbound, "neither")

    assert texts(conversation)[-1] == "Let me get someone."


def test_ask_question_saves_a_valid_answer(workspace, conversation, contact, inbound):
    publish(workspace, ASK)
    deliver(inbound, "hi")

    deliver(inbound, " new@example.com ")

    contact.refresh_from_db()
    assert contact.email == "new@example.com"
    assert texts(conversation) == ["Your email?", "Thanks, new@example.com."]


def test_ask_question_retries_then_follows_invalid(workspace, conversation, contact, inbound):
    publish(workspace, ASK)
    deliver(inbound, "hi")

    deliver(inbound, "not an email")
    assert texts(conversation)[-1] == nodes.DEFAULT_RETRY_TEXT["email"]
    assert session_of(conversation).retries == 1

    deliver(inbound, "still not")
    assert texts(conversation)[-1] == "Never mind."
    contact.refresh_from_db()
    assert contact.email == "priya@example.com"


def test_message_during_a_timer_is_consumed(workspace, conversation, inbound):
    graph = {
        "nodes": [start(), node("pause", "wait", amount=10, unit="minutes")],
        "edges": [edge("start", "next", "pause")],
    }
    publish(workspace, graph)
    AutomationRuleFactory(workspace=workspace, keywords=["price"])
    deliver(inbound, "hi")

    _, runs = deliver(inbound, "price")

    assert runs == []
    assert session_of(conversation).status == Status.WAITING_TIMER


def test_keyword_takeover_replaces_the_live_session(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    other = publish(workspace, GREETING, keywords=("menu",))
    deliver(inbound, "hi")
    first = session_of(conversation)

    deliver(inbound, "menu")

    first.refresh_from_db()
    assert first.status == Status.REPLACED
    assert session_of(conversation).flow_id == other.pk
    assert texts(conversation)[-1] == "Hello Priya Sharma!"


def test_expired_live_session_is_ended_before_matching(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")
    FlowSession.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    rule = AutomationRuleFactory(workspace=workspace, keywords=["sales"])

    _, runs = deliver(inbound, "sales")

    assert session_of(conversation).status == Status.EXPIRED
    assert [run.rule_id for run in runs] == [rule.pk]


# --- Taps ----------------------------------------------------------------------------------------


def test_stale_tap_is_ignored(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")
    reply_id = button_ids(flow_messages(conversation).get())[0]
    engine.handle_tap(inbound("Sales").pk, reply_id)
    count = flow_messages(conversation).count()

    assert engine.handle_tap(inbound("Sales").pk, reply_id) is False
    assert flow_messages(conversation).count() == count


def test_tap_from_another_conversation_is_ignored(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")
    reply_id = button_ids(flow_messages(conversation).get())[0]
    stranger = ContactFactory(workspace=workspace)
    elsewhere = ConversationFactory(
        workspace=workspace, contact=stranger, phone_number=conversation.phone_number
    )
    message = MessageFactory(conversation=elsewhere, inbound=True, text="Sales")

    assert engine.handle_tap(message.pk, reply_id) is False
    assert session_of(conversation).status == Status.WAITING_REPLY


def test_tap_from_another_workspace_is_ignored(workspace, other_workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")
    reply_id = button_ids(flow_messages(conversation).get())[0]
    foreign = ConversationFactory(workspace=other_workspace, window_open=True)
    message = MessageFactory(conversation=foreign, inbound=True, text="Sales")

    assert engine.handle_tap(message.pk, reply_id) is False
    assert session_of(conversation).status == Status.WAITING_REPLY


def test_malformed_tap_is_ignored(inbound):
    assert engine.handle_tap(inbound("x").pk, "upc:flow:nothex:menu:a") is False
    assert engine.handle_tap(inbound("x").pk, "upc:shop:menu") is False


# --- Idempotency ---------------------------------------------------------------------------------


def test_redelivered_message_is_handled_once(workspace, conversation, inbound):
    publish(workspace, ASK)
    deliver(inbound, "hi")
    answer, _ = deliver(inbound, "nope")

    rule_engine.process_inbound(answer.pk)
    rule_engine.process_inbound(answer.pk)

    assert texts(conversation) == ["Your email?", nodes.DEFAULT_RETRY_TEXT["email"]]
    assert session_of(conversation).retries == 1


def test_redelivered_start_message_starts_one_session(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    message, _ = deliver(inbound, "hi")

    assert engine.handle_inbound(message) is True

    assert FlowSession.objects.count() == 1
    assert flow_messages(conversation).count() == 1


def test_redelivered_tap_is_handled_once(workspace, conversation, inbound):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")
    reply_id = button_ids(flow_messages(conversation).get())[0]
    tap = inbound("Sales")

    assert engine.handle_tap(tap.pk, reply_id) is True
    assert engine.handle_tap(tap.pk, reply_id) is True
    assert texts(conversation).count("Sales it is.") == 1


# --- Guards --------------------------------------------------------------------------------------


def test_outside_the_service_window_fails_the_session(workspace, conversation, inbound):
    publish(workspace, GREETING)
    message = inbound("hi")
    conversation.service_window_expires_at = timezone.now() - timedelta(minutes=1)
    conversation.save(update_fields=["service_window_expires_at"])

    rule_engine.process_inbound(message.pk)

    session = session_of(conversation)
    assert session.status == Status.FAILED
    failed = FlowStepLog.objects.get(session=session, status=FlowStepLog.Status.FAILED)
    assert failed.node_id == "hello"
    assert not flow_messages(conversation).exists()


def test_hourly_cap_fails_the_session(workspace, conversation, inbound):
    flow = publish(workspace, GREETING)
    MessageFactory.create_batch(
        spec.MAX_FLOW_SENDS_PER_HOUR,
        conversation=conversation,
        source=Message.Source.AUTOMATION,
        source_ref=f"flow:{flow.pk}",
    )

    deliver(inbound, "hi")

    session = session_of(conversation)
    assert session.status == Status.FAILED
    assert "hourly_limit" in FlowStepLog.objects.get(session=session, node_id="hello").detail


def test_step_budget_stops_a_runaway_turn(workspace, conversation, inbound):
    chain = [node(f"t{i}", "add_tags", tag_ids=[]) for i in range(spec.MAX_STEPS_PER_TURN + 5)]
    graph = {
        "nodes": [start(), *chain],
        "edges": [edge("start", "next", "t0")]
        + [edge(f"t{i}", "next", f"t{i + 1}") for i in range(len(chain) - 1)],
    }
    publish(workspace, graph)

    deliver(inbound, "hi")

    session = session_of(conversation)
    assert session.status == Status.FAILED
    assert FlowStepLog.objects.filter(session=session).count() == spec.MAX_STEPS_PER_TURN + 1


def test_live_session_without_the_feature_ends_and_rules_run(
    workspace, conversation, inbound, monkeypatch
):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")
    rule = AutomationRuleFactory(workspace=workspace, keywords=["sales"])
    monkeypatch.setattr(entitlements, "has_feature", lambda ws, f: f != entitlements.CHATBOT_FLOWS)

    _, runs = deliver(inbound, "sales")

    assert session_of(conversation).status == Status.EXPIRED
    assert [run.rule_id for run in runs] == [rule.pk]
    assert FlowStepLog.objects.filter(status=FlowStepLog.Status.SKIPPED).exists()


def test_no_flow_starts_without_the_feature(workspace, conversation, inbound, monkeypatch):
    publish(workspace, GREETING)
    monkeypatch.setattr(entitlements, "has_feature", lambda ws, f: f != entitlements.CHATBOT_FLOWS)

    deliver(inbound, "hi")

    assert not FlowSession.objects.exists()


def test_flows_never_start_in_another_workspace(workspace, other_workspace, inbound, conversation):
    publish(other_workspace, GREETING)

    deliver(inbound, "hi")

    assert not FlowSession.objects.exists()


# --- Ending --------------------------------------------------------------------------------------


def test_end_session(workspace, conversation):
    session = engine.start_session(
        flow=publish(workspace, BUTTONS), conversation=conversation, source="test"
    )

    engine.end_session(session, status=Status.COMPLETED, detail="Stopped from the dashboard.")
    again = engine.end_session(session, status=Status.FAILED)

    assert again.status == Status.COMPLETED
    log = FlowStepLog.objects.filter(session=session).latest("created_at")
    assert log.detail == "Stopped from the dashboard."
    with pytest.raises(ValueError):
        engine.end_session(session, status=Status.ACTIVE)


def test_manual_reply_hands_the_session_over(workspace, conversation):
    session = engine.start_session(
        flow=publish(workspace, BUTTONS), conversation=conversation, source="test"
    )
    reply = MessageFactory(conversation=conversation, source=Message.Source.INBOX)

    assert engine.end_for_manual_reply(conversation.pk, reply.pk) is True

    session.refresh_from_db()
    assert session.status == Status.HANDED_OVER
    assert engine.end_for_manual_reply(conversation.pk, reply.pk) is False


def test_expires_at_counts_from_the_wait(workspace, conversation):
    graph = {
        "nodes": [start(), node("pause", "wait", amount=3, unit="days")],
        "edges": [edge("start", "next", "pause")],
    }
    flow = publish(workspace, graph, session_timeout_minutes=60)

    session = engine.start_session(flow=flow, conversation=conversation, source="test")

    assert session.expires_at == session.wait_until + timedelta(minutes=60)


# --- Rule action and go_to_flow ------------------------------------------------------------------


def test_start_flow_rule_action(workspace, conversation, inbound):
    flow = publish(workspace, GREETING, keywords=("nothing-matches",))
    rule = AutomationRuleFactory(
        workspace=workspace,
        keywords=["start"],
        actions=[{"type": "start_flow", "config": {"flow_id": str(flow.pk)}}],
    )

    _, runs = deliver(inbound, "start")

    assert runs[0].rule_id == rule.pk
    assert runs[0].status == AutomationRun.Status.SUCCEEDED
    session = session_of(conversation)
    assert runs[0].action_results[0]["session_id"] == str(session.pk)
    assert session.source == FlowSession.Source.RULE
    assert texts(conversation) == ["Hello Priya Sharma!"]


def test_start_flow_rule_action_fails_for_inactive_flows(workspace, conversation, inbound):
    draft = FlowFactory(workspace=workspace)
    AutomationRuleFactory(
        workspace=workspace,
        keywords=["start"],
        actions=[{"type": "start_flow", "config": {"flow_id": str(draft.pk)}}],
    )

    _, runs = deliver(inbound, "start")

    assert runs[0].status == AutomationRun.Status.FAILED
    assert runs[0].action_results[0]["code"] == "flow_not_active"


def test_go_to_flow_starts_the_target_with_the_variables(workspace, conversation, inbound):
    target = publish(
        workspace,
        {
            "nodes": [start("x"), node("bye", "send_message", text="Now in B, {{plan}}.")],
            "edges": [edge("start", "next", "bye")],
        },
        keywords=("x",),
    )
    source_graph = {
        "nodes": [
            start(),
            node(
                "ask",
                "ask_question",
                text="Plan?",
                save_to={"kind": "variable", "key": "plan"},
                answer_type="text",
            ),
            node("jump", "go_to_flow", flow_id=str(target.pk)),
        ],
        "edges": [edge("start", "next", "ask"), edge("ask", "answered", "jump")],
    }
    publish(workspace, source_graph)
    deliver(inbound, "hi")

    deliver(inbound, "gold")

    sessions = FlowSession.objects.filter(conversation=conversation).order_by("created_at")
    assert [s.status for s in sessions] == [Status.COMPLETED, Status.COMPLETED]
    assert sessions[1].source == FlowSession.Source.FLOW
    assert texts(conversation)[-1] == "Now in B, gold."


def test_go_to_flow_loop_fails(workspace, conversation, inbound):
    flow = publish(workspace, {"nodes": [start()], "edges": []})
    graph = {
        "nodes": [start(), node("jump", "go_to_flow", flow_id=str(flow.pk))],
        "edges": [edge("start", "next", "jump")],
    }
    flow.published_version.graph = graph
    flow.published_version.save()

    deliver(inbound, "hi")

    session = session_of(conversation)
    assert session.status == Status.FAILED
    assert "flow_loop" in FlowStepLog.objects.get(session=session, node_id="jump").detail
