"""Order messages to buyers while the subscription is ``awaiting_payment``: the order changes,
the buyer message is refused quietly and recorded as a failed notification."""

import pytest

from apps.billing import entitlements
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.inbox.models import Message
from apps.orders import buyer, notifications
from apps.orders.factories import OrderFactory
from apps.orders.models import OrderEvent
from common.roles import Role

pytestmark = pytest.mark.django_db


def set_status(workspace, status: str) -> None:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status=status)
    entitlements.clear_cache(workspace)


@pytest.fixture
def order(workspace, number, conversation):
    return OrderFactory(
        workspace=workspace,
        contact=conversation.contact,
        phone_number=number,
        conversation=conversation,
    )


def test_a_status_notification_is_recorded_as_failed(workspace, order, graph):
    set_status(workspace, "awaiting_payment")

    assert notifications.notify_buyer(order, "confirmed", actor="system") is None

    event = order.events.get(type=OrderEvent.Type.NOTIFICATION_FAILED)
    assert event.metadata == {"notification": "confirmed"}
    assert not Message.objects.filter(direction=Message.Direction.OUTBOUND).exists()
    assert graph.calls_to("send_message") == []


def test_send_to_buyer_returns_none(workspace, order, graph):
    set_status(workspace, "awaiting_payment")

    assert buyer.send_to_buyer(order, buyer.sending.TextContent("Hi")) is None
    assert graph.calls_to("send_message") == []


def test_the_seller_can_still_move_the_order(
    auth_client, workspace, order, graph, django_capture_on_commit_callbacks
):
    set_status(workspace, "awaiting_payment")

    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client(Role.AGENT).post(
            f"/api/v1/orders/{order.pk}/transition/", {"to_status": "packed"}, format="json"
        )

    assert response.status_code == 200, response.content
    assert response.json()["status"] == "packed"
    assert order.events.filter(type=OrderEvent.Type.NOTIFICATION_FAILED).exists()
    assert graph.calls_to("send_message") == []


@pytest.mark.parametrize("status", ["trialing", "halted", "cancelled", "expired"])
def test_buyers_are_still_notified_in_every_other_status(
    workspace, order, graph, django_capture_on_commit_callbacks, status
):
    """Pins today's behaviour: a halted, cancelled or expired workspace still messages buyers
    about existing orders (the orders API isn't gated on the ``commerce`` feature)."""
    set_status(workspace, status)

    with django_capture_on_commit_callbacks(execute=True):
        message = notifications.notify_buyer(order, "confirmed", actor="system")

    assert message is not None
    assert order.events.filter(type=OrderEvent.Type.NOTIFICATION_SENT).exists()
    assert len(graph.calls_to("send_message")) == 1
