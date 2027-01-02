"""Seller alerts Celery tasks.

An order alert goes out at most once (docs/contracts/wave-3-commerce.md, "Seller alerts"):

1. its ``AlertMessage`` row is committed on its own (``queued``);
2. the task claims it (``queued`` → ``sending``) with a conditional update that commits before
   Meta is called, so only one worker sends;
3. Meta is called outside any transaction and the result is saved afterwards.

A redelivered or concurrent task finds the row ``sending``, ``sent`` or ``failed`` and skips it;
one that finds it still ``queued`` (the first worker died before its claim) sends it. When it
can't be known whether Meta accepted the alert (no structured answer from Meta, see
``services.meta_outcome_unknown``, or a worker that died during the send), it ends ``failed``
with ``network_unknown`` and is not sent again. A Graph error body or HTTP 429 is Meta's answer
that nothing was sent, so a retryable one is retried. ``sweep_alerts`` finishes rows no task
came back for.
"""

import logging
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from apps.orders.models import Order

from . import content, services
from .models import AlertMessage, AlertRecipient
from .platform import platform_alerts_available

logger = logging.getLogger(__name__)

Status = AlertMessage.Status

MAX_SEND_RETRIES = 3
SEND_RETRY_COUNTDOWNS = (10, 60, 300)
# A send still ``sending`` after this was interrupted (HTTP calls time out long before).
STUCK_SENDING_AFTER = timedelta(minutes=15)
# A ``queued`` alert this old has no live task left (a retry waits at most 300 s): the sweep
# sends it through the same claim.
QUEUED_RESEND_AFTER = timedelta(minutes=10)
# An alert prompts the seller to act on a live order; after this it is stale and not sent.
ALERT_EXPIRES_AFTER = timedelta(hours=6)
EXPIRED = "expired"
NOT_SENT = "not_sent"
SWEEP_BATCH = 500
# Rows the code before sending-once left ``queued`` for a retry after a send with no clear answer
# from Meta (the error type name was the code). Meta may have accepted them: never claimed.
LEGACY_UNKNOWN_CODES = ("NetworkError", "TransientError")
INTERRUPTED = "Sending was interrupted; delivery is unknown."
LEGACY_UNKNOWN = "An earlier send got no clear answer from Meta; delivery is unknown."


def _claim(key: str) -> bool:
    """Take the queued alert for sending. Committed before Meta is called: exactly one worker
    gets True, and a worker killed after this can't hand the alert to a redelivery."""
    return (
        AlertMessage.objects.filter(dedupe_key=key, status=Status.QUEUED)
        .exclude(error_code__in=LEGACY_UNKNOWN_CODES)
        .update(status=Status.SENDING, updated_at=timezone.now())
        == 1
    )


def _fail_legacy_unknown(**lookup) -> int:
    return _close_queued(
        services.NETWORK_UNKNOWN, LEGACY_UNKNOWN, error_code__in=LEGACY_UNKNOWN_CODES, **lookup
    )


def _close_queued(code: str, detail: str, **lookup) -> int:
    """Mark matching ``queued`` alerts as failed without sending them."""
    now = timezone.now()
    return AlertMessage.objects.filter(status=Status.QUEUED, **lookup).update(
        status=Status.FAILED, error_code=code, error_message=detail, updated_at=now
    )


@shared_task(bind=True, name="seller_alerts.send_alert", max_retries=MAX_SEND_RETRIES)
def send_alert(
    self, recipient_id: str, order_id: str, event: str, new_status: str, actor: str = ""
) -> str:
    """Send one order alert to one recipient, at most once per (recipient, order, event,
    status). Safe to run more than once: only the worker that claims the row sends."""
    if not platform_alerts_available():
        return "unavailable"
    final = self.request.retries >= self.max_retries
    recipient = AlertRecipient.objects.select_related("workspace").filter(pk=recipient_id).first()
    order = None
    if (
        recipient is not None
        and recipient.status == AlertRecipient.Status.VERIFIED
        and event in (recipient.events or [])
    ):
        order = (
            Order.objects.select_related("workspace")
            .filter(pk=order_id, workspace_id=recipient.workspace_id)
            .first()
        )
    if order is None or (event == services.NEW_ORDER and content.is_booking(order)):
        # Bookings alert as ``new_booking``, never as ``new_order``. A row left queued by an
        # earlier attempt is closed, so the sweep doesn't pick it up again.
        _close_queued(
            NOT_SENT,
            "Not sent: the number no longer gets this alert, or the order is gone.",
            dedupe_key=services.alert_dedupe_key(recipient_id, order_id, event, new_status),
        )
        return "skipped"
    key = services.alert_dedupe_key(recipient.pk, order.pk, event, new_status)
    # Its own statement, so it commits before the claim. ``actor`` is kept for the sweep.
    AlertMessage.objects.bulk_create(
        [
            AlertMessage(
                recipient=recipient,
                workspace_id=recipient.workspace_id,
                order=order,
                kind=event,
                to_wa_id=recipient.wa_id,
                dedupe_key=key,
                payload={"actor": actor},
            )
        ],
        ignore_conflicts=True,
    )
    # Everything that can fail locally runs before the claim, so such a failure leaves the row
    # queued (sent by a redelivery or the sweep) instead of ``sending`` with nothing sent.
    outbound = services.build_alert(order, event, actor=actor)
    client = services.prepare_send(outbound)
    if not _claim(key):
        if _fail_legacy_unknown(dedupe_key=key):
            return Status.FAILED
        return "duplicate"
    message = AlertMessage.objects.get(dedupe_key=key)
    delivery = services.deliver(
        recipient, outbound, order=order, message=message, final=final, client=client
    )

    if delivery.message.status == Status.QUEUED:
        # Meta refused it with a retryable error, so nothing was sent: try again.
        countdown = SEND_RETRY_COUNTDOWNS[min(self.request.retries, len(SEND_RETRY_COUNTDOWNS) - 1)]
        raise self.retry(exc=delivery.error, countdown=countdown)
    return delivery.message.status


def _ids(queryset) -> list:
    return list(queryset.order_by("created_at").values_list("pk", flat=True)[:SWEEP_BATCH])


@shared_task(name="seller_alerts.sweep_alerts")
def sweep_alerts() -> dict[str, int]:
    """Finish alerts no task came back for (every 5 minutes):

    - ``sending`` for over 15 minutes (the worker died during the send), and messages sent
      outside this task (verifications, command replies, created just before their send)
      still ``queued`` after 15 minutes: ``failed`` with ``network_unknown``, never sent again;
    - order alerts the code before sending-once left ``queued`` after a send with no clear
      answer (``LEGACY_UNKNOWN_CODES``): ``network_unknown``, never sent;
    - order alerts ``queued`` for over 10 minutes (the worker died before its claim): sent
      through ``send_alert``'s claim, or ``failed`` with ``expired`` once older than 6 hours
      or when the order has moved on from the alerted status.
    """
    now = timezone.now()
    stuck = now - STUCK_SENDING_AFTER
    sending = AlertMessage.objects.filter(status=Status.SENDING, updated_at__lt=stuck)
    # The same filter on the update: a row claimed again since the select is left alone.
    unknown = sending.filter(pk__in=_ids(sending)).update(
        status=Status.FAILED,
        error_code=services.NETWORK_UNKNOWN,
        error_message=INTERRUPTED,
        updated_at=now,
    )
    unknown += _close_queued(
        services.NETWORK_UNKNOWN,
        INTERRUPTED,
        updated_at__lt=stuck,
        pk__in=_ids(
            AlertMessage.objects.filter(
                status=Status.QUEUED, dedupe_key__isnull=True, updated_at__lt=stuck
            )
        ),
    )
    alerts = AlertMessage.objects.filter(status=Status.QUEUED, dedupe_key__isnull=False)
    unknown += _fail_legacy_unknown(pk__in=_ids(alerts.filter(error_code__in=LEGACY_UNKNOWN_CODES)))
    expired = _close_queued(
        EXPIRED,
        "Not sent: the alert was more than 6 hours old.",
        pk__in=_ids(alerts.filter(created_at__lt=now - ALERT_EXPIRES_AFTER)),
    )
    resent = 0
    if platform_alerts_available():
        waiting = alerts.filter(updated_at__lt=now - QUEUED_RESEND_AFTER).select_related("order")
        for message in waiting.order_by("created_at")[:SWEEP_BATCH]:
            new_status = message.dedupe_key.rsplit(":", 1)[-1]
            if message.recipient_id is None or message.order is None:
                expired += _close_queued(
                    EXPIRED, "Not sent: the number or the order is gone.", pk=message.pk
                )
                continue
            if message.order.status != new_status:
                expired += _close_queued(
                    EXPIRED, "Not sent: the order has moved on since.", pk=message.pk
                )
                continue
            # Touch it so the next sweep waits another 10 minutes for this task. Conditional on
            # the value read, so of two overlapping sweeps (e.g. during a deploy) one queues it.
            touched = AlertMessage.objects.filter(
                pk=message.pk, status=Status.QUEUED, updated_at=message.updated_at
            ).update(updated_at=timezone.now())
            if not touched:
                continue
            send_alert.delay(
                str(message.recipient_id),
                str(message.order_id),
                message.kind,
                new_status,
                str((message.payload or {}).get("actor", "")),
            )
            resent += 1
    if unknown or expired or resent:
        logger.warning(
            "Seller alerts sweep: %d interrupted, %d expired, %d queued again",
            unknown,
            expired,
            resent,
        )
    return {"unknown": unknown, "expired": expired, "resent": resent}
