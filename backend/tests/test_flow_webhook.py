"""End to end: signed Meta webhooks drive the demo "Lead capture" chatbot flow."""

import time

import pytest

from apps.automations.demo import seed_lead_flow
from apps.automations.factories import AutomationRuleFactory
from apps.automations.models import AutomationRun, FlowSession
from apps.contacts.models import Contact
from apps.inbox.models import Conversation, Message

from .conftest import CUSTOMER_WA_ID, inbound_text, messages_payload

pytestmark = pytest.mark.django_db


def button_tap(reply_id: str, title: str, wamid: str, timestamp: int) -> dict:
    return messages_payload(
        contacts=[{"profile": {"name": "Priya Sharma"}, "wa_id": CUSTOMER_WA_ID}],
        messages=[
            {
                "from": CUSTOMER_WA_ID,
                "id": wamid,
                "timestamp": str(timestamp),
                "type": "interactive",
                "interactive": {
                    "type": "button_reply",
                    "button_reply": {"id": reply_id, "title": title},
                },
            }
        ],
    )


def bodies(fake_graph) -> list[str]:
    result = []
    for sent in fake_graph.sent_messages:
        if sent.get("type") == "interactive":
            result.append(sent["interactive"]["body"]["text"])
        else:
            result.append(sent["text"]["body"])
    return result


def test_lead_capture_flow_over_webhooks(deliver_meta, workspace, e2e_number, fake_graph):
    flow = seed_lead_flow(workspace)
    AutomationRuleFactory(workspace=workspace, keywords=["lead", "pune"])  # never runs
    now = int(time.time())

    deliver_meta(inbound_text("lead", "wamid.FLOW.1", now))
    deliver_meta(inbound_text("Asha Rao", "wamid.FLOW.2", now + 1))
    deliver_meta(inbound_text("Pune", "wamid.FLOW.3", now + 2))

    session = FlowSession.objects.get()
    assert session.status == FlowSession.Status.WAITING_REPLY
    assert session.current_node == "interest"
    menu = fake_graph.sent_messages[-1]
    buttons = menu["interactive"]["action"]["buttons"]
    pricing = next(b["reply"] for b in buttons if b["reply"]["title"] == "Pricing")
    assert pricing["id"] == f"upc:flow:{session.pk.hex}:interest:pricing"

    tap = button_tap(pricing["id"], "Pricing", "wamid.FLOW.4", now + 3)
    deliver_meta(tap)
    deliver_meta(tap)  # Meta retries the delivery

    session.refresh_from_db()
    assert session.status == FlowSession.Status.COMPLETED
    contact = Contact.objects.get(workspace=workspace, wa_id=CUSTOMER_WA_ID)
    assert contact.name == "Asha Rao"
    assert contact.attributes["city"] == "Pune"
    assert contact.attributes["interest"] == "Pricing"
    assert Conversation.objects.get(workspace=workspace).assignee_id is not None
    assert bodies(fake_graph) == [
        "Hi! What's your name?",
        "Thanks Asha Rao! Which city are you in?",
        "What are you interested in?",
        "Thanks Asha Rao! Someone from our team will message you soon.",
    ]
    assert not AutomationRun.objects.exists()
    assert set(
        Message.objects.filter(source=Message.Source.AUTOMATION).values_list(
            "source_ref", flat=True
        )
    ) == {f"flow:{flow.pk}"}


def test_redelivered_start_keyword_starts_one_session(
    deliver_meta, workspace, e2e_number, fake_graph
):
    seed_lead_flow(workspace)
    now = int(time.time())
    payload = inbound_text("LEAD", "wamid.FLOW.START", now)

    deliver_meta(payload)
    deliver_meta(payload)
    deliver_meta(inbound_text("LEAD", "wamid.FLOW.START", now, entry_time=now + 1))

    assert FlowSession.objects.count() == 1
    assert bodies(fake_graph) == ["Hi! What's your name?"]
