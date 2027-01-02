"""End to end: signed Meta webhooks for a workspace whose subscription is ``awaiting_payment``.

Incoming messages are stored and opt-outs recorded, but nothing is sent back: no welcome
automation, no chatbot flow, no shop bot, no opt-in confirmation, no offer reply. No receiver
crashes and every webhook delivery ends ``processed`` (docs/contracts/billing-paid-trial.md).
"""

import time

import pytest

from apps.automations import consent
from apps.automations.factories import AutomationRuleFactory, FlowFactory, FlowVersionFactory
from apps.automations.models import AutomationRun, Flow, FlowSession
from apps.billing import entitlements
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.contacts.models import ConsentEvent, Contact
from apps.inbox.models import Conversation, Message
from apps.offers.factories import OfferCodeFactory
from apps.offers.models import OfferClaim
from apps.webhooks.models import WebhookEvent
from common.commerce import build_reply_id

from .conftest import CUSTOMER_WA_ID, DISPLAY_PHONE_NUMBER, PHONE_NUMBER_ID, inbound_text
from .test_e2e_commerce_support import WhatsAppUser

pytest_plugins = ["tests.test_e2e_commerce_support"]
pytestmark = pytest.mark.django_db

AWAITING_PAYMENT = "awaiting_payment"
WELCOME = {"type": "send_text", "config": {"text": "Welcome to Sharma Sweets!"}}
GREETING_FLOW = {
    "nodes": [
        {
            "id": "start",
            "type": "start",
            "position": {"x": 0, "y": 0},
            "config": {"trigger": "keyword", "keywords": ["menu"], "keyword_match": "exact"},
        },
        {
            "id": "hello",
            "type": "send_message",
            "position": {"x": 0, "y": 0},
            "config": {"text": "Hello from the flow!"},
        },
    ],
    "edges": [
        {"id": "start-next-hello", "source": "start", "source_handle": "next", "target": "hello"}
    ],
}


def set_status(workspace, status: str) -> None:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status=status)
    entitlements.clear_cache(workspace)


def outbound(workspace):
    return Message.objects.filter(workspace=workspace, direction=Message.Direction.OUTBOUND)


def inbound(workspace):
    return Message.objects.filter(workspace=workspace, direction=Message.Direction.INBOUND)


def assert_all_processed() -> None:
    assert set(WebhookEvent.objects.values_list("status", flat=True)) == {
        WebhookEvent.Status.PROCESSED
    }


def publish_flow(workspace) -> Flow:
    flow = FlowFactory(workspace=workspace, draft_graph=GREETING_FLOW)
    version = FlowVersionFactory(flow=flow, number=1, graph=GREETING_FLOW)
    Flow.objects.filter(pk=flow.pk).update(
        published_version=version,
        status=Flow.Status.ACTIVE,
        trigger="keyword",
        keywords=["menu"],
        keyword_match="exact",
    )
    return flow


@pytest.fixture
def customer(deliver_meta, e2e_number):
    return WhatsAppUser(
        deliver_meta,
        wa_id=CUSTOMER_WA_ID,
        name="Priya Sharma",
        phone_number_id=PHONE_NUMBER_ID,
        display=DISPLAY_PHONE_NUMBER,
    )


def test_inbound_is_stored_but_nothing_answers(
    deliver_meta, workspace, e2e_number, fake_graph, django_capture_on_commit_callbacks
):
    welcome = AutomationRuleFactory(
        workspace=workspace, trigger="first_inbound", keywords=[], actions=[WELCOME]
    )
    AutomationRuleFactory(workspace=workspace, keywords=["price"], actions=[WELCOME])
    publish_flow(workspace)
    set_status(workspace, AWAITING_PAYMENT)
    now = int(time.time())

    deliver_meta(inbound_text("price", "wamid.GATE.1", now))
    deliver_meta(inbound_text("menu", "wamid.GATE.2", now + 1))

    conversation = Conversation.objects.get(workspace=workspace)
    assert conversation.contact.wa_id == CUSTOMER_WA_ID
    assert list(inbound(workspace).order_by("created_at").values_list("text", flat=True)) == [
        "price",
        "menu",
    ]
    assert not outbound(workspace).exists()
    assert fake_graph.sent_messages == []
    assert not FlowSession.objects.exists()
    runs = {run.rule_id: run for run in AutomationRun.objects.all()}
    assert runs[welcome.pk].status == AutomationRun.Status.SKIPPED
    assert runs[welcome.pk].detail == "Start your trial to send messages."
    assert all(run.status == AutomationRun.Status.SKIPPED for run in runs.values())
    assert_all_processed()


def test_the_same_inbound_is_answered_on_the_trial(deliver_meta, workspace, e2e_number, fake_graph):
    AutomationRuleFactory(
        workspace=workspace, trigger="first_inbound", keywords=[], actions=[WELCOME]
    )
    set_status(workspace, "trialing")

    deliver_meta(inbound_text("hello", "wamid.GATE.3", int(time.time())))

    assert [sent["text"]["body"] for sent in fake_graph.sent_messages] == [
        "Welcome to Sharma Sweets!"
    ]
    assert_all_processed()


def test_stop_is_recorded_without_a_reply(deliver_meta, workspace, e2e_number, fake_graph):
    AutomationRuleFactory(
        workspace=workspace, trigger="first_inbound", keywords=[], actions=[WELCOME]
    )
    set_status(workspace, AWAITING_PAYMENT)

    deliver_meta(inbound_text("STOP", "wamid.GATE.STOP", int(time.time())))

    contact = Contact.objects.get(workspace=workspace, wa_id=CUSTOMER_WA_ID)
    assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT
    assert ConsentEvent.objects.filter(contact=contact, action="opt_out").exists()
    assert inbound(workspace).get().text == "STOP"
    assert not outbound(workspace).exists()
    assert fake_graph.sent_messages == []
    assert_all_processed()


def test_an_opt_in_tap_is_recorded_without_a_confirmation(
    customer, workspace, e2e_number, fake_graph
):
    rule = AutomationRuleFactory(
        workspace=workspace,
        keywords=["offers"],
        actions=[
            {
                "type": "send_opt_in_request",
                "config": {"text": "Offers?", "confirmation_text": "Subscribed."},
            }
        ],
    )
    # The request went out while the workspace could still send.
    customer.says("offers")
    request = outbound(workspace).get()
    assert [sent["wamid"] for sent in fake_graph.sent_messages] == [request.wamid]
    set_status(workspace, AWAITING_PAYMENT)

    customer.taps(consent.reply_id(consent.YES, rule, 0), "Yes", on=request.wamid)

    contact = Contact.objects.get(workspace=workspace, wa_id=CUSTOMER_WA_ID)
    assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_IN
    assert ConsentEvent.objects.filter(contact=contact, action="opt_in").exists()
    assert not outbound(workspace).exclude(pk=request.pk).exists()
    assert len(fake_graph.sent_messages) == 1
    assert_all_processed()


def test_the_shop_bot_stays_quiet(buyer, workspace, store, kaju, fake_graph):
    set_status(workspace, AWAITING_PAYMENT)

    buyer.says("hi")
    buyer.taps(build_reply_id("shop", "menu"), "Menu")
    buyer.picks(build_reply_id("shop", "browse"), "Browse")

    assert inbound(workspace).count() == 3
    assert not outbound(workspace).exists()
    assert fake_graph.sent_messages == []
    assert_all_processed()


def test_an_offer_code_gets_no_reply(customer, workspace, e2e_number, fake_graph):
    OfferCodeFactory(workspace=workspace, code="DIWALI")
    set_status(workspace, AWAITING_PAYMENT)

    customer.says("DIWALI")

    assert inbound(workspace).get().text == "DIWALI"
    assert not OfferClaim.objects.exists()
    assert not outbound(workspace).exists()
    assert fake_graph.sent_messages == []
    assert_all_processed()


# --- The same setups answer once the trial is paid (so the checks above aren't vacuous) --------


def test_on_the_trial_the_flow_answers(deliver_meta, workspace, e2e_number, fake_graph):
    publish_flow(workspace)
    set_status(workspace, "trialing")

    deliver_meta(inbound_text("menu", "wamid.GATE.FLOW", int(time.time())))

    assert [sent["text"]["body"] for sent in fake_graph.sent_messages] == ["Hello from the flow!"]
    assert_all_processed()


def test_on_the_trial_the_shop_and_offers_answer(buyer, workspace, store, kaju, fake_graph):
    OfferCodeFactory(workspace=workspace, code="DIWALI")
    set_status(workspace, "trialing")

    buyer.says("hi")
    buyer.says("DIWALI")

    assert outbound(workspace).filter(source=Message.Source.COMMERCE).count() == 2
    assert OfferClaim.objects.count() == 1
    assert len(fake_graph.sent_messages) == 2
    assert_all_processed()
