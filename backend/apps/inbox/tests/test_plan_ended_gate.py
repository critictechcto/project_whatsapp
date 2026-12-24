"""Nothing is sent once the workspace's access has ended: ``halted``, ``cancelled`` or ``expired``
(docs/contracts/billing-paid-trial.md, "When access ends"). Messages queued earlier fail at
dispatch with ``plan_ended`` (never a Meta error), and resubscribing never sends them."""

import json
from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework.renderers import JSONRenderer

from apps.billing import entitlements, transitions
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.inbox import interactive, sending
from apps.inbox.factories import MediaAssetFactory
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message
from common.exceptions import api_exception_handler
from common.roles import Role

pytestmark = pytest.mark.django_db

ENDED = ["halted", "cancelled", "expired"]
NOT_SENT = "Not sent: your plan had ended"
PLAN_ENDED_ENVELOPE = {
    "error": {
        "code": "plan_ended",
        "message": "Your plan has ended. Choose a plan to reply.",
        "details": None,
    }
}


def set_row(workspace, **fields) -> Subscription:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(**fields)
    entitlements.clear_cache(workspace)
    return Subscription.objects.get(pk=subscription.pk)


def end(workspace, status: str = "expired", *, now=None) -> Subscription:
    """End access the way billing does (``transitions.end_access``)."""
    subscription = billing_services.get_subscription(workspace)
    transitions.end_access(subscription, status, now=now)
    subscription.save()
    entitlements.clear_cache(workspace)
    return subscription


def resubscribe(workspace) -> Subscription:
    """A new paid period (``transitions.grant_paid_period``)."""
    subscription = billing_services.get_subscription(workspace)
    now = timezone.now()
    transitions.grant_paid_period(
        subscription, now=now, period_start=now, period_end=now + timedelta(days=30)
    )
    subscription.save()
    entitlements.clear_cache(workspace)
    return subscription


def active(workspace, **fields) -> Subscription:
    now = timezone.now()
    return set_row(
        workspace,
        status="active",
        activated_at=now - timedelta(days=5),
        current_period_start=now - timedelta(days=5),
        current_period_end=now + timedelta(days=25),
        **fields,
    )


ALLOWED = {
    "trialing": lambda ws: set_row(
        ws, status="trialing", trial_ends_at=timezone.now() + timedelta(days=10)
    ),
    "active": active,
    # Cancelled by the owner, still inside the paid period (the half-price month looks the same).
    "active_cancelling": lambda ws: active(ws, cancel_at_period_end=True),
    # Razorpay retries a failed charge: the fixed grace.
    "pending_in_grace": lambda ws: set_row(
        ws,
        status="pending",
        activated_at=timezone.now() - timedelta(days=30),
        payment_grace_ends_at=timezone.now() + timedelta(days=2),
    ),
}


def send(workspace, contact, content, **kwargs):
    kwargs.setdefault("source", Message.Source.INBOX)
    return sending.send_message(workspace=workspace, contact=contact, content=content, **kwargs)


def content_of(kind, workspace, template):
    if kind == "text":
        return sending.TextContent("Hello")
    if kind == "media":
        return sending.MediaContent(MediaAssetFactory(workspace=workspace), caption="Photo")
    if kind == "template":
        return sending.TemplateContent(template, ["Asha", "A-1"])
    return interactive.reply_buttons("Pick one", [("upc:shop:menu", "Menu")])


KINDS = ["text", "media", "template", "interactive"]


def test_plan_ended_is_a_409_send_policy_error():
    exc = sending.PlanEnded()

    assert isinstance(exc, sending.SendPolicyError)
    assert exc.status_code == 409
    response = api_exception_handler(exc, {})
    assert json.loads(JSONRenderer().render(response.data)) == PLAN_ENDED_ENVELOPE


@pytest.mark.parametrize("state", list(ALLOWED))
@pytest.mark.parametrize("kind", KINDS)
def test_statuses_with_access_still_send(
    workspace, contact, conversation, template, fake_graph, commit, state, kind
):
    ALLOWED[state](workspace)

    assert entitlements.send_block_reason(workspace) is None
    with commit():
        message = send(
            workspace, contact, content_of(kind, workspace, template), conversation=conversation
        )

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.calls_to("send_message")) == 1


@pytest.mark.parametrize("status", ENDED)
@pytest.mark.parametrize("kind", KINDS)
def test_ended_access_refuses_every_message_before_storing_anything(
    workspace, contact, conversation, template, fake_graph, commit, recorded, status, kind
):
    end(workspace, status)

    with commit(), pytest.raises(sending.PlanEnded) as excinfo:
        send(workspace, contact, content_of(kind, workspace, template), conversation=conversation)

    assert excinfo.value.default_code == "plan_ended"
    assert not Message.objects.filter(direction=Message.Direction.OUTBOUND).exists()
    assert recorded.events == []
    assert fake_graph.calls_to("send_message") == []


@pytest.mark.parametrize(
    "source",
    [
        Message.Source.INBOX,
        Message.Source.CAMPAIGN,
        Message.Source.AUTOMATION,
        Message.Source.API,
        Message.Source.COMMERCE,
    ],
)
def test_every_source_is_gated(workspace, contact, conversation, fake_graph, source):
    end(workspace, "cancelled")

    with pytest.raises(sending.PlanEnded):
        send(
            workspace, contact, sending.TextContent("Hi"), conversation=conversation, source=source
        )

    assert not Message.objects.exists()


def test_an_ended_row_without_an_end_time_still_blocks(workspace, contact, conversation):
    """Rows that ended before ``access_ended_at`` existed (or by older code during a deploy)."""
    set_row(workspace, status="expired", access_ended_at=None)

    with pytest.raises(sending.PlanEnded):
        send(workspace, contact, sending.TextContent("Hi"), conversation=conversation)


def test_awaiting_payment_keeps_its_own_reason(workspace, contact, conversation):
    set_row(workspace, status="awaiting_payment")

    with pytest.raises(sending.TrialRequired):
        send(workspace, contact, sending.TextContent("Hi"), conversation=conversation)


# --- Inbox API ---------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["text", "template", "media"])
@pytest.mark.parametrize("role", [Role.OWNER, Role.AGENT])
def test_inbox_send_api_returns_the_plan_ended_envelope(
    auth_client, workspace, conversation, template, fake_graph, kind, role
):
    end(workspace, "expired")
    body = {
        "text": {"type": "text", "text": "Hi"},
        "template": {
            "type": "template",
            "template_id": str(template.pk),
            "body_params": ["Asha", "A-1"],
        },
        "media": {"type": "media", "media_id": str(MediaAssetFactory(workspace=workspace).pk)},
    }[kind]

    response = auth_client(role).post(
        f"/api/v1/inbox/conversations/{conversation.pk}/messages/", body, format="json"
    )

    assert response.status_code == 409, response.content
    assert response.json() == PLAN_ENDED_ENVELOPE
    assert not Message.objects.filter(direction=Message.Direction.OUTBOUND).exists()
    assert fake_graph.calls_to("send_message") == []


def test_reading_contacts_and_billing_keep_working(auth_client, workspace, conversation):
    end(workspace, "halted")
    owner = auth_client(Role.OWNER)

    assert owner.get("/api/v1/inbox/conversations/").status_code == 200
    assert owner.get(f"/api/v1/inbox/conversations/{conversation.pk}/messages/").status_code == 200
    assert owner.get("/api/v1/contacts/").status_code == 200
    subscription = owner.get("/api/v1/billing/subscription/")
    assert subscription.status_code == 200
    assert (subscription.json()["can_send"], subscription.json()["send_block_reason"]) == (
        False,
        "plan_ended",
    )
    assert owner.get("/api/v1/billing/plans/").status_code == 200


# --- Dispatch: queued earlier, stopped as "Not sent: your plan had ended" ------------------------


@pytest.mark.parametrize("status", ENDED)
def test_a_queued_message_fails_with_plan_ended_not_a_meta_error(
    workspace, contact, conversation, fake_graph, commit, recorded, status
):
    message = send(
        workspace, contact, sending.TextContent("Hi"), conversation=conversation, dispatch=False
    )
    end(workspace, status)

    with commit():
        result = dispatch_message.apply(args=[str(message.pk)], throw=False)

    assert result.result == Message.Status.FAILED
    message.refresh_from_db()
    assert (message.status, message.error_code, message.error_message) == (
        Message.Status.FAILED,
        "plan_ended",
        NOT_SENT,
    )
    assert fake_graph.calls_to("send_message") == []
    assert [event.status for event in recorded.events if hasattr(event, "status")] == ["failed"]


def test_a_queued_media_message_is_not_even_uploaded(
    workspace, contact, conversation, fake_graph, commit
):
    asset = MediaAssetFactory(workspace=workspace)
    message = send(
        workspace,
        contact,
        sending.MediaContent(asset),
        conversation=conversation,
        dispatch=False,
    )
    end(workspace, "expired")

    with commit():
        dispatch_message.apply(args=[str(message.pk)], throw=False)

    message.refresh_from_db()
    assert (message.status, message.error_code) == ("failed", "plan_ended")
    assert fake_graph.calls_to("upload_media") == []
    assert fake_graph.calls_to("send_message") == []


def test_resubscribing_never_sends_messages_queued_before_the_end(
    workspace, contact, conversation, fake_graph, commit
):
    old = send(
        workspace, contact, sending.TextContent("Old"), conversation=conversation, dispatch=False
    )
    ended = end(workspace, "expired")
    resubscribe(workspace)

    assert entitlements.send_block_reason(workspace) is None
    assert Subscription.objects.get(pk=ended.pk).access_ended_at == ended.access_ended_at
    with commit():
        dispatch_message.apply(args=[str(old.pk)], throw=False)
        fresh = send(workspace, contact, sending.TextContent("New"), conversation=conversation)

    old.refresh_from_db()
    fresh.refresh_from_db()
    assert (old.status, old.error_code, old.error_message) == ("failed", "plan_ended", NOT_SENT)
    assert fresh.status == Message.Status.SENT
    assert [m["text"]["body"] for m in fake_graph.sent_messages] == ["New"]


def test_resubscribing_a_row_that_ended_without_an_end_time_records_one(
    workspace, contact, conversation, fake_graph, commit
):
    """An ended row with ``access_ended_at`` NULL (older code) gets the restart moment, so
    messages queued before it still aren't sent."""
    old = send(
        workspace, contact, sending.TextContent("Old"), conversation=conversation, dispatch=False
    )
    set_row(workspace, status="halted", access_ended_at=None)
    renewed = resubscribe(workspace)

    assert renewed.access_ended_at is not None
    assert renewed.access_ended_at >= old.created_at
    with commit():
        dispatch_message.apply(args=[str(old.pk)], throw=False)

    old.refresh_from_db()
    assert (old.status, old.error_code) == ("failed", "plan_ended")
    assert fake_graph.calls_to("send_message") == []


def test_ending_again_keeps_the_first_end_time(workspace):
    first = end(workspace, "halted", now=timezone.now() - timedelta(hours=2))

    again = end(workspace, "cancelled")

    assert again.access_ended_at == first.access_ended_at


def test_end_access_rows_records_the_end_once(workspace, other_workspace):
    moment = timezone.now() - timedelta(minutes=5)
    set_row(workspace, status="active")
    earlier = timezone.now() - timedelta(days=1)
    set_row(other_workspace, status="halted", access_ended_at=earlier)
    rows = Subscription.objects.filter(workspace__in=[workspace, other_workspace])

    assert transitions.end_access_rows(rows, "cancelled", now=moment) == 2

    assert Subscription.objects.get(workspace=workspace).access_ended_at == moment
    assert Subscription.objects.get(workspace=other_workspace).access_ended_at == earlier


def test_check_dispatch_policy_raises_plan_ended(workspace, contact, conversation):
    message = send(
        workspace, contact, sending.TextContent("Hi"), conversation=conversation, dispatch=False
    )
    end(workspace, "expired")
    message = Message.objects.select_related("workspace").get(pk=message.pk)

    with pytest.raises(sending.PlanEnded) as excinfo:
        sending.check_dispatch_policy(message)
    assert str(excinfo.value.detail) == NOT_SENT


def test_the_locked_check_reads_the_current_row(workspace, contact, conversation):
    message = send(
        workspace, contact, sending.TextContent("Hi"), conversation=conversation, dispatch=False
    )
    assert connection.in_atomic_block  # pytest-django's test transaction

    sending.check_stored_message_locked(Message.objects.get(pk=message.pk))
    end(workspace, "expired")
    with pytest.raises(sending.PlanEnded):
        sending.check_stored_message_locked(Message.objects.get(pk=message.pk))
