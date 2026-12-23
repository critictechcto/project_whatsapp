"""Automations, opt-in replies and chatbot flows while the subscription is ``awaiting_payment``:
nothing is sent, nothing crashes, and the parts that don't send keep working."""

import pytest

from apps.automations import consent
from apps.automations.engine import process_inbound
from apps.automations.factories import AutomationRuleFactory
from apps.automations.models import AutomationRun, FlowSession
from apps.billing import entitlements
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.contacts.factories import TagFactory
from apps.contacts.models import ConsentEvent, Contact
from apps.inbox.models import Message

from .test_flow_engine import BUTTONS, GREETING, deliver, publish, session_of

pytestmark = pytest.mark.django_db

AWAITING_PAYMENT = "awaiting_payment"
WELCOME = {"type": "send_text", "config": {"text": "Welcome!"}}
OPT_IN = {
    "type": "send_opt_in_request",
    "config": {
        "text": "Want offers on WhatsApp?",
        "yes_label": "Yes please",
        "no_label": "Not now",
        "confirmation_text": "Done, you're subscribed.",
        "decline_text": "No problem.",
    },
}


def set_status(workspace, status: str) -> None:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status=status)
    entitlements.clear_cache(workspace)


def outbound(conversation):
    return Message.objects.filter(conversation=conversation, direction=Message.Direction.OUTBOUND)


@pytest.mark.parametrize("trigger", ["first_inbound", "new_contact"])
def test_a_rule_that_sends_is_skipped(workspace, conversation, inbound, fake_graph, trigger):
    rule = AutomationRuleFactory(
        workspace=workspace, trigger=trigger, keywords=[], actions=[WELCOME]
    )
    set_status(workspace, AWAITING_PAYMENT)
    message = inbound("Hi")

    runs = process_inbound(message.pk, is_first_inbound=True, contact_created=True)

    [run] = runs
    assert (run.rule, run.status) == (rule, AutomationRun.Status.SKIPPED)
    assert run.detail == "Start your trial to send messages."
    assert run.action_results == []
    assert not outbound(conversation).exists()
    assert fake_graph.calls_to("send_message") == []
    rule.refresh_from_db()
    assert rule.run_count == 0


def test_a_skipped_welcome_runs_once_the_trial_starts(workspace, conversation, inbound, fake_graph):
    """Skipped runs don't count toward the cooldown: the first message after paying is answered."""
    AutomationRuleFactory(
        workspace=workspace, keywords=["hi"], actions=[WELCOME], cooldown_minutes=60
    )
    set_status(workspace, AWAITING_PAYMENT)
    process_inbound(inbound("hi").pk)
    set_status(workspace, "trialing")

    [run] = process_inbound(inbound("hi").pk)

    assert run.status == AutomationRun.Status.SUCCEEDED
    assert list(outbound(conversation).values_list("text", flat=True)) == ["Welcome!"]


def test_a_rule_without_sends_still_runs(workspace, conversation, inbound, fake_graph):
    vip = TagFactory(workspace=workspace)
    AutomationRuleFactory(
        workspace=workspace,
        trigger="first_inbound",
        keywords=[],
        actions=[{"type": "add_tags", "config": {"tag_ids": [str(vip.pk)]}}],
    )
    set_status(workspace, AWAITING_PAYMENT)

    [run] = process_inbound(inbound("Hi").pk, is_first_inbound=True)

    assert run.status == AutomationRun.Status.SUCCEEDED
    assert list(conversation.contact.tags.all()) == [vip]
    assert not outbound(conversation).exists()


def test_keyword_rules_are_skipped_for_the_plan(workspace, conversation, inbound, fake_graph):
    AutomationRuleFactory(workspace=workspace, keywords=["price"], actions=[WELCOME])
    set_status(workspace, AWAITING_PAYMENT)

    [run] = process_inbound(inbound("price").pk)

    assert run.status == AutomationRun.Status.SKIPPED
    assert "not included" in run.detail
    assert not outbound(conversation).exists()


@pytest.mark.parametrize("status", ["trialing", "active", "halted", "cancelled", "expired"])
def test_welcome_rules_send_in_every_other_status(
    workspace, conversation, inbound, fake_graph, status
):
    """Pins today's behaviour: only awaiting_payment stops non-keyword rules from sending."""
    AutomationRuleFactory(
        workspace=workspace, trigger="first_inbound", keywords=[], actions=[WELCOME]
    )
    set_status(workspace, status)

    [run] = process_inbound(inbound("Hi").pk, is_first_inbound=True)

    assert run.status == AutomationRun.Status.SUCCEEDED
    assert list(outbound(conversation).values_list("text", flat=True)) == ["Welcome!"]


# --- Opt-in button replies ----------------------------------------------------------------------


@pytest.mark.parametrize("answer", [consent.YES, consent.NO])
def test_an_opt_in_tap_is_recorded_and_the_reply_skipped_quietly(
    workspace, conversation, contact, inbound, fake_graph, answer
):
    rule = AutomationRuleFactory(workspace=workspace, keywords=["offers"], actions=[OPT_IN])
    Contact.objects.filter(pk=contact.pk).update(
        marketing_opt_in_status=Contact.OptInStatus.UNKNOWN
    )
    set_status(workspace, AWAITING_PAYMENT)
    message = inbound("Yes please", type=Message.Type.INTERACTIVE)

    assert consent.handle_reply(message.pk, consent.reply_id(answer, rule, 0)) == answer

    contact.refresh_from_db()
    if answer == consent.YES:
        assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_IN
        assert ConsentEvent.objects.filter(contact=contact, action="opt_in").exists()
    assert not outbound(conversation).exists()
    assert fake_graph.calls_to("send_message") == []


# --- Chatbot flows (the plan feature is off) ----------------------------------------------------


def test_no_flow_starts(workspace, conversation, inbound, fake_graph):
    publish(workspace, GREETING)
    set_status(workspace, AWAITING_PAYMENT)

    deliver(inbound, "hi")

    assert not FlowSession.objects.exists()
    assert not outbound(conversation).exists()


def test_a_live_session_ends_without_sending(workspace, conversation, inbound, fake_graph):
    publish(workspace, BUTTONS)
    deliver(inbound, "hi")
    sent_before = outbound(conversation).count()
    set_status(workspace, AWAITING_PAYMENT)

    deliver(inbound, "sales")

    assert session_of(conversation).status == FlowSession.Status.EXPIRED
    assert outbound(conversation).count() == sent_before
