"""Reserved reply ids (``upc:``) can only come from UpChatz's own messages: the template builder,
the inbox send API and the reply lookup that confirms a tap answers a message UpChatz sent."""

import pytest

from apps.contacts.factories import ContactFactory
from apps.inbox import interactive, sending
from apps.inbox import services as inbox_services
from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.inbox.models import Message
from apps.message_templates import services as template_services
from apps.message_templates.factories import MessageTemplateFactory, standard_components
from apps.message_templates.models import MessageTemplate
from common.commerce import is_reserved_reply_id
from common.roles import Role

pytestmark = pytest.mark.django_db

RESERVED = "upc:consent:yes:0123456789abcdef0123456789abcdef:0"


@pytest.fixture
def quick_reply_template(number):
    components = standard_components("Hi {{1}}, your order {{2}} has shipped.")
    components.append(
        {
            "type": "BUTTONS",
            "buttons": [
                {"type": "QUICK_REPLY", "text": "Track"},
                {"type": "URL", "text": "Open", "url": "https://shop.example/{{1}}"},
            ],
        }
    )
    return MessageTemplateFactory(
        waba=number.waba, status=MessageTemplate.Status.APPROVED, components=components
    )


@pytest.mark.parametrize(
    ("value", "reserved"),
    [
        ("upc:shop:menu", True),
        ("UPC:shop:menu", True),
        ("  upc:consent:yes:x:0", True),
        ("Upc:anything", True),
        ("upc", False),
        ("upcoming", False),
        ("track-order", False),
        ("", False),
        (None, False),
        (3, False),
    ],
)
def test_is_reserved_reply_id(value, reserved):
    assert is_reserved_reply_id(value) is reserved


# --- The template builder -----------------------------------------------------------------------


@pytest.mark.parametrize("payload", [RESERVED, "UPC:shop:menu", " upc:ord:attend:1 "])
def test_builder_refuses_a_reserved_quick_reply_payload(quick_reply_template, payload):
    with pytest.raises(template_services.ReservedReplyId) as exc_info:
        template_services.build_send_components(
            quick_reply_template,
            body_params=["Asha", "UC-1"],
            button_params={0: payload, 1: "UC-1"},
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["button_params"] == [
        "Button 0: Button replies starting with 'upc:' are reserved for UpChatz."
    ]


def test_builder_allows_a_reserved_payload_with_the_trusted_flag(quick_reply_template):
    template_object = template_services.build_send_components(
        quick_reply_template,
        body_params=["Asha", "UC-1"],
        button_params={0: RESERVED, 1: "UC-1"},
        allow_reserved_reply_ids=True,
    )

    [button] = [c for c in template_object["components"] if c.get("sub_type") == "quick_reply"]
    assert button["parameters"] == [{"type": "payload", "payload": RESERVED}]


def test_builder_keeps_other_payloads_and_url_suffixes(quick_reply_template):
    template_object = template_services.build_send_components(
        quick_reply_template,
        body_params=["Asha", "UC-1"],
        button_params={0: "track-order", 1: "upc:not-a-reply"},
    )

    buttons = [c for c in template_object["components"] if c["type"] == "button"]
    assert [b["parameters"][0] for b in buttons] == [
        {"type": "payload", "payload": "track-order"},
        {"type": "text", "text": "upc:not-a-reply"},
    ]


# --- Sending ------------------------------------------------------------------------------------


def test_send_message_refuses_a_reserved_payload(
    workspace, contact, conversation, quick_reply_template, fake_graph
):
    content = sending.TemplateContent(
        quick_reply_template, body_params=("Asha", "UC-1"), button_params={0: RESERVED, 1: "x"}
    )

    with pytest.raises(template_services.ReservedReplyId):
        sending.send_message(
            workspace=workspace, contact=contact, content=content, source=Message.Source.INBOX
        )

    assert not Message.objects.filter(direction=Message.Direction.OUTBOUND).exists()
    assert fake_graph.sent_messages == []


def test_send_message_passes_the_trusted_flag(
    workspace, contact, conversation, quick_reply_template, fake_graph, commit
):
    content = sending.TemplateContent(
        quick_reply_template,
        body_params=("Asha", "UC-1"),
        button_params={0: RESERVED, 1: "x"},
        allow_reserved_reply_ids=True,
    )

    with commit():
        message = sending.send_message(
            workspace=workspace, contact=contact, content=content, source=Message.Source.INBOX
        )

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    [sent] = fake_graph.sent_messages
    quick_reply = next(
        c for c in sent["template"]["components"] if c.get("sub_type") == "quick_reply"
    )
    assert quick_reply["parameters"] == [{"type": "payload", "payload": RESERVED}]


def test_interactive_messages_keep_their_reserved_ids(
    workspace, contact, conversation, fake_graph, commit
):
    # Interactive content is built by UpChatz only and never goes through the template builder.
    content = interactive.reply_buttons("Want offers?", [(RESERVED, "Yes")])

    with commit():
        sending.send_message(
            workspace=workspace, contact=contact, content=content, source=Message.Source.AUTOMATION
        )

    [sent] = fake_graph.sent_messages
    assert sent["interactive"]["action"]["buttons"][0]["reply"]["id"] == RESERVED


# --- The inbox send API -------------------------------------------------------------------------


@pytest.mark.parametrize("payload", [RESERVED, "UPC:shop:menu", "  upc:shop:add:x:1"])
def test_inbox_send_refuses_a_reserved_button_value(
    auth_client, conversation, quick_reply_template, fake_graph, payload
):
    response = auth_client(Role.AGENT).post(
        f"/api/v1/inbox/conversations/{conversation.pk}/messages/",
        {
            "type": "template",
            "template_id": str(quick_reply_template.pk),
            "body_params": ["Asha", "UC-1"],
            "button_params": {"0": payload, "1": "UC-1"},
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    assert response.json()["error"]["details"]["button_params"] == [
        "Button replies starting with 'upc:' are reserved for UpChatz."
    ]
    assert not Message.objects.filter(direction=Message.Direction.OUTBOUND).exists()
    assert fake_graph.sent_messages == []


def test_inbox_send_keeps_other_button_values(
    auth_client, conversation, quick_reply_template, fake_graph
):
    response = auth_client(Role.AGENT).post(
        f"/api/v1/inbox/conversations/{conversation.pk}/messages/",
        {
            "type": "template",
            "template_id": str(quick_reply_template.pk),
            "body_params": ["Asha", "UC-1"],
            "button_params": {"0": "track-order", "1": "UC-1"},
        },
        format="json",
    )

    assert response.status_code == 201, response.content


# --- Which message a tap answers ----------------------------------------------------------------


def sent_buttons(conversation, reply_id: str = RESERVED, **kwargs) -> Message:
    content = interactive.reply_buttons("Want offers?", [(reply_id, "Yes"), ("upc:x:no", "No")])
    return MessageFactory(
        conversation=conversation,
        type=Message.Type.INTERACTIVE,
        source=Message.Source.AUTOMATION,
        payload={"type": "interactive", "interactive": dict(content.interactive)},
        **kwargs,
    )


def tap_on(conversation, replied_to: Message | None, reply_id: str = RESERVED) -> Message:
    return MessageFactory(
        conversation=conversation,
        inbound=True,
        type=Message.Type.INTERACTIVE,
        text="Yes",
        reply_to_wamid=replied_to.wamid if replied_to is not None else "",
        payload={
            "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": reply_id}},
        },
    )


def test_a_tap_on_our_buttons_finds_the_message(conversation):
    request = sent_buttons(conversation)
    tap = tap_on(conversation, request)

    assert inbox_services.tapped_interactive_message(tap, RESERVED) == request
    assert inbox_services.inbound_reply_id(tap.payload) == RESERVED


def test_a_list_row_id_counts_too(conversation):
    content = interactive.list_message(
        "Pick one",
        "Choose",
        [interactive.ListSection(title="", rows=[interactive.ListRow(id=RESERVED, title="A")])],
    )
    request = MessageFactory(
        conversation=conversation,
        type=Message.Type.INTERACTIVE,
        payload={"type": "interactive", "interactive": dict(content.interactive)},
    )

    assert inbox_services.tapped_interactive_message(tap_on(conversation, request), RESERVED)


def test_a_tap_without_reply_context_finds_nothing(conversation):
    sent_buttons(conversation)

    assert inbox_services.tapped_interactive_message(tap_on(conversation, None), RESERVED) is None


def test_a_tap_on_a_template_finds_nothing(conversation, quick_reply_template):
    template_message = MessageFactory(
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
                        "parameters": [{"type": "payload", "payload": RESERVED}],
                    }
                ]
            },
        },
    )

    tap = tap_on(conversation, template_message)

    assert inbox_services.tapped_interactive_message(tap, RESERVED) is None


def test_a_different_id_finds_nothing(conversation):
    request = sent_buttons(conversation)

    tap = tap_on(conversation, request, reply_id="upc:consent:yes:other:0")

    assert inbox_services.tapped_interactive_message(tap, "upc:consent:yes:other:0") is None


def test_another_contacts_message_finds_nothing(workspace, conversation, number):
    other = ConversationFactory(
        workspace=workspace, contact=ContactFactory(workspace=workspace), phone_number=number
    )
    request = sent_buttons(other)

    assert (
        inbox_services.tapped_interactive_message(tap_on(conversation, request), RESERVED) is None
    )


def test_another_workspaces_message_finds_nothing(conversation, other_workspace):
    request = sent_buttons(ConversationFactory(workspace=other_workspace))

    assert (
        inbox_services.tapped_interactive_message(tap_on(conversation, request), RESERVED) is None
    )


# --- A quick reply's own text -------------------------------------------------------------------


@pytest.fixture
def reserved_text_template(number):
    components = standard_components("Hi {{1}}, your order {{2}} has shipped.")
    components.append(
        {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "upc:shop:checkout"}]}
    )
    return MessageTemplateFactory(
        waba=number.waba, status=MessageTemplate.Status.APPROVED, components=components
    )


@pytest.mark.parametrize("allowed", [False, True])
def test_builder_refuses_a_reserved_button_text_sent_without_a_payload(
    reserved_text_template, allowed
):
    # Without a payload the button's text may come back as the reply id, so even the trusted
    # flag doesn't cover it.
    with pytest.raises(template_services.ReservedReplyId):
        template_services.build_send_components(
            reserved_text_template,
            body_params=["Asha", "UC-1"],
            allow_reserved_reply_ids=allowed,
        )


def test_builder_sends_a_reserved_button_text_with_a_payload(reserved_text_template):
    template_object = template_services.build_send_components(
        reserved_text_template, body_params=["Asha", "UC-1"], button_params={0: "checkout"}
    )

    [button] = [c for c in template_object["components"] if c["type"] == "button"]
    assert button["parameters"] == [{"type": "payload", "payload": "checkout"}]
