"""Buyer updates once the workspace's access has ended (docs/contracts/billing-paid-trial.md,
"When access ends"): system-generated updates about an order placed before the end still go out;
nothing else does, and the exception never carries an agent's own words or an inbox/API send."""

from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.billing import entitlements, transitions
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.inbox import sending
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message
from apps.orders import buyer, lifecycle, notifications
from apps.orders.factories import OrderFactory
from apps.orders.models import Order, OrderEvent
from common.roles import Role

pytestmark = pytest.mark.django_db

NOT_SENT = "Not sent: your plan had ended"


def end(workspace, status: str = "expired", *, now=None) -> Subscription:
    subscription = billing_services.get_subscription(workspace)
    transitions.end_access(subscription, status, now=now)
    subscription.save()
    entitlements.clear_cache(workspace)
    return subscription


@pytest.fixture
def make_order(workspace, number, conversation):
    def make(**fields):
        return OrderFactory(
            workspace=workspace,
            contact=conversation.contact,
            phone_number=number,
            conversation=conversation,
            **fields,
        )

    return make


@pytest.mark.parametrize("status", ["halted", "cancelled", "expired"])
@pytest.mark.parametrize("notification", ["confirmed", "packed", "shipped", "delivered"])
def test_status_updates_for_an_order_placed_before_the_end_still_go_out(
    workspace, make_order, graph, django_capture_on_commit_callbacks, status, notification
):
    order = make_order()
    end(workspace, status)

    with django_capture_on_commit_callbacks(execute=True):
        message = notifications.notify_buyer(order, notification, actor="system")

    assert message is not None
    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert message.order_placed_at == order.created_at
    assert (message.source, message.sent_by_id) == (Message.Source.COMMERCE, None)
    assert order.events.filter(type=OrderEvent.Type.NOTIFICATION_SENT).exists()
    assert len(graph.calls_to("send_message")) == 1


def test_updates_for_an_order_placed_after_the_end_are_refused(
    workspace, make_order, graph, django_capture_on_commit_callbacks
):
    end(workspace, "expired", now=timezone.now() - timedelta(hours=1))
    order = make_order()

    with django_capture_on_commit_callbacks(execute=True):
        assert notifications.notify_buyer(order, "confirmed", actor="system") is None

    assert order.events.filter(type=OrderEvent.Type.NOTIFICATION_FAILED).exists()
    assert not Message.objects.filter(direction=Message.Direction.OUTBOUND).exists()
    assert graph.calls_to("send_message") == []


def test_an_ended_row_without_an_end_time_allows_no_update(
    workspace, make_order, graph, django_capture_on_commit_callbacks
):
    order = make_order()
    billing_services.get_subscription(workspace)  # the row must exist before it is changed
    Subscription.objects.filter(workspace=workspace).update(status="expired", access_ended_at=None)
    entitlements.clear_cache(workspace)

    with django_capture_on_commit_callbacks(execute=True):
        assert notifications.notify_buyer(order, "confirmed", actor="system") is None
    assert graph.calls_to("send_message") == []


def test_the_cancellation_reason_is_left_out_after_the_end(
    workspace, make_order, graph, django_capture_on_commit_callbacks
):
    order = make_order(cancel_reason="Call me on 98450 00000 for a better deal")
    end(workspace, "cancelled")

    with django_capture_on_commit_callbacks(execute=True):
        message = notifications.notify_buyer(order, "cancelled", actor="system")

    assert message is not None
    assert "Reason" not in message.text
    assert "98450" not in str(graph.sent_messages)
    assert notifications.template_params(order, "cancelled", include_reason=False)[2] == "—"


def test_the_cancellation_reason_is_kept_while_access_lasts(
    workspace, make_order, graph, django_capture_on_commit_callbacks
):
    order = make_order(cancel_reason="Out of stock")

    with django_capture_on_commit_callbacks(execute=True):
        message = notifications.notify_buyer(order, "cancelled", actor="system")

    assert "Reason: Out of stock." in message.text


def test_only_flagged_updates_pass(workspace, make_order, graph):
    """Checkout steps, shop replies and anything sent without ``order_update`` are refused."""
    order = make_order()
    end(workspace, "expired")

    assert buyer.send_to_buyer(order, sending.TextContent("Choose a day")) is None
    assert buyer.send_in_conversation(order.conversation, sending.TextContent("Menu")) is None
    assert buyer.send_to_buyer(order, sending.TextContent("Paid"), order_update=True) is not None


# --- The exception never accepts an agent's text or another source ------------------------------


@pytest.mark.parametrize(
    "source",
    [Message.Source.INBOX, Message.Source.API, Message.Source.AUTOMATION, Message.Source.CAMPAIGN],
)
def test_send_message_refuses_an_order_update_from_any_other_source(
    workspace, make_order, graph, source
):
    order = make_order()
    end(workspace, "expired")

    with pytest.raises(ValueError):
        sending.send_message(
            workspace=workspace,
            contact=order.contact,
            conversation=order.conversation,
            content=sending.TextContent("Free text"),
            source=source,
            order_update=sending.OrderUpdate(order_placed_at=order.created_at),
        )
    assert not Message.objects.exists()


def test_send_message_refuses_an_order_update_by_an_agent(workspace, user, make_order, graph):
    order = make_order()
    end(workspace, "expired")

    with pytest.raises(ValueError):
        sending.send_message(
            workspace=workspace,
            contact=order.contact,
            conversation=order.conversation,
            content=sending.TextContent("Free text"),
            source=Message.Source.COMMERCE,
            sent_by=user,
            order_update=sending.OrderUpdate(order_placed_at=order.created_at),
        )
    assert not Message.objects.exists()


def test_an_agent_reply_in_the_buyers_chat_is_refused(auth_client, workspace, make_order, graph):
    order = make_order()
    end(workspace, "expired")

    response = auth_client(Role.OWNER).post(
        f"/api/v1/inbox/conversations/{order.conversation_id}/messages/",
        {"type": "text", "text": "Your order is ready"},
        format="json",
    )

    assert response.status_code == 409, response.content
    assert response.json()["error"]["code"] == "plan_ended"
    assert graph.calls_to("send_message") == []


def test_a_stored_message_marked_as_an_update_but_from_an_agent_is_stopped_at_dispatch(
    workspace, user, make_order, graph, django_capture_on_commit_callbacks
):
    """Dispatch checks the source and sender again: only a system ``commerce`` message is exempt."""
    order = make_order()
    message = sending.send_message(
        workspace=workspace,
        contact=order.contact,
        conversation=order.conversation,
        content=sending.TextContent("Free text"),
        source=Message.Source.INBOX,
        sent_by=user,
        dispatch=False,
    )
    Message.objects.filter(pk=message.pk).update(order_placed_at=order.created_at)
    end(workspace, "expired")

    with django_capture_on_commit_callbacks(execute=True):
        dispatch_message.apply(args=[str(message.pk)], throw=False)

    message.refresh_from_db()
    assert (message.status, message.error_code, message.error_message) == (
        "failed",
        "plan_ended",
        NOT_SENT,
    )
    assert graph.calls_to("send_message") == []


def test_an_update_queued_before_the_end_is_still_dispatched(
    workspace, make_order, graph, django_capture_on_commit_callbacks
):
    order = make_order()
    message = buyer.send_to_buyer(order, sending.TextContent("Shipped"), order_update=True)
    end(workspace, "halted")

    with django_capture_on_commit_callbacks(execute=True):
        dispatch_message.apply(args=[str(message.pk)], throw=False)

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(graph.calls_to("send_message")) == 1


# --- Placed, not started: the exemption uses ``Order.placed_at`` --------------------------------


def place(order, status):
    with transaction.atomic():
        lifecycle.set_status(order, status, actor="buyer", system=True)


def test_checkout_started_before_the_end_but_cod_chosen_after_gets_no_update(
    workspace, make_order, graph, django_capture_on_commit_callbacks
):
    order = make_order(
        status=Order.Status.AWAITING_PAYMENT_METHOD,
        payment_status=Order.PaymentStatus.UNPAID,
    )
    assert order.placed_at is None
    ended = end(workspace, "expired")

    # What checkout._choose_cod does: confirm, then tell the buyer.
    place(order, Order.Status.CONFIRMED)
    assert order.placed_at > ended.access_ended_at
    with django_capture_on_commit_callbacks(execute=True):
        assert notifications.notify_buyer(order, "confirmed", actor="system") is None

    assert order.events.filter(type=OrderEvent.Type.NOTIFICATION_FAILED).exists()
    assert graph.calls_to("send_message") == []


def test_an_order_placed_before_the_end_still_gets_its_payment_link(
    workspace, make_order, graph, django_capture_on_commit_callbacks
):
    order = make_order(
        status=Order.Status.AWAITING_PAYMENT_METHOD,
        payment_status=Order.PaymentStatus.UNPAID,
    )
    place(order, Order.Status.PENDING_PAYMENT)  # online payment chosen
    ended = end(workspace, "expired")

    assert order.placed_at < ended.access_ended_at
    with django_capture_on_commit_callbacks(execute=True):
        message = buyer.send_to_buyer(order, sending.TextContent("Pay here"), order_update=True)

    assert message is not None
    message.refresh_from_db()
    assert (message.status, message.order_placed_at) == (Message.Status.SENT, order.placed_at)


def test_an_order_still_in_checkout_gets_no_update(workspace, make_order, graph):
    order = make_order(status=Order.Status.AWAITING_ADDRESS)
    end(workspace, "expired")

    assert buyer.send_to_buyer(order, sending.TextContent("Hi"), order_update=True) is None
    assert not Message.objects.exists()


def test_placed_at_is_the_first_placement(workspace, make_order):
    order = make_order(
        status=Order.Status.AWAITING_PAYMENT_METHOD,
        payment_status=Order.PaymentStatus.UNPAID,
    )
    place(order, Order.Status.PENDING_PAYMENT)
    first = order.placed_at
    place(order, Order.Status.AWAITING_PAYMENT_METHOD)  # the payment link expired
    place(order, Order.Status.PENDING_PAYMENT)

    order.refresh_from_db()
    assert first is not None
    assert order.placed_at == first


# --- Shipping details in the "shipped" update keep their limits on every path -------------------


def test_shipping_details_sent_after_the_end_keep_their_limits(
    workspace, make_order, graph, django_capture_on_commit_callbacks
):
    order = make_order(status=Order.Status.PACKED)
    end(workspace, "expired")

    for bad in ("https://not a link", "https://track.example/" + "a" * 500):
        with pytest.raises(ValidationError):
            lifecycle.transition(order, Order.Status.SHIPPED, actor="dashboard", tracking_url=bad)
    order.refresh_from_db()
    assert order.status == Order.Status.PACKED

    with django_capture_on_commit_callbacks(execute=True):
        lifecycle.transition(
            order,
            Order.Status.SHIPPED,
            actor="dashboard",
            courier_name="C" * 150,
            awb_number="A" * 80,
            tracking_url="https://track.example/1234567890",
        )

    order.refresh_from_db()
    assert (len(order.courier_name), len(order.awb_number)) == (100, 64)
    assert len(graph.calls_to("send_message")) == 1  # the update for a pre-end order still goes
