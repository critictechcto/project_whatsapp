"""Each flow node type, run through the engine."""

from datetime import timedelta
from itertools import pairwise

import pytest
from django.utils import timezone

from apps.accounts.factories import UserFactory
from apps.automations import hooks
from apps.automations.factories import BusinessHoursFactory
from apps.automations.flows import engine, nodes
from apps.automations.models import FlowSession, FlowStepLog
from apps.billing import entitlements
from apps.contacts.factories import TagFactory
from apps.contacts.models import ConsentEvent, Contact
from apps.inbox.factories import MediaAssetFactory
from apps.inbox.models import Message
from apps.tenants.factories import MembershipFactory
from common.roles import Role

from .test_flow_engine import button_ids, deliver, edge, flow_messages, node, publish, start, texts

pytestmark = pytest.mark.django_db

Status = FlowSession.Status


def chain(*steps: dict, extra_edges=()) -> dict:
    """start → steps[0] → steps[1] … over each step's ``next`` handle."""
    ids = ["start", *(step["id"] for step in steps)]
    edges = [edge(a, "next", b) for a, b in pairwise(ids)]
    return {"nodes": [start(), *steps], "edges": [*edges, *extra_edges]}


def run(workspace, conversation, graph: dict) -> FlowSession:
    flow = publish(workspace, graph)
    return engine.start_session(flow=flow, conversation=conversation, source="test")


def steps(session) -> list[tuple[str, str]]:
    return list(
        FlowStepLog.objects.filter(session=session)
        .order_by("created_at")
        .values_list("node_id", "status")
    )


# --- Messages ------------------------------------------------------------------------------------


def test_send_message_fills_placeholders(workspace, conversation):
    session = run(
        workspace,
        conversation,
        chain(node("m", "send_message", text="{{contact.name}} in {{attr.city}} {{missing}}!")),
    )

    assert texts(conversation) == ["Priya Sharma in Pune !"]
    assert session.status == Status.COMPLETED


def test_send_message_with_a_file_sends_it_as_media(workspace, conversation):
    asset = MediaAssetFactory(
        workspace=workspace, mime_type="application/pdf", file_name="menu.pdf"
    )
    graph = chain(
        node("m", "send_message", text="Menu for {{contact.name}}", media_id=str(asset.pk))
    )

    session = run(workspace, conversation, graph)

    sent = flow_messages(conversation).get()
    assert sent.type == Message.Type.DOCUMENT
    assert sent.media_asset_id == asset.pk
    assert sent.text == "Menu for Priya Sharma"
    assert sent.payload["document"] == {"caption": "Menu for Priya Sharma", "filename": "menu.pdf"}
    assert session.status == Status.COMPLETED


def test_a_missing_file_fails_the_session(workspace, conversation):
    asset = MediaAssetFactory(workspace=workspace, mime_type="image/jpeg")
    flow = publish(workspace, chain(node("m", "send_message", text="", media_id=str(asset.pk))))
    asset.delete()

    session = engine.start_session(flow=flow, conversation=conversation, source="test")

    assert session.status == Status.FAILED
    assert not flow_messages(conversation).exists()


def test_empty_message_fails_the_session(workspace, conversation):
    session = run(workspace, conversation, chain(node("m", "send_message", text="{{nothing}}")))

    assert session.status == Status.FAILED
    assert ("m", FlowStepLog.Status.FAILED) in steps(session)


def test_send_list_row_tap(workspace, conversation, inbound):
    graph = {
        "nodes": [
            start(),
            node(
                "pick",
                "send_list",
                text="Choose a branch",
                button_label="Branches",
                rows=[
                    {"id": "pune", "title": "Pune", "description": "FC Road"},
                    {"id": "mumbai", "title": "Mumbai", "description": ""},
                ],
            ),
            node("done", "send_message", text="Picked {{last_reply}}."),
        ],
        "edges": [
            edge("start", "next", "pick"),
            edge("pick", "row:pune", "done"),
            edge("pick", "row:mumbai", "done"),
        ],
    }
    session = run(workspace, conversation, graph)
    sent = flow_messages(conversation).get()
    rows = sent.payload["interactive"]["action"]["sections"][0]["rows"]
    assert rows[1]["id"] == nodes.tap_id(session, "pick", "mumbai")

    engine.handle_tap(inbound("Mumbai").pk, rows[1]["id"])

    assert texts(conversation)[-1] == "Picked Mumbai."


def test_no_reply_minutes_sets_the_deadline(workspace, conversation):
    graph = chain(
        node(
            "menu",
            "send_buttons",
            text="Pick",
            buttons=[{"id": "a", "title": "A"}],
            no_reply_minutes=30,
        )
    )
    before = timezone.now()

    session = run(workspace, conversation, graph)

    assert session.status == Status.WAITING_REPLY
    assert before + timedelta(minutes=30) <= session.wait_until
    assert session.wait_until <= timezone.now() + timedelta(minutes=30)


# --- Questions -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer_type", "text", "expected"),
    [
        ("text", " hello ", "hello"),
        ("number", "1,250", "1250"),
        ("number", "12.5", "12.5"),
        ("number", "twelve", None),
        ("number", "NaN", None),
        ("email", "a@b.co", "a@b.co"),
        ("email", "nope", None),
        ("phone", "98765 43210", "+919876543210"),
        ("phone", "12", None),
        ("date", "25/12/2026", "2026-12-25"),
        ("date", "2026-12-25", "2026-12-25"),
        ("date", "25 Dec 2026", "2026-12-25"),
        ("date", "tomorrow", None),
        ("text", "   ", None),
    ],
)
def test_parse_answer(answer_type, text, expected):
    assert nodes.parse_answer(answer_type, text) == expected


@pytest.mark.parametrize(
    ("save_to", "check"),
    [
        ({"kind": "contact_name"}, lambda c, s: c.name == "Asha"),
        ({"kind": "attribute", "key": "nick"}, lambda c, s: c.attributes["nick"] == "Asha"),
        ({"kind": "variable", "key": "nick"}, lambda c, s: s.variables["nick"] == "Asha"),
    ],
)
def test_ask_question_save_targets(workspace, conversation, contact, inbound, save_to, check):
    graph = chain(node("ask", "ask_question", text="Name?", save_to=save_to, answer_type="text"))
    session = run(workspace, conversation, graph)

    deliver(inbound, "Asha")

    contact.refresh_from_db()
    session.refresh_from_db()
    assert check(contact, session)
    assert session.status == Status.COMPLETED


# --- Conditions ----------------------------------------------------------------------------------


def branch(test_config: dict) -> dict:
    return {
        "nodes": [
            start(),
            node("check", "condition", **test_config),
            node("yes", "send_message", text="yes"),
            node("no", "send_message", text="no"),
        ],
        "edges": [
            edge("start", "next", "check"),
            edge("check", "yes", "yes"),
            edge("check", "no", "no"),
        ],
    }


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"test": "reply_contains", "values": ["price"]}, "yes"),
        ({"test": "reply_contains", "values": ["refund"]}, "no"),
        ({"test": "variable_equals", "variable": "attr.city", "value": "pune"}, "yes"),
        ({"test": "variable_equals", "variable": "attr.city", "value": "Delhi"}, "no"),
        ({"test": "variable_contains", "variable": "contact.name", "value": "sharma"}, "yes"),
        ({"test": "variable_empty", "variable": "attr.unknown"}, "yes"),
        ({"test": "variable_empty", "variable": "contact.email"}, "no"),
    ],
)
def test_conditions(workspace, conversation, inbound, config, expected):
    publish(workspace, branch(config), keywords=("price please",))

    deliver(inbound, "price please")

    assert texts(conversation) == [expected]


def test_has_tag_condition(workspace, conversation, contact):
    tag = TagFactory(workspace=workspace)
    contact.tags.add(tag)

    run(workspace, conversation, branch({"test": "has_tag", "tag_id": str(tag.pk)}))

    assert texts(conversation) == ["yes"]


def test_business_hours_condition(workspace, conversation):
    BusinessHoursFactory(workspace=workspace, enabled=True, schedule=[])

    run(workspace, conversation, branch({"test": "business_hours"}))

    assert texts(conversation) == ["no"]


def test_unknown_condition_fails(workspace, conversation):
    session = run(workspace, conversation, branch({"test": "moon_phase"}))

    assert session.status == Status.FAILED


# --- Contact and conversation actions ------------------------------------------------------------


def test_add_and_remove_tags(workspace, conversation, contact):
    keep, drop = TagFactory(workspace=workspace), TagFactory(workspace=workspace)
    contact.tags.add(drop)

    run(
        workspace,
        conversation,
        chain(
            node("add", "add_tags", tag_ids=[str(keep.pk)]),
            node("remove", "remove_tags", tag_ids=[str(drop.pk)]),
        ),
    )

    assert set(contact.tags.all()) == {keep}


def test_tags_of_another_workspace_are_skipped(workspace, other_workspace, conversation, contact):
    foreign = TagFactory(workspace=other_workspace)

    session = run(
        workspace, conversation, chain(node("add", "add_tags", tag_ids=[str(foreign.pk)]))
    )

    assert not contact.tags.exists()
    assert ("add", FlowStepLog.Status.SKIPPED) in steps(session)
    assert session.status == Status.COMPLETED


def test_set_contact_field(workspace, conversation, contact):
    run(
        workspace,
        conversation,
        chain(
            node("n", "set_contact_field", field="name", value="Priya S."),
            node("a", "set_contact_field", field="attribute", key="tier", value="gold"),
            node("e", "set_contact_field", field="email", value="not-an-email"),
        ),
    )

    contact.refresh_from_db()
    assert contact.name == "Priya S."
    assert contact.attributes["tier"] == "gold"
    assert contact.email == "priya@example.com"


def test_assign(workspace, conversation):
    member = MembershipFactory(workspace=workspace, role=Role.AGENT).user

    run(workspace, conversation, chain(node("a", "assign", user_id=str(member.pk))))

    conversation.refresh_from_db()
    assert conversation.assignee_id == member.pk


def test_assign_to_a_non_member_is_skipped(workspace, conversation):
    outsider = UserFactory()

    session = run(workspace, conversation, chain(node("a", "assign", user_id=str(outsider.pk))))

    conversation.refresh_from_db()
    assert conversation.assignee_id is None
    assert ("a", FlowStepLog.Status.SKIPPED) in steps(session)


def test_handover(workspace, conversation):
    member = MembershipFactory(workspace=workspace, role=Role.AGENT).user

    session = run(
        workspace,
        conversation,
        chain(node("h", "handover", text="Connecting you to a person.", user_id=str(member.pk))),
    )

    assert session.status == Status.HANDED_OVER
    assert texts(conversation) == ["Connecting you to a person."]
    conversation.refresh_from_db()
    assert conversation.assignee_id == member.pk


# --- Templates, store, waits and the end ---------------------------------------------------------


def test_send_template(workspace, conversation, template):
    params = [
        {"source": "contact_field", "value": "name"},
        {"source": "static", "value": "#{{attr.order_id}}"},
    ]
    run(
        workspace,
        conversation,
        chain(node("t", "send_template", template_id=str(template.pk), body_params=params)),
    )

    sent = flow_messages(conversation).get()
    assert sent.type == Message.Type.TEMPLATE
    assert sent.source_ref.startswith("flow:")


def test_send_template_failure_follows_failed(workspace, conversation):
    graph = {
        "nodes": [
            start(),
            node("t", "send_template", template_id=str(workspace.pk), body_params=[]),
            node("sorry", "send_message", text="Couldn't send that."),
        ],
        "edges": [edge("start", "next", "t"), edge("t", "failed", "sorry")],
    }

    session = run(workspace, conversation, graph)

    assert texts(conversation) == ["Couldn't send that."]
    assert ("t", FlowStepLog.Status.FAILED) in steps(session)
    assert session.status == Status.COMPLETED


def test_send_template_failure_without_a_failed_edge_fails(workspace, conversation):
    session = run(
        workspace,
        conversation,
        chain(node("t", "send_template", template_id=str(workspace.pk), body_params=[])),
    )

    assert session.status == Status.FAILED


def test_send_store_runs_the_commerce_hook(workspace, conversation, monkeypatch):
    calls = []

    def fake_hook(*, rule, message, conversation, config, index):
        calls.append((rule.pk, message.wamid, config))
        return {"message_id": None}

    monkeypatch.setattr(hooks, "get_commerce_action", lambda action: fake_hook)
    monkeypatch.setattr(entitlements, "has_feature", lambda ws, f: True)

    session = run(workspace, conversation, chain(node("s", "send_store", kind="shop_menu")))

    assert session.status == Status.COMPLETED
    assert calls[0][0] == f"flow:{session.flow_id}"
    assert calls[0][1].startswith(f"{session.pk.hex}:s:")


def test_send_store_without_commerce_is_skipped(workspace, conversation, monkeypatch):
    monkeypatch.setattr(entitlements, "has_feature", lambda ws, f: f != entitlements.COMMERCE)

    session = run(workspace, conversation, chain(node("s", "send_store", kind="catalog")))

    assert session.status == Status.COMPLETED
    assert ("s", FlowStepLog.Status.SKIPPED) in steps(session)


def test_wait_sets_a_timer(workspace, conversation):
    session = run(
        workspace,
        conversation,
        chain(node("w", "wait", amount=2, unit="hours"), node("m", "send_message", text="Later")),
    )

    assert session.status == Status.WAITING_TIMER
    assert session.wait_until > timezone.now() + timedelta(minutes=119)
    assert texts(conversation) == []


def test_invalid_wait_fails(workspace, conversation):
    session = run(workspace, conversation, chain(node("w", "wait", amount=0, unit="hours")))

    assert session.status == Status.FAILED


def test_end_node(workspace, conversation):
    session = run(
        workspace,
        conversation,
        chain(node("e", "end"), node("never", "send_message", text="never")),
    )

    assert session.status == Status.COMPLETED
    assert texts(conversation) == []


# --- Opt-in --------------------------------------------------------------------------------------


OPT_IN = {
    "nodes": [
        start(),
        node(
            "ask",
            "opt_in_request",
            text="Offers on WhatsApp?",
            confirmation_text="You're in!",
            decline_text="No problem.",
        ),
        node("thanks", "send_message", text="Done."),
    ],
    "edges": [
        edge("start", "next", "ask"),
        edge("ask", "yes", "thanks"),
        edge("ask", "no", "thanks"),
    ],
}


def test_opt_in_yes_records_consent(workspace, conversation, contact, inbound):
    contact.marketing_opt_in_status = Contact.OptInStatus.UNKNOWN
    contact.save()
    session = run(workspace, conversation, OPT_IN)
    yes_id = button_ids(flow_messages(conversation).get())[0]
    assert yes_id == nodes.tap_id(session, "ask", nodes.OPT_IN_YES)

    engine.handle_tap(inbound("Yes").pk, yes_id)

    contact.refresh_from_db()
    assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_IN
    assert ConsentEvent.objects.filter(
        contact=contact, source=ConsentEvent.Source.WHATSAPP_BUTTON
    ).exists()
    assert texts(conversation)[-2:] == ["You're in!", "Done."]


def test_opt_in_no_records_nothing(workspace, conversation, contact, inbound):
    run(workspace, conversation, OPT_IN)
    no_id = button_ids(flow_messages(conversation).get())[1]

    engine.handle_tap(inbound("No").pk, no_id)

    assert not ConsentEvent.objects.filter(source=ConsentEvent.Source.WHATSAPP_BUTTON).exists()
    assert texts(conversation)[-2:] == ["No problem.", "Done."]


# --- Taps ----------------------------------------------------------------------------------------


def test_parse_tap_round_trip(workspace, conversation):
    session = run(workspace, conversation, OPT_IN)

    tap = nodes.parse_tap(nodes.tap_id(session, "ask", "yes"))

    assert (tap.session_id, tap.node_id, tap.option_id) == (session.pk, "ask", "yes")


@pytest.mark.parametrize(
    "value",
    [None, "", "hello", "upc:consent:yes:x:0", "upc:flow:abc:n:o", "upc:flow:" + "a" * 32 + ":n"],
)
def test_parse_tap_rejects_other_ids(value):
    assert nodes.parse_tap(value) is None
