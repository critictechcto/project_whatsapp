"""The ``send_opt_in_request`` action, its config validation and the customer's tap."""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.automations import consent
from apps.automations.engine import process_inbound
from apps.automations.factories import AutomationRuleFactory
from apps.automations.serializers import AutomationActionSerializer
from apps.contacts.factories import ContactFactory
from apps.contacts.models import ConsentEvent, Contact
from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.inbox.models import Message

pytestmark = pytest.mark.django_db

REQUEST = {
    "type": "send_opt_in_request",
    "config": {
        "text": "Want offers on WhatsApp?",
        "yes_label": "Yes please",
        "no_label": "Not now",
        "confirmation_text": "Done, you're subscribed.",
        "decline_text": "No problem.",
    },
}


@pytest.fixture
def rule(workspace):
    return AutomationRuleFactory(workspace=workspace, keywords=["offers"], actions=[REQUEST])


@pytest.fixture
def unknown_contact(contact):
    contact.marketing_opt_in_status = Contact.OptInStatus.UNKNOWN
    contact.save(update_fields=["marketing_opt_in_status"])
    return contact


def automation_texts(conversation) -> list[str]:
    return list(
        Message.objects.filter(
            conversation=conversation, source=Message.Source.AUTOMATION, type=Message.Type.TEXT
        )
        .order_by("created_at")
        .values_list("text", flat=True)
    )


# --- The action ---------------------------------------------------------------------------------


def test_action_sends_two_opt_in_buttons(rule, conversation, inbound):
    process_inbound(inbound("offers").pk)

    sent = Message.objects.get(conversation=conversation, source=Message.Source.AUTOMATION)
    assert sent.type == Message.Type.INTERACTIVE
    interactive = sent.payload["interactive"]
    assert interactive["body"] == {"text": "Want offers on WhatsApp?"}
    assert [button["reply"] for button in interactive["action"]["buttons"]] == [
        {"id": f"upc:consent:yes:{rule.pk}:0", "title": "Yes please"},
        {"id": f"upc:consent:no:{rule.pk}:0", "title": "Not now"},
    ]


def test_action_fails_outside_the_service_window(rule, conversation, inbound):
    message = inbound("offers")
    conversation.service_window_expires_at = timezone.now() - timedelta(minutes=1)
    conversation.save(update_fields=["service_window_expires_at"])

    run = process_inbound(message.pk)[0]

    assert run.status == "failed"
    assert run.action_results[0]["code"] == "outside_service_window"


# --- Config validation --------------------------------------------------------------------------


def clean(workspace, config: dict):
    serializer = AutomationActionSerializer(
        data={"type": "send_opt_in_request", "config": config}, context={"workspace": workspace}
    )
    valid = serializer.is_valid()
    return valid, serializer.validated_data if valid else serializer.errors


def test_config_defaults_the_button_labels(workspace):
    valid, data = clean(workspace, {"text": "  Offers?  "})

    assert valid
    assert data["config"] == {
        "text": "Offers?",
        "yes_label": consent.DEFAULT_YES_LABEL,
        "no_label": consent.DEFAULT_NO_LABEL,
        "confirmation_text": "",
        "decline_text": "",
    }


@pytest.mark.parametrize(
    ("config", "field"),
    [
        ({}, "text"),
        ({"text": " "}, "text"),
        ({"text": "x" * 1025}, "text"),
        ({"text": "Offers?", "yes_label": "y" * 21}, "yes_label"),
        ({"text": "Offers?", "yes_label": "Yes", "no_label": "yes"}, "no_label"),
    ],
)
def test_config_rejects_invalid_values(workspace, config, field):
    valid, errors = clean(workspace, config)

    assert not valid
    assert field in str(errors)


# --- The tap ------------------------------------------------------------------------------------


def test_yes_records_the_opt_in_and_confirms(rule, conversation, unknown_contact, opt_in_tap):
    message, reply_id, request = opt_in_tap(rule, consent.YES)

    assert consent.handle_reply(message.pk, reply_id) == consent.YES
    assert consent.handle_reply(message.pk, reply_id) == consent.YES  # redelivered

    unknown_contact.refresh_from_db()
    assert unknown_contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_IN
    event = ConsentEvent.objects.get(contact=unknown_contact)
    assert (event.action, event.source, event.wamid) == ("opt_in", "whatsapp_button", message.wamid)
    assert event.evidence == (
        "Tapped 'Yes please' on an opt-in request sent on WhatsApp "
        f"(request message {request.pk}, automation rule {rule.pk})."
    )
    assert automation_texts(conversation) == ["Done, you're subscribed."]


def test_no_changes_nothing_and_sends_the_decline_text(
    rule, conversation, unknown_contact, opt_in_tap
):
    message, reply_id, _ = opt_in_tap(rule, consent.NO, "Not now")

    assert consent.handle_reply(message.pk, reply_id) == consent.NO

    unknown_contact.refresh_from_db()
    assert unknown_contact.marketing_opt_in_status == Contact.OptInStatus.UNKNOWN
    assert not ConsentEvent.objects.exists()
    assert automation_texts(conversation) == ["No problem."]


def test_no_without_decline_text_sends_nothing(workspace, conversation, opt_in_tap):
    rule = AutomationRuleFactory(
        workspace=workspace,
        actions=[{**REQUEST, "config": {**REQUEST["config"], "decline_text": ""}}],
    )
    message, reply_id, _ = opt_in_tap(rule, consent.NO, "Not now")

    consent.handle_reply(message.pk, reply_id)

    assert automation_texts(conversation) == []


def test_a_deleted_rule_still_records_the_opt_in(rule, conversation, unknown_contact, opt_in_tap):
    message, reply_id, _ = opt_in_tap(rule, consent.YES)
    rule.delete()

    assert consent.handle_reply(message.pk, reply_id) == consent.YES

    unknown_contact.refresh_from_db()
    assert unknown_contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_IN
    assert automation_texts(conversation) == [consent.DEFAULT_CONFIRMATION]


def test_an_edited_rule_still_records_the_opt_in(rule, conversation, unknown_contact, opt_in_tap):
    message, reply_id, _ = opt_in_tap(rule, consent.YES)
    rule.actions = [{"type": "send_text", "config": {"text": "Hello"}}]
    rule.save(update_fields=["actions"])

    assert consent.handle_reply(message.pk, reply_id) == consent.YES

    unknown_contact.refresh_from_db()
    assert unknown_contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_IN
    assert automation_texts(conversation) == [consent.DEFAULT_CONFIRMATION]


# --- Taps that don't answer an opt-in request UpChatz sent ---------------------------------------


def assert_nothing_recorded(conversation, contact) -> None:
    contact.refresh_from_db()
    assert contact.marketing_opt_in_status == Contact.OptInStatus.UNKNOWN
    assert not ConsentEvent.objects.exists()
    assert automation_texts(conversation) == []


@pytest.mark.parametrize("answer", [consent.YES, consent.NO])
def test_a_tap_without_reply_context_records_nothing(
    rule, conversation, unknown_contact, opt_in_tap, answer
):
    message, reply_id, _ = opt_in_tap(rule, answer, request=None)

    assert consent.handle_reply(message.pk, reply_id) is None

    assert_nothing_recorded(conversation, unknown_contact)


def test_a_tap_on_a_template_quick_reply_records_nothing(
    rule, conversation, unknown_contact, opt_in_tap
):
    # A template message whose quick reply carried an opt-in id (sent before the prefix check).
    template_message = MessageFactory(
        conversation=conversation,
        type=Message.Type.TEMPLATE,
        source=Message.Source.INBOX,
        payload={
            "type": "template",
            "template": {
                "components": [
                    {
                        "type": "button",
                        "sub_type": "quick_reply",
                        "index": "0",
                        "parameters": [
                            {"type": "payload", "payload": consent.reply_id(consent.YES, rule, 0)}
                        ],
                    }
                ]
            },
        },
    )
    message, reply_id, _ = opt_in_tap(rule, consent.YES, request=template_message)

    assert consent.handle_reply(message.pk, reply_id) is None

    assert_nothing_recorded(conversation, unknown_contact)


def test_a_tap_naming_a_rule_that_sent_nothing_records_nothing(
    workspace, rule, conversation, unknown_contact, opt_in_tap
):
    # The message it replied to is a real opt-in request, but from another rule.
    other_rule = AutomationRuleFactory(workspace=workspace, actions=[REQUEST])
    _, _, request = opt_in_tap(other_rule, consent.YES)
    message, reply_id, _ = opt_in_tap(rule, consent.YES, request=request)

    assert consent.handle_reply(message.pk, reply_id) is None

    assert_nothing_recorded(conversation, unknown_contact)


def test_an_interactive_message_not_from_the_action_records_nothing(
    rule, conversation, unknown_contact, opt_in_tap
):
    _, _, request = opt_in_tap(rule, consent.YES)
    Message.objects.filter(pk=request.pk).update(source=Message.Source.COMMERCE)
    message, reply_id, _ = opt_in_tap(rule, consent.YES, request=request)

    assert consent.handle_reply(message.pk, reply_id) is None

    assert_nothing_recorded(conversation, unknown_contact)


def test_a_tap_from_another_contact_records_nothing(
    workspace, rule, conversation, number, unknown_contact, opt_in_tap
):
    # The request went to someone else; this contact replies to it.
    someone = ConversationFactory(
        workspace=workspace,
        contact=ContactFactory(workspace=workspace),
        phone_number=number,
        window_open=True,
    )
    _, _, request = opt_in_tap(rule, consent.YES, into=someone)
    message, reply_id, _ = opt_in_tap(rule, consent.YES, request=request)

    assert consent.handle_reply(message.pk, reply_id) is None

    assert_nothing_recorded(conversation, unknown_contact)


def test_a_tap_on_another_workspaces_request_records_nothing(
    rule, conversation, unknown_contact, opt_in_tap, other_workspace
):
    elsewhere = ConversationFactory(workspace=other_workspace, window_open=True)
    other_rule = AutomationRuleFactory(workspace=other_workspace, actions=[REQUEST])
    _, _, request = opt_in_tap(other_rule, consent.YES, into=elsewhere)
    message, reply_id, _ = opt_in_tap(rule, consent.YES, request=request)

    assert consent.handle_reply(message.pk, reply_id) is None

    assert_nothing_recorded(conversation, unknown_contact)
    assert elsewhere.contact.consent_events.count() == 0


@pytest.mark.parametrize(
    "reply_id",
    [
        None,
        "upc:shop:menu",
        "upc:consent:maybe:00000000-0000-0000-0000-000000000000:0",
        "upc:consent:yes:not-a-uuid:0",
        f"upc:consent:yes:{uuid.uuid4()}",
    ],
)
def test_other_ids_are_ignored(reply_id):
    assert consent.parse(reply_id) is None
