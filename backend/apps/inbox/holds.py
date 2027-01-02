"""Holding, releasing and stopping queued messages whose owner paused or cancelled them
(``sending.StopRules``; today only campaigns).

A held message stays ``queued`` with a ``SendWait`` row whose ``held_since`` is set and whose
``next_attempt_at`` is ``HOLD_CHECK_AFTER`` away: it isn't run again while held, except once in
that long while, when its claim finds it still held and holds it again. Resume releases every
held row of the campaign at once (:func:`release_held`), under the campaign's row lock; the sweep's
safety net (:func:`release_orphans`) releases held rows whose campaign is no longer paused and
stops those of a cancelled one.

Lock order, the same everywhere: the owner's row (the campaign, and the resend branch's root
campaign after it), then ``SendWait`` and message rows. Never a lock across a call to Meta.
"""

import logging
from collections.abc import Iterable
from datetime import timedelta
from functools import partial
from uuid import UUID

from django.db import transaction
from django.db.models import Case, Value, When
from django.utils import timezone

from . import retry, services
from .models import Message, SendWait

logger = logging.getLogger(__name__)

Status = Message.Status

# A held message is looked at again this rarely (a safety net; Resume releases it at once).
HOLD_CHECK_AFTER = timedelta(minutes=30)
# A released message's row is left to its own dispatch for this long before the sweep may.
RELEASE_LEASE = timedelta(seconds=60)
# Distinct owners the sweep's safety net reads per run.
ORPHAN_LIMIT = 50


def write_hold(message: Message, now) -> None:
    """Hold ``message`` (queued, not claimed). Call under the owner's row lock."""
    wait = SendWait.objects.filter(message_id=message.pk).first()
    if wait is None:
        SendWait.objects.create(
            workspace_id=message.workspace_id,
            message=message,
            first_limited_at=now,
            deadline=now + retry.retry_limit(message),
            attempts=0,
            next_attempt_at=now + HOLD_CHECK_AFTER,
            held_since=now,
        )
    else:
        SendWait.objects.filter(pk=wait.pk).update(
            held_since=wait.held_since or now,
            next_attempt_at=now + HOLD_CHECK_AFTER,
            lease_until=None,
            updated_at=now,
        )
    Message.objects.filter(pk=message.pk, status=Status.QUEUED).update(
        error_message=retry.HELD_TEXT, updated_at=now
    )


def released_deadline(row: SendWait, message: Message, now):
    """Held time doesn't count, except for one-time passwords (``limit_pauses_while_held``)."""
    if row.held_since is None or not retry.limit_pauses_while_held(message):
        return row.deadline
    return row.deadline + max(timedelta(0), now - row.held_since)


def release_held(*, workspace_id, source: str, source_ref: str) -> int:
    """Release the held messages of one owner exactly once: the rows are locked and their
    ``held_since`` cleared in one update, then each message is dispatched on commit. Call
    inside a transaction, after locking the owner's row."""
    from .tasks import dispatch_message

    now = timezone.now()
    rows = list(
        SendWait.objects.select_for_update(of=("self",))
        .select_related("message")
        .filter(
            workspace_id=workspace_id,
            held_since__isnull=False,
            message__source=source,
            message__source_ref=source_ref,
        )
    )
    if not rows:
        return 0
    for row in rows:
        row.deadline = released_deadline(row, row.message, now)
        row.held_since = None
        row.next_attempt_at = now
        row.lease_until = now + RELEASE_LEASE
        row.updated_at = now
    SendWait.objects.bulk_update(
        rows, ["deadline", "held_since", "next_attempt_at", "lease_until", "updated_at"]
    )
    ids = [row.message_id for row in rows]
    Message.objects.filter(pk__in=ids, error_message=retry.HELD_TEXT).update(
        error_message=Case(
            When(error_code=retry.WAITING_ERROR_CODE, then=Value(retry.WAITING_TEXT)),
            default=Value(""),
        ),
        updated_at=now,
    )
    for message_id in ids:
        transaction.on_commit(partial(dispatch_message.delay, str(message_id)), robust=True)
    return len(ids)


def stop_queued(message_ids: Iterable[UUID], *, code: str, detail: str) -> list[UUID]:
    """Fail the ones of ``message_ids`` that are still ``queued`` (never handed to Meta) and
    end their waits; ``sending`` ones are left to finish. Returns the ids stopped."""
    now = timezone.now()
    with transaction.atomic():
        messages = list(
            Message.objects.select_for_update(of=("self",)).filter(
                pk__in=list(message_ids), status=Status.QUEUED
            )
        )
        if not messages:
            return []
        ids = [message.pk for message in messages]
        Message.objects.filter(pk__in=ids, status=Status.QUEUED).update(
            status=Status.FAILED,
            error_code=code[:64],
            error_message=detail,
            failed_at=now,
            updated_at=now,
        )
        SendWait.objects.filter(message_id__in=ids).delete()
        for message in messages:
            message.status = Status.FAILED
            message.error_code = code[:64]
            message.error_message = detail
            message.failed_at = now
            services.emit_delivery_updated(message, occurred_at=now)
    return ids


def release_orphans() -> tuple[int, int]:
    """The sweep's safety net: held rows whose owner no longer holds them are released, and
    those of an owner that stopped them are stopped. One query for the owners and one per
    source for their statuses; then work only where something changed. Returns
    (released, stopped)."""
    from . import sending

    owners = list(
        SendWait.objects.filter(held_since__isnull=False)
        .order_by()
        .values_list("workspace_id", "message__source", "message__source_ref")
        .distinct()[:ORPHAN_LIMIT]
    )
    released = stopped = 0
    by_source: dict[str, list[tuple]] = {}
    for workspace_id, source, source_ref in owners:
        by_source.setdefault(source, []).append((workspace_id, source_ref))
    for source, refs in by_source.items():
        rules = sending.stop_rules(source)
        if rules is None:
            continue
        statuses = rules.statuses(refs)
        for workspace_id, source_ref in refs:
            status = statuses.get((workspace_id, source_ref), sending.SEND)
            if status == sending.HOLD:
                continue
            if status == sending.STOP:
                ids = list(
                    SendWait.objects.filter(
                        workspace_id=workspace_id,
                        held_since__isnull=False,
                        message__source=source,
                        message__source_ref=source_ref,
                    ).values_list("message_id", flat=True)
                )
                stopped += len(stop_queued(ids, code=rules.stop_code, detail=rules.stop_detail))
                continue
            with transaction.atomic():
                released += release_held(
                    workspace_id=workspace_id, source=source, source_ref=source_ref
                )
    if released or stopped:
        logger.warning("Held messages: the sweep released %d and stopped %d", released, stopped)
    return released, stopped
