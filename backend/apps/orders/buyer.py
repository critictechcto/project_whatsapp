"""Messages to buyers: sending with policy errors logged instead of raised, and the shared text
(order summaries, addresses, status cards).

Every commerce message is sent with source ``commerce`` and ``source_ref`` ``order:<id>``. Pass
an idempotency key derived from the triggering inbound message or state change, so a
redelivered event never sends twice.

**After the workspace's access ended** (billing-paid-trial.md, "When access ends") nothing is
sent, except the updates marked ``order_update=True``: system-generated messages about an order
placed before access ended, which the buyer still needs (the buyer isn't at fault). Exactly
these, and nothing else may pass the flag:

- ``notifications.notify_buyer``: order status updates (confirmed, packed, shipped, delivered,
  cancelled), booking confirmed / rescheduled / cancelled, booking reminders (hours before and
  the day before) and payment reminders with the open payment link;
- ``checkout.create_and_send_payment_link``: the payment link for an order awaiting payment;
- ``checkout._checkout_done``: after a payment, the booking-request acknowledgement (an order's
  confirmation goes through ``notify_buyer``);
- ``checkout._flag_paid_order``: "we received your payment" for a paid order needing a check.

Checkout steps, the shop menu, order views and replies to the buyer's taps are not updates.
"""

import logging

from rest_framework.exceptions import ValidationError

from apps.inbox import sending
from apps.inbox.interactive import InvalidInteractiveContent
from apps.inbox.models import Conversation, Message

from . import booking
from .models import Order
from .money import format_inr

logger = logging.getLogger(__name__)

SOURCE = Message.Source.COMMERCE
SOURCE_REF_PREFIX = "order:"
MAX_SUMMARY_LINES = 12
IDEMPOTENCY_KEY_MAX_LENGTH = 255
MINUS = "−"  # noqa: RUF001 (the minus sign shown before a discount)

STATUS_LABELS = {
    Order.Status.DRAFT: "Draft",
    Order.Status.AWAITING_CONFIRMATION: "Waiting for your confirmation",
    Order.Status.AWAITING_ADDRESS: "Waiting for your address",
    Order.Status.AWAITING_TIME: "Choose a day and time",
    Order.Status.AWAITING_PAYMENT_METHOD: "Choose a payment method",
    Order.Status.PENDING_PAYMENT: "Waiting for payment",
    Order.Status.REQUESTED: "Waiting for the store to confirm the time",
    Order.Status.CONFIRMED: "Confirmed",
    Order.Status.PACKED: "Packed",
    Order.Status.SHIPPED: "Shipped",
    Order.Status.DELIVERED: "Delivered",
    Order.Status.COMPLETED: "Completed",
    Order.Status.NO_SHOW: "Missed",
    Order.Status.CANCELLED: "Cancelled",
    Order.Status.EXPIRED: "Expired",
    Order.Status.NEEDS_ATTENTION: "Being reviewed by the store",
}
PAYMENT_LABELS = {
    Order.PaymentStatus.UNPAID: "Not paid",
    Order.PaymentStatus.PAID: "Paid online",
    Order.PaymentStatus.COD_PENDING: "Cash on delivery",
    Order.PaymentStatus.COD_COLLECTED: "Cash on delivery (paid)",
    Order.PaymentStatus.REFUNDED_MANUAL: "Refunded",
    Order.PaymentStatus.ADVANCE_PAID: "Advance paid",
}
PAY_AT_SHOP_LABELS = {
    Order.PaymentStatus.COD_PENDING: "Pay at the shop",
    Order.PaymentStatus.COD_COLLECTED: "Paid at the shop",
}


def source_ref(order: Order) -> str:
    return f"{SOURCE_REF_PREFIX}{order.pk}"


def key(*parts: object) -> str:
    return ":".join(["orders", *(str(part) for part in parts)])[:IDEMPOTENCY_KEY_MAX_LENGTH]


def send_to_buyer(
    order: Order, content, *, idempotency_key: str | None = None, order_update: bool = False
) -> Message | None:
    """Send ``content`` to the order's buyer on the order's number; None when not allowed.

    ``order_update``: a system update about this order, still sent after access ended when the
    order was placed before (only the senders listed in the module docstring pass it)."""
    conversation = order.conversation
    if conversation is not None and conversation.phone_number_id != order.phone_number_id:
        conversation = None
    return _send(
        workspace=order.workspace,
        contact=order.contact,
        conversation=conversation,
        phone_number=order.phone_number,
        content=content,
        ref=source_ref(order),
        idempotency_key=idempotency_key,
        # Placement, not the start of checkout: an order still in checkout (None) is no update.
        update=sending.OrderUpdate(order_placed_at=order.placed_at) if order_update else None,
    )


def send_in_conversation(
    conversation: Conversation, content, *, ref: str = "", idempotency_key: str | None = None
) -> Message | None:
    return _send(
        workspace=conversation.workspace,
        contact=conversation.contact,
        conversation=conversation,
        phone_number=None,
        content=content,
        ref=ref,
        idempotency_key=idempotency_key,
    )


def _send(
    *, workspace, contact, conversation, phone_number, content, ref, idempotency_key, update=None
):
    try:
        return sending.send_message(
            workspace=workspace,
            contact=contact,
            conversation=conversation,
            phone_number=phone_number,
            content=content,
            source=SOURCE,
            source_ref=ref,
            idempotency_key=idempotency_key,
            order_update=update,
        )
    except (sending.SendPolicyError, InvalidInteractiveContent, ValidationError) as exc:
        logger.info("Commerce message to contact %s not sent (%s): %s", contact.pk, ref, exc)
        return None


# --- Text -----------------------------------------------------------------------------------


def buyer_name(order: Order) -> str:
    return (order.contact.name or "").strip() or "Customer"


def item_lines(order: Order) -> list[str]:
    items = list(order.items.all())
    lines = [
        f"{item.quantity} x {item.name} — {format_inr(item.line_total_paise)}"
        for item in items[:MAX_SUMMARY_LINES]
    ]
    if len(items) > MAX_SUMMARY_LINES:
        lines.append(f"…and {len(items) - MAX_SUMMARY_LINES} more")
    return lines


def discount_line(order: Order) -> str:
    """``DIWALI`` minus sign and amount when an offer applies, else ``""``."""
    if not order.discount_paise:
        return ""
    return f"{order.offer_code or 'Offer'} {MINUS}{format_inr(order.discount_paise)}"


def totals_lines(order: Order) -> list[str]:
    lines = [f"Subtotal: {format_inr(order.subtotal_paise)}"]
    if discount := discount_line(order):
        lines.append(discount)
    if not order.is_booking:
        lines.append(
            f"Shipping: {format_inr(order.shipping_paise)}"
            if order.shipping_paise
            else "Shipping: Free"
        )
    if order.cod_fee_paise:
        lines.append(f"Cash on delivery fee: {format_inr(order.cod_fee_paise)}")
    lines.append(f"*Total: {format_inr(order.total_paise)}*")
    return lines


def heading(order: Order) -> str:
    return f"*{'Booking' if order.is_booking else 'Order'} {order.number}*"


def order_summary(order: Order) -> str:
    lines = [heading(order), *item_lines(order), "", *totals_lines(order)]
    if order.is_booking and (when := booking.requested_text(order)):
        lines += ["", f"*When:* {when}"]
    return "\n".join(lines)


def format_address(address: dict | None) -> str:
    if not address:
        return ""
    parts = [
        address.get("name", ""),
        address.get("line1", ""),
        address.get("line2", ""),
        address.get("landmark", ""),
        ", ".join(filter(None, [address.get("city", ""), address.get("state", "")])),
        address.get("pincode", ""),
    ]
    return "\n".join(part for part in parts if part)


def advance_paid_label(order: Order) -> str:
    """``Advance ₹A paid, ₹B at the shop``."""
    return (
        f"Advance {format_inr(order.amount_paid_paise)} paid, "
        f"{format_inr(order.balance_due_paise)} at the shop"
    )


def payment_label(order: Order) -> str:
    if order.payment_status == Order.PaymentStatus.ADVANCE_PAID:
        return advance_paid_label(order)
    if order.payment_method == Order.PaymentMethod.PAY_AT_SHOP and (
        label := PAY_AT_SHOP_LABELS.get(order.payment_status)
    ):
        return label
    return PAYMENT_LABELS.get(order.payment_status, order.payment_status)


def status_card(order: Order) -> str:
    lines = [
        heading(order),
        f"Status: {STATUS_LABELS.get(order.status, order.status)}",
        f"Payment: {payment_label(order)}",
    ]
    if order.is_booking and (when := booking.appointment_text(order)):
        lines.append(f"When: {when}")
    lines += [
        "",
        *item_lines(order),
        "",
        f"*Total: {format_inr(order.total_paise)}*",
    ]
    if order.courier_name or order.awb_number:
        lines.append("")
        lines.append(f"Courier: {order.courier_name or '—'}  AWB: {order.awb_number or '—'}")
    return truncate("\n".join(lines))


def truncate(text: str, limit: int = 1024) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"
