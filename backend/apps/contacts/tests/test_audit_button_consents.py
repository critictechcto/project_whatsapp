"""``manage.py audit_button_consents``: a read-only check that past WhatsApp-button opt-ins answer
an opt-in request UpChatz sent."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.contacts import consent_audit
from apps.contacts import services as contact_services
from apps.contacts.factories import ContactFactory
from apps.contacts.models import ConsentEvent, Contact
from apps.inbox import interactive
from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.inbox.models import Message

pytestmark = pytest.mark.django_db

YES = "upc:consent:yes:0123456789abcdef0123456789abcdef:0"


def conversation_in(workspace):
    contact = ContactFactory(
        workspace=workspace, marketing_opt_in_status=Contact.OptInStatus.UNKNOWN
    )
    return ConversationFactory(workspace=workspace, contact=contact)


def opt_in_request(conversation) -> Message:
    content = interactive.reply_buttons("Offers?", [(YES, "Yes"), ("upc:consent:no:x:0", "No")])
    return MessageFactory(
        conversation=conversation,
        type=Message.Type.INTERACTIVE,
        source=Message.Source.AUTOMATION,
        payload={"type": "interactive", "interactive": dict(content.interactive)},
    )


def template_message(conversation) -> Message:
    return MessageFactory(
        conversation=conversation,
        type=Message.Type.TEMPLATE,
        payload={
            "type": "template",
            "template": {
                "components": [
                    {
                        "type": "button",
                        "sub_type": "quick_reply",
                        "index": "0",
                        "parameters": [{"type": "payload", "payload": YES}],
                    }
                ]
            },
        },
    )


def tapped(conversation, replied_to: Message | None, *, template_button=False) -> ConsentEvent:
    """A tap on ``replied_to`` and the opt-in it recorded."""
    payload = (
        {"type": "button", "button": {"payload": YES, "text": "Yes"}}
        if template_button
        else {
            "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": YES, "title": "Yes"}},
        }
    )
    tap = MessageFactory(
        conversation=conversation,
        inbound=True,
        type=Message.Type.BUTTON if template_button else Message.Type.INTERACTIVE,
        text="Yes",
        reply_to_wamid=replied_to.wamid if replied_to is not None else "",
        payload=payload,
    )
    return recorded(conversation, tap.wamid)


def recorded(conversation, wamid: str) -> ConsentEvent:
    event = contact_services.record_opt_in(
        conversation.contact, source=ConsentEvent.Source.WHATSAPP_BUTTON, wamid=wamid
    )
    assert event is not None
    return event


@pytest.fixture
def events(workspace, other_workspace):
    here = [conversation_in(workspace) for _ in range(5)]
    someone_else = conversation_in(workspace)
    there = conversation_in(other_workspace)
    return {
        "matched": tapped(here[0], opt_in_request(here[0])),
        "template": tapped(here[1], template_message(here[1]), template_button=True),
        "no_context": tapped(here[2], None),
        "no_tap": recorded(here[3], "wamid.NOT-STORED"),
        "other_contact": tapped(here[4], opt_in_request(someone_else)),
        "other_workspace": tapped(there, None),
    }


def test_each_event_is_classified(workspace, other_workspace, events):
    results = consent_audit.audit_button_consents()

    mine = results[str(workspace.pk)]
    assert mine.total == 5
    assert dict(mine.counts) == {
        consent_audit.MATCHED: 1,
        consent_audit.NOT_AN_OPT_IN_REQUEST: 2,
        consent_audit.NO_REPLY_CONTEXT: 1,
        consent_audit.TAP_NOT_FOUND: 1,
    }
    assert sorted(mine.unmatched[consent_audit.NOT_AN_OPT_IN_REQUEST]) == sorted(
        [str(events["template"].pk), str(events["other_contact"].pk)]
    )
    assert mine.unmatched[consent_audit.NO_REPLY_CONTEXT] == [str(events["no_context"].pk)]
    assert mine.unmatched[consent_audit.TAP_NOT_FOUND] == [str(events["no_tap"].pk)]
    assert consent_audit.MATCHED not in mine.unmatched
    theirs = results[str(other_workspace.pk)]
    assert dict(theirs.counts) == {consent_audit.NO_REPLY_CONTEXT: 1}


def test_other_sources_and_opt_outs_are_not_checked(workspace):
    conversation = conversation_in(workspace)
    contact_services.record_opt_in(conversation.contact, source=ConsentEvent.Source.MANUAL)
    contact_services.record_opt_out(
        conversation.contact, source=ConsentEvent.Source.WHATSAPP_BUTTON, wamid="wamid.OUT"
    )

    assert consent_audit.audit_button_consents() == {}


def test_one_workspace_only(workspace, other_workspace, events):
    results = consent_audit.audit_button_consents(other_workspace.pk)

    assert list(results) == [str(other_workspace.pk)]


def snapshot():
    return (
        list(ConsentEvent.objects.order_by("pk").values()),
        list(Contact.objects.order_by("pk").values()),
        list(Message.objects.order_by("pk").values_list("pk", "reply_to_wamid", "payload")),
    )


def test_the_command_prints_ids_only_and_changes_nothing(workspace, events):
    before = snapshot()
    out = StringIO()

    with CaptureQueriesContext(connection) as queries:
        call_command("audit_button_consents", stdout=out)

    assert snapshot() == before
    writes = [
        query["sql"]
        for query in queries.captured_queries
        if query["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
    assert writes == []
    output = out.getvalue()
    assert "Button opt-ins checked: 6 in 2 workspace(s); 5 without a matching opt-in request." in (
        output
    )
    for key in ("template", "no_context", "no_tap", "other_contact"):
        assert str(events[key].pk) in output
    assert str(events["matched"].pk) not in output
    for contact in Contact.objects.all():
        assert contact.name not in output
        assert contact.phone_e164 not in output


def test_the_command_takes_one_workspace(workspace, other_workspace, events):
    out = StringIO()

    call_command("audit_button_consents", "--workspace", str(workspace.pk), stdout=out)

    assert f"Workspace {workspace.pk}: 5" in out.getvalue()
    assert str(other_workspace.pk) not in out.getvalue()


def test_the_command_refuses_a_bad_workspace_id():
    with pytest.raises(CommandError):
        call_command("audit_button_consents", "--workspace", "not-an-id", stdout=StringIO())
