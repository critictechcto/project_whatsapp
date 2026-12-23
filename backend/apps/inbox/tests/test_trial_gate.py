"""The sending gate: nothing is sent while the workspace's subscription is ``awaiting_payment``
(docs/contracts/billing-paid-trial.md, "Status semantics")."""

import json

import pytest
from rest_framework.renderers import JSONRenderer

from apps.billing import entitlements
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.inbox import interactive, sending
from apps.inbox.models import Conversation, Message
from apps.inbox.tasks import dispatch_message
from common.exceptions import api_exception_handler
from common.roles import Role

pytestmark = pytest.mark.django_db

AWAITING_PAYMENT = "awaiting_payment"


def set_status(workspace, status: str) -> None:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status=status)
    entitlements.clear_cache(workspace)


def send(workspace, contact, content, **kwargs):
    kwargs.setdefault("source", Message.Source.INBOX)
    return sending.send_message(workspace=workspace, contact=contact, content=content, **kwargs)


def contents(template):
    return [
        sending.TextContent("Hello"),
        sending.TemplateContent(template, ["Asha", "A-1"]),
        interactive.reply_buttons("Pick one", [("upc:shop:menu", "Menu")]),
    ]


def test_trial_required_is_a_409_send_policy_error():
    exc = sending.TrialRequired()

    assert isinstance(exc, sending.SendPolicyError)
    assert exc.status_code == 409
    response = api_exception_handler(exc, {})
    assert json.loads(JSONRenderer().render(response.data)) == {
        "error": {
            "code": "trial_required",
            "message": "Start your trial to send messages.",
            "details": None,
        }
    }


@pytest.mark.parametrize("kind", [0, 1, 2], ids=["text", "template", "interactive"])
def test_awaiting_payment_refuses_every_message_before_storing_anything(
    workspace, contact, conversation, template, fake_graph, commit, recorded, kind
):
    set_status(workspace, AWAITING_PAYMENT)
    content = contents(template)[kind]

    with commit(), pytest.raises(sending.TrialRequired):
        send(workspace, contact, content, conversation=conversation)

    assert not Message.objects.filter(direction=Message.Direction.OUTBOUND).exists()
    assert recorded.events == []
    assert fake_graph.calls_to("send_message") == []


@pytest.mark.parametrize(
    "source",
    [
        Message.Source.INBOX,
        Message.Source.CAMPAIGN,
        Message.Source.AUTOMATION,
        Message.Source.COMMERCE,
    ],
)
def test_every_source_is_gated(workspace, contact, conversation, fake_graph, source):
    set_status(workspace, AWAITING_PAYMENT)

    with pytest.raises(sending.TrialRequired):
        send(
            workspace, contact, sending.TextContent("Hi"), conversation=conversation, source=source
        )

    assert not Message.objects.exists()


def test_the_gate_comes_before_the_number_checks(workspace, contact, fake_graph):
    """Without any number the workspace is told to start the trial, not to connect one, and no
    conversation is created."""
    set_status(workspace, AWAITING_PAYMENT)

    with pytest.raises(sending.TrialRequired):
        send(workspace, contact, sending.TextContent("Hi"))

    assert not Conversation.objects.exists()


@pytest.mark.parametrize("status", ["trialing", "active", "pending"])
def test_entitled_statuses_still_send(workspace, contact, conversation, fake_graph, commit, status):
    set_status(workspace, status)

    with commit():
        message = send(workspace, contact, sending.TextContent("Hi"), conversation=conversation)

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.sent_messages) == 1


@pytest.mark.parametrize("status", ["halted", "cancelled", "expired"])
def test_restricted_statuses_still_send_today(
    workspace, contact, conversation, template, fake_graph, commit, status
):
    """Pins today's behaviour: a halted, cancelled or expired subscription doesn't stop sending
    (inbox replies and templates still go out). Only ``awaiting_payment`` is gated."""
    set_status(workspace, status)

    with commit():
        reply = send(workspace, contact, sending.TextContent("Hi"), conversation=conversation)
        templated = send(workspace, contact, sending.TemplateContent(template, ["Asha", "A-1"]))

    for message in (reply, templated):
        message.refresh_from_db()
        assert message.status == Message.Status.SENT
    assert len(fake_graph.sent_messages) == 2


# --- Dispatch: messages queued before the gate fail instead of being sent ----------------------


def test_queued_message_fails_at_dispatch_without_retrying(
    workspace, contact, conversation, fake_graph, commit, recorded
):
    message = send(
        workspace, contact, sending.TextContent("Hi"), conversation=conversation, dispatch=False
    )
    set_status(workspace, AWAITING_PAYMENT)

    with commit():
        result = dispatch_message.apply(args=[str(message.pk)], throw=False)

    assert result.result == Message.Status.FAILED
    message.refresh_from_db()
    assert (message.status, message.error_code, message.error_message) == (
        Message.Status.FAILED,
        "trial_required",
        "Start your trial to send messages.",
    )
    assert fake_graph.calls_to("send_message") == []
    assert fake_graph.calls_to("upload_media") == []
    assert [event.status for event in recorded.events if hasattr(event, "status")] == ["failed"]


def test_check_dispatch_policy_raises_trial_required(workspace, contact, conversation):
    message = send(
        workspace, contact, sending.TextContent("Hi"), conversation=conversation, dispatch=False
    )
    set_status(workspace, AWAITING_PAYMENT)
    message = Message.objects.select_related("workspace").get(pk=message.pk)

    with pytest.raises(sending.TrialRequired):
        sending.check_dispatch_policy(message)


# --- Inbox API ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"type": "text", "text": "Hi"},
        {"type": "template", "template_id": None, "body_params": ["Asha", "A-1"]},
    ],
    ids=["text", "template"],
)
def test_inbox_send_api_returns_the_409_envelope(
    auth_client, workspace, conversation, template, fake_graph, body
):
    set_status(workspace, AWAITING_PAYMENT)
    if body["type"] == "template":
        body = {**body, "template_id": str(template.pk)}

    response = auth_client(Role.AGENT).post(
        f"/api/v1/inbox/conversations/{conversation.pk}/messages/", body, format="json"
    )

    assert response.status_code == 409, response.content
    assert response.json() == {
        "error": {
            "code": "trial_required",
            "message": "Start your trial to send messages.",
            "details": None,
        }
    }
    assert not Message.objects.filter(direction=Message.Direction.OUTBOUND).exists()
    assert fake_graph.calls_to("send_message") == []


def test_reading_the_inbox_still_works(auth_client, workspace, conversation):
    set_status(workspace, AWAITING_PAYMENT)
    client = auth_client(Role.AGENT)

    assert client.get("/api/v1/inbox/conversations/").status_code == 200
    assert client.get(f"/api/v1/inbox/conversations/{conversation.pk}/messages/").status_code == 200


def test_starting_a_conversation_without_sending_is_allowed(
    auth_client, workspace, contact, number
):
    """Opening a thread stores no message, so it isn't gated; the first send is."""
    set_status(workspace, AWAITING_PAYMENT)

    response = auth_client(Role.AGENT).post(
        "/api/v1/inbox/conversations/", {"contact_id": str(contact.pk)}, format="json"
    )

    assert response.status_code in (200, 201), response.content
    assert not Message.objects.exists()
