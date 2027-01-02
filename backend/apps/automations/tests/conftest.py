import pytest

from apps.contacts.factories import ContactFactory
from apps.contacts.models import Contact
from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.inbox.models import Message
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.whatsapp.factories import PhoneNumberFactory


@pytest.fixture
def opt_in_tap(conversation):
    """``opt_in_tap(rule, answer)`` stores the opt-in request action 0 of ``rule`` sent in
    ``conversation`` and the customer's tap on its ``answer`` button. Returns
    ``(tap message, reply id, request message)``. ``request=`` taps an existing message instead
    (or None for a tap without reply context)."""
    from apps.automations import consent

    missing = object()

    def make(rule, answer, title="Yes please", *, index=0, request=missing, into=None):
        target = into or conversation
        reply_id = consent.reply_id(answer, rule, index)
        if request is missing:
            content = consent.request_content(rule, index, consent._action_config(rule, index))
            request = MessageFactory(
                conversation=target,
                type=Message.Type.INTERACTIVE,
                text=content.summary,
                source=Message.Source.AUTOMATION,
                source_ref=str(rule.pk),
                payload={"type": "interactive", "interactive": dict(content.interactive)},
            )
        tap = MessageFactory(
            conversation=target,
            inbound=True,
            type=Message.Type.INTERACTIVE,
            text=title,
            reply_to_wamid=request.wamid if request is not None else "",
            payload={
                "type": "interactive",
                "interactive": {
                    "type": "button_reply",
                    "button_reply": {"id": reply_id, "title": title},
                },
            },
        )
        return tap, reply_id, request

    return make


@pytest.fixture
def number(workspace):
    """The workspace's default, registered number on a connected WABA."""
    return PhoneNumberFactory(workspace=workspace, waba__workspace=workspace, is_default=True)


@pytest.fixture
def contact(workspace):
    return ContactFactory(
        workspace=workspace,
        name="Priya Sharma",
        email="priya@example.com",
        attributes={"city": "Pune", "order_id": 1042},
        marketing_opt_in_status=Contact.OptInStatus.OPTED_IN,
    )


@pytest.fixture
def conversation(contact, number):
    """Conversation with an open service window."""
    return ConversationFactory(
        workspace=contact.workspace, contact=contact, phone_number=number, window_open=True
    )


@pytest.fixture
def template(number):
    """Approved UTILITY template: ``Hi {{1}}, your order {{2}} has shipped.``"""
    return MessageTemplateFactory(waba=number.waba, status=MessageTemplate.Status.APPROVED)


@pytest.fixture
def inbound(conversation):
    """``inbound("PRICE")`` stores a received customer message in ``conversation``."""

    def make(text: str = "Hi", **kwargs):
        return MessageFactory(conversation=conversation, inbound=True, text=text, **kwargs)

    return make


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """``with commit():`` runs on_commit callbacks (events, task dispatch) when the block exits."""
    return lambda: django_capture_on_commit_callbacks(execute=True)
