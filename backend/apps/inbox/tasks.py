"""Inbox Celery tasks: dispatching queued messages to Meta and downloading inbound media.

Meta's 130429 (throughput reached) is the one error after which a message waits instead of
failing (``retry.py``): Meta did not accept it, so it goes back to ``queued`` with a
``SendWait`` row and is tried again after a growing wait, until its limit has passed. The state
lives in the database, not in a long Celery countdown: each retry is a countdown of at most 5
minutes (far below the broker's one-hour visibility timeout), and ``inbox.dispatch_waiting``, a
beat sweep every 15 seconds, dispatches any waiting message whose countdown was lost (a worker
restart leaves its unacknowledged tasks in the broker for an hour). Every run claims the message
``queued`` -> ``sending`` by a conditional update before calling Meta, so duplicate or
redelivered tasks send it once.

The number's send rate is booked per message (``limiter.reserve``): a message the limiter can't
send now gets its own slot and runs once more, at that slot, rather than polling.
"""

import copy
import logging
import mimetypes
import random
from datetime import datetime, timedelta
from functools import partial

from celery import shared_task
from django.core.exceptions import ObjectDoesNotExist
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.message_templates import services as template_services
from apps.whatsapp.client.errors import GraphAPIError, NetworkError

from . import holds, limiter, retry, sending, services
from .models import MediaAsset, Message, SendWait

logger = logging.getLogger(__name__)

Status = Message.Status

MAX_SEND_RETRIES = 3
SEND_RETRY_COUNTDOWNS = (5, 30, 120)
MAX_MEDIA_RETRIES = 5
NETWORK_UNKNOWN = "network_unknown"
MEDIA_UNAVAILABLE = "media_unavailable"
INVALID_RESPONSE = "invalid_response"
# Meta keeps uploaded media for 30 days; re-upload a little earlier.
MEDIA_REUSE_MAX_AGE = timedelta(days=25)
STUCK_SENDING_AFTER = timedelta(minutes=15)
ERROR_MESSAGE_MAX_LENGTH = 1000
# The sweep of waiting messages: rows per run, how late a row must be (its own countdown or
# Celery retry normally dispatches it on time, even behind a short backlog) and how long a
# dispatched row is left alone before it is dispatched again.
SWEEP_LIMIT = 500
SWEEP_GRACE = timedelta(seconds=30)
SWEEP_LEASE = timedelta(seconds=60)
# Retry countdowns stay far below the broker's visibility timeout (3600 s). A longer wait (a
# Retry-After above it) has no countdown: the sweep dispatches it when it is due.
MAX_RETRY_COUNTDOWN_SECONDS = 300.0
COUNTDOWN_SLACK_SECONDS = 0.5
# A limiter wait is never shorter than this (no tight re-poll loop).
MIN_LIMITER_WAIT_SECONDS = 0.25
# A limiter wait longer than this gets a wait row, so the sweep finds the message if its task is
# lost (a killed worker keeps unacknowledged tasks for an hour).
LIMITER_ROW_AFTER_SECONDS = 30.0
# A message's ``next_attempt_at`` is set this much before its countdown or Celery retry runs, so
# that run's claim never finds it "not due yet" by a few milliseconds.
DUE_TOLERANCE = timedelta(seconds=1)


def _claim(message_id) -> bool:
    """``queued`` -> ``sending``, unless the message is waiting and not due yet, or its owner
    holds or stops it (a paused or cancelled campaign, ``sending.StopRules``). The owner's status
    is read in the same statement as the claim, so a Pause racing a send gives either a send or
    a hold, never both."""
    now = timezone.now()
    not_due = SendWait.objects.filter(message_id=OuterRef("pk"), next_attempt_at__gt=now)
    claim = Message.objects.filter(pk=message_id, status=Status.QUEUED).filter(~Exists(not_due))
    for source, rules in sending.all_stop_rules().items():
        claim = claim.exclude(Q(source=source) & rules.stopped())
    return claim.update(status=Status.SENDING, updated_at=now) == 1


def _wait_of(message: Message) -> SendWait | None:
    try:
        return message.send_wait
    except ObjectDoesNotExist:
        return None


def _end_wait(message: Message) -> None:
    SendWait.objects.filter(message_id=message.pk).delete()


def _dispatch_later(message_id, countdown: float) -> None:
    """Dispatch again after ``countdown`` seconds, on commit. Waits beyond
    ``MAX_RETRY_COUNTDOWN_SECONDS`` get no task: the sweep dispatches them when due."""
    if countdown > MAX_RETRY_COUNTDOWN_SECONDS:
        return
    countdown = min(MAX_RETRY_COUNTDOWN_SECONDS, max(0.0, countdown) + COUNTDOWN_SLACK_SECONDS)
    transaction.on_commit(
        partial(dispatch_message.apply_async, args=[str(message_id)], countdown=countdown),
        robust=True,
    )


def _release(message: Message, *, countdown: float | None = None) -> None:
    """Give a claimed message back to the queue (it will be claimed again by a retry). A waiting
    message's ``next_attempt_at`` moves to that retry (``countdown`` seconds from now), in the
    same transaction, so the sweep never starts a second chain beside it."""
    now = timezone.now()
    with transaction.atomic():
        Message.objects.filter(pk=message.pk, status=Status.SENDING).update(
            status=Status.QUEUED, updated_at=now
        )
        if countdown is not None and _wait_of(message) is not None:
            due = now + timedelta(seconds=max(0.0, countdown)) - DUE_TOLERANCE
            SendWait.objects.filter(message_id=message.pk).update(
                next_attempt_at=max(due, now), lease_until=None, updated_at=now
            )


def _fail(message: Message, code: str, detail: str) -> bool:
    now = timezone.now()
    updated = Message.objects.filter(pk=message.pk, status=Status.SENDING).update(
        status=Status.FAILED,
        error_code=str(code)[:64],
        error_message=str(detail or "")[:ERROR_MESSAGE_MAX_LENGTH],
        failed_at=now,
        updated_at=now,
    )
    if updated:
        _end_wait(message)
        message.refresh_from_db()
        services.emit_delivery_updated(message, occurred_at=now)
    return bool(updated)


def _graph_error_code(exc: GraphAPIError) -> str:
    return str(exc.code) if exc.code is not None else "graph_error"


def _limit_minutes(message: Message) -> int:
    """The message's limit in minutes (``retry.retry_limit``), without any held time."""
    return max(1, round(retry.retry_limit(message).total_seconds() / 60))


def _gave_up(message: Message, wait: SendWait | None, detail: str = "") -> str:
    """Fail a waiting message with 130429 once its limit has passed."""
    text = (
        f"Not sent: Meta's speed limit was still reached after {_limit_minutes(message)} minutes "
        "of retries."
    )
    _fail(message, retry.WAITING_ERROR_CODE, f"{detail} {text}".strip() if detail else text)
    return Status.FAILED


def _not_in_time(message: Message, wait: SendWait, *, queue: bool = False) -> str:
    """A wall-clock limit (one-time password, inbox reply) passed before the message could go
    out: 130429 when Meta refused this message before, else ``not_sent_in_time``."""
    if wait.attempts > 0:
        if queue:
            _fail(message, retry.WAITING_ERROR_CODE, retry.QUEUE_TOO_LONG_TEXT)
            return Status.FAILED
        return _gave_up(message, wait)
    _fail(message, retry.NOT_IN_TIME_CODE, retry.NOT_IN_TIME_TEXT)
    return Status.FAILED


def _too_late(message: Message, wait: SendWait) -> str:
    """A waiting message whose next try came too long after its time ran out (workers down)."""
    code = retry.WAITING_ERROR_CODE if wait.attempts > 0 else retry.NOT_IN_TIME_CODE
    _fail(message, code, retry.TOO_LATE_TEXT)
    return Status.FAILED


def _deadline(message: Message, wait: SendWait, now: datetime) -> datetime:
    """The wait's deadline now. While a hold lasts (``holds``), a limit that pauses while held
    (``retry.limit_pauses_while_held``) moves on with the clock; a one-time password's doesn't."""
    if wait.held_since is not None and retry.limit_pauses_while_held(message):
        return wait.deadline + max(timedelta(0), now - wait.held_since)
    return wait.deadline


def _ensure_wait(message: Message, now: datetime, next_attempt_at: datetime) -> SendWait:
    """A wait row for a message that has none (a long limiter wait), so the sweep finds it if
    its task is lost."""
    wait, _ = SendWait.objects.update_or_create(
        message=message,
        defaults={"next_attempt_at": next_attempt_at, "lease_until": None},
        create_defaults={
            "workspace_id": message.workspace_id,
            "first_limited_at": now,
            "deadline": now + retry.retry_limit(message),
            "attempts": 0,
            "next_attempt_at": next_attempt_at,
        },
    )
    return wait


def _wait_or_fail(message: Message, exc: GraphAPIError) -> str:
    """Meta refused the message (130429): it did not accept it. Slow the number down and wait,
    or fail with 130429 once the message's limit (``retry.retry_limit``) has passed."""
    limiter.slow_down(message.conversation.phone_number.phone_number_id)
    now = timezone.now()
    wait = _wait_of(message)
    if wait is not None and now >= wait.deadline:
        return _gave_up(message, wait, exc.message)
    first_limited_at = wait.first_limited_at if wait is not None else now
    deadline = wait.deadline if wait is not None else now + retry.retry_limit(message)
    attempts = (wait.attempts if wait is not None else 0) + 1
    delay = retry.backoff_seconds(attempts, retry_after=exc.retry_after)
    next_attempt_at = min(now + timedelta(seconds=delay), deadline)
    entering = message.error_code != retry.WAITING_ERROR_CODE
    with transaction.atomic():
        SendWait.objects.update_or_create(
            message=message,
            defaults={
                "attempts": attempts,
                "next_attempt_at": next_attempt_at,
                "lease_until": None,
            },
            create_defaults={
                "workspace_id": message.workspace_id,
                "first_limited_at": first_limited_at,
                "deadline": deadline,
                "attempts": attempts,
                "next_attempt_at": next_attempt_at,
            },
        )
        updated = Message.objects.filter(pk=message.pk, status=Status.SENDING).update(
            status=Status.QUEUED,
            error_code=retry.WAITING_ERROR_CODE,
            error_message=retry.WAITING_TEXT,
            updated_at=now,
        )
        if updated and entering:
            # Each time it starts waiting: the inbox and the campaign recipient show "Waiting".
            message.status = Status.QUEUED
            message.error_code = retry.WAITING_ERROR_CODE
            message.error_message = retry.WAITING_TEXT
            services.emit_delivery_updated(message, occurred_at=now)
        if updated:
            _dispatch_later(message.pk, (next_attempt_at - now).total_seconds())
    logger.info(
        "Message %s waits %.1fs after Meta's 130429 (attempt %d)", message.pk, delay, attempts
    )
    return Status.QUEUED


def _check_waiting(message: Message, wait: SendWait) -> str | None:
    """Before a message with a wait row is sent: has its time run out? Returns the outcome, or
    None to send now. A hold that is still on the row ends here (the claim found its campaign
    no longer paused), and its time is added to a limit that pauses while held."""
    now = timezone.now()
    deadline = _deadline(message, wait, now)
    late_by = now - deadline
    if not retry.limit_pauses_while_held(message) and late_by > retry.WALL_CLOCK_TOLERANCE:
        return _not_in_time(message, wait)
    if late_by > retry.TOO_LATE_AFTER:
        return _too_late(message, wait)
    if wait.held_since is not None:
        wait.deadline, wait.held_since = deadline, None
        SendWait.objects.filter(pk=wait.pk).update(
            deadline=deadline, held_since=None, updated_at=now
        )
    return None


def _retry_or_fail(task, message: Message, exc: GraphAPIError) -> str:
    if retry.is_refused_for_speed(exc):
        return _wait_or_fail(message, exc)
    if exc.retryable and task.request.retries < task.max_retries:
        index = min(task.request.retries, len(SEND_RETRY_COUNTDOWNS) - 1)
        countdown = exc.retry_after or SEND_RETRY_COUNTDOWNS[index]
        _release(message, countdown=countdown)
        raise task.retry(exc=exc, countdown=countdown)
    _fail(message, _graph_error_code(exc), exc.message or type(exc).__name__)
    return Status.FAILED


def _limiter_wait(reservation: limiter.Reservation) -> float:
    """Seconds until the next run for a message the limiter can't send now: its booked slot, or
    past the booking horizon a jittered few minutes (at least ``MIN_LIMITER_WAIT_SECONDS``)."""
    wait = reservation.wait
    if not reservation.reserved:
        wait = random.uniform(wait, min(MAX_RETRY_COUNTDOWN_SECONDS, wait * 1.25))  # noqa: S311
    return max(MIN_LIMITER_WAIT_SECONDS, wait)


def _wait_for_limiter(message: Message, wait: SendWait | None, countdown: float) -> str:
    """The number can't send ``message`` yet: run it again after ``countdown`` seconds. Not past
    its deadline (a wall-clock one fails instead), and a long wait gets a row for the sweep."""
    now = timezone.now()
    next_attempt_at = now + timedelta(seconds=countdown)
    if wait is None and countdown > LIMITER_ROW_AFTER_SECONDS:
        wait = _ensure_wait(message, now, next_attempt_at - DUE_TOLERANCE)
    if wait is not None:
        deadline = _deadline(message, wait, now)
        wall_clock = not retry.limit_pauses_while_held(message)
        if next_attempt_at > deadline + (
            retry.WALL_CLOCK_TOLERANCE if wall_clock else timedelta(0)
        ):
            if wall_clock:
                return _not_in_time(message, wait, queue=True)
            _fail(message, retry.WAITING_ERROR_CODE, retry.QUEUE_TOO_LONG_TEXT)
            return Status.FAILED
    _release(message, countdown=countdown)
    try:
        dispatch_message.apply_async(args=[str(message.pk)], countdown=countdown)
    except Exception:  # the broker is unreachable: leave a row the sweep will find
        logger.exception("Could not schedule message %s again; the sweep will", message.pk)
        _ensure_wait(message, now, next_attempt_at - DUE_TOLERANCE)
    return Status.QUEUED


# ``_not_claimed`` asks the dispatch to try its claim once more (a Resume came between them).
CLAIM_AGAIN = "claim_again"


def _not_claimed(message_id) -> str | None:
    """The claim failed: the message is already claimed or done, not due yet, or its owner
    holds or stops it (``sending.StopRules``). A held message gets its hold row, a stopped one
    fails; both are decided under the owner's row lock, taken only when the owner's status
    says hold or stop, so the normal send path never waits on it."""
    message = (
        Message.objects.select_related("send_wait")
        .filter(pk=message_id, status=Status.QUEUED)
        .first()
    )
    rules = sending.stop_rules(message.source) if message is not None else None
    if rules is None:
        return None
    wait = _wait_of(message)
    now = timezone.now()
    due = wait is None or wait.next_attempt_at <= now
    status = rules.status(message)
    if status == sending.SEND:
        return CLAIM_AGAIN if due else None
    with transaction.atomic():
        status = rules.locked_status(message)
        if status == sending.SEND:
            return CLAIM_AGAIN if due else None  # resumed meanwhile: its release has run
        if not Message.objects.filter(pk=message.pk, status=Status.QUEUED).exists():
            return None
        if status == sending.STOP:
            holds.stop_queued([message.pk], code=rules.stop_code, detail=rules.stop_detail)
            return Status.FAILED
        if wait is not None and wait.held_since is not None and not due:
            return Status.QUEUED  # already held (a duplicate task)
        holds.write_hold(message, now)
    return Status.QUEUED


@shared_task(bind=True, name="inbox.dispatch_message", max_retries=MAX_SEND_RETRIES)
def dispatch_message(self, message_id: str) -> str | None:
    """Send one queued message. Safe to run more than once: only the claimant sends."""
    if not _claim(message_id):
        outcome = _not_claimed(message_id)
        if outcome != CLAIM_AGAIN:
            if outcome is None:
                logger.info("Message %s is not queued or not due; skipping dispatch", message_id)
            return outcome
        if not _claim(message_id):
            return None
    message = Message.objects.select_related(
        "workspace",
        "conversation__contact",
        "conversation__phone_number__waba",
        "template",
        "media_asset",
        "send_wait",
    ).get(pk=message_id)
    phone = message.conversation.phone_number

    try:
        sending.check_dispatch_policy(message)
    except sending.SendPolicyError as exc:
        _fail(message, exc.default_code, str(exc.detail))
        return Status.FAILED

    send_wait = _wait_of(message)
    if send_wait is not None and (outcome := _check_waiting(message, send_wait)) is not None:
        return outcome

    reservation = limiter.reserve(phone.phone_number_id, str(message.pk))
    if reservation.wait > 0:
        return _wait_for_limiter(message, send_wait, _limiter_wait(reservation))

    client = template_services.client_for(phone.waba)
    body = copy.deepcopy(message.payload)
    body["to"] = message.conversation.contact.wa_id

    if message.type in Message.MEDIA_TYPES:
        try:
            media_id = _meta_media_id(message.media_asset, phone.phone_number_id, client)
        except MediaUnavailable as exc:
            _fail(message, MEDIA_UNAVAILABLE, str(exc))
            return Status.FAILED
        except GraphAPIError as exc:  # nothing was sent yet, so network errors are retryable
            return _retry_or_fail(self, message, exc)
        body.setdefault(message.type, {})["id"] = media_id
    elif message.type == Message.Type.TEMPLATE and sending.has_pending_header_media(body):
        # The template's header file: uploaded once per sending number, then reused.
        try:
            media_id = _meta_media_id(message.media_asset, phone.phone_number_id, client)
        except MediaUnavailable as exc:
            _fail(message, MEDIA_UNAVAILABLE, f"The header file can't be sent: {exc}")
            return Status.FAILED
        except GraphAPIError as exc:
            return _retry_or_fail(self, message, exc)
        sending.fill_header_media_id(body, media_id)

    blocked, error, response = _send_unless_access_ended(message, client, phone, body)
    if blocked is not None:
        _fail(message, blocked.default_code, str(blocked.detail))
        return Status.FAILED
    if isinstance(error, NetworkError):
        # The request may have reached Meta: retrying could send the message twice.
        _fail(
            message, NETWORK_UNKNOWN, f"Network error while sending; delivery is unknown. {error}"
        )
        return Status.FAILED
    if error is not None:
        if message.media_asset_id and error.code in MEDIA_ID_ERROR_CODES:
            # Meta no longer knows the cached media id (expired or deleted): upload it again.
            forget_media_id(message.media_asset_id, phone.phone_number_id)
            if self.request.retries < self.max_retries:
                _release(message, countdown=SEND_RETRY_COUNTDOWNS[0])
                raise self.retry(exc=error, countdown=SEND_RETRY_COUNTDOWNS[0])
        return _retry_or_fail(self, message, error)

    wamid = _wamid(response)
    now = timezone.now()
    if not wamid:
        _fail(message, INVALID_RESPONSE, "Meta accepted the request but returned no message id.")
        return Status.FAILED
    updated = Message.objects.filter(pk=message.pk, status=Status.SENDING).update(
        wamid=wamid,
        status=Status.SENT,
        sent_at=now,
        error_code="",
        error_message="",
        updated_at=now,
    )
    if updated:
        _end_wait(message)
        message.refresh_from_db()
        services.emit_delivery_updated(message, occurred_at=now)
    return Status.SENT


def _send_unless_access_ended(message: Message, client, phone, body):
    """Call Meta while holding a shared lock on the workspace's subscription row, after checking
    it again under that lock (billing-paid-trial.md, "When access ends"). Ending access updates
    the row, so it waits until this send is done, and every send after it sees the ended status:
    no message reaches Meta after access ended. Returns ``(blocked, error, response)``; nothing
    is written inside the lock, so a retry or failure is recorded after it is released."""
    with transaction.atomic():
        try:
            sending.check_stored_message_locked(message)
        except sending.SendPolicyError as exc:
            return exc, None, None
        try:
            return None, None, client.send_message(phone.phone_number_id, body)
        except GraphAPIError as exc:
            return None, exc, None


def _wamid(response) -> str | None:
    try:
        wamid = response["messages"][0]["id"]
    except (KeyError, IndexError, TypeError):
        return None
    return str(wamid) if wamid else None


class MediaUnavailable(Exception):
    pass


# Meta's media errors for a media id it can't use (131053 media upload error, 131052 media
# download error): the cached id is dropped and the file uploaded again on the retry.
MEDIA_ID_ERROR_CODES = frozenset({131052, 131053})


def _cached_media_id(asset: MediaAsset, phone_number_id: str, now) -> str | None:
    """A fresh Meta media id of ``asset`` on ``phone_number_id``, or None."""
    entry = (asset.meta_uploads or {}).get(phone_number_id)
    if isinstance(entry, dict) and entry.get("id"):
        uploaded_at = parse_datetime(str(entry.get("at") or ""))
        if uploaded_at and now - uploaded_at < MEDIA_REUSE_MAX_AGE:
            return str(entry["id"])
    # Rows written before ``meta_uploads`` keep one id in the old columns.
    if (
        asset.meta_media_id
        and asset.meta_phone_number_id == phone_number_id
        and asset.meta_uploaded_at
        and now - asset.meta_uploaded_at < MEDIA_REUSE_MAX_AGE
    ):
        return asset.meta_media_id
    return None


def forget_media_id(asset_id, phone_number_id: str) -> None:
    """Drop the cached Meta media id of one file on one number (Meta no longer accepts it)."""
    with transaction.atomic():
        asset = MediaAsset.objects.select_for_update().filter(pk=asset_id).first()
        if asset is None:
            return
        uploads = dict(asset.meta_uploads or {})
        uploads.pop(phone_number_id, None)
        fields = {"meta_uploads": uploads or None, "updated_at": timezone.now()}
        if asset.meta_phone_number_id == phone_number_id:
            fields.update(meta_media_id="", meta_phone_number_id="", meta_uploaded_at=None)
        MediaAsset.objects.filter(pk=asset.pk).update(**fields)


def _meta_media_id(asset: MediaAsset | None, phone_number_id: str, client) -> str:
    """Meta media id for ``asset`` on ``phone_number_id``, uploading when there is no fresh one.

    Ids are cached per number. The upload happens under a lock on the asset's row, so a campaign
    whose messages dispatch at the same time uploads the file once per number: the others wait
    and reuse that media id."""
    if asset is None:
        raise MediaUnavailable("The media file was deleted.")
    if cached := _cached_media_id(asset, phone_number_id, timezone.now()):
        return cached
    with transaction.atomic():
        locked = MediaAsset.objects.select_for_update().filter(pk=asset.pk).first()
        if locked is None:
            raise MediaUnavailable("The media file was deleted.")
        now = timezone.now()
        if cached := _cached_media_id(locked, phone_number_id, now):
            return cached
        if not locked.file:
            raise MediaUnavailable("The media file is missing.")
        try:
            with locked.file.open("rb") as handle:
                content = handle.read()
        except OSError as exc:
            raise MediaUnavailable("The media file could not be read.") from exc
        response = client.upload_media(
            phone_number_id,
            content=content,
            mime_type=locked.mime_type,
            filename=locked.file_name,
        )
        media_id = str(response.get("id") or "")
        if not media_id:
            raise MediaUnavailable("Meta returned no media id for the upload.")
        uploads = dict(locked.meta_uploads or {})
        uploads[phone_number_id] = {"id": media_id, "at": now.isoformat()}
        fields = {"meta_uploads": uploads, "updated_at": now}
        if not locked.meta_media_id or locked.meta_phone_number_id == phone_number_id:
            # Old code still reads these columns during a rolling deploy.
            fields.update(
                meta_media_id=media_id, meta_phone_number_id=phone_number_id, meta_uploaded_at=now
            )
        MediaAsset.objects.filter(pk=locked.pk).update(**fields)
        return media_id


@shared_task(bind=True, name="inbox.download_media", max_retries=MAX_MEDIA_RETRIES)
def download_media(self, message_id: str) -> str | None:
    """Store an inbound message's media file. Meta's media URLs expire, so run promptly."""
    message = (
        Message.objects.select_related("conversation__phone_number__waba")
        .filter(pk=message_id)
        .first()
    )
    if message is None or message.file or not message.media_id:
        return None
    waba = message.conversation.phone_number.waba
    if not template_services.is_connected(waba):
        logger.info("Skipping media download for %s: account not connected", message.pk)
        return None
    client = template_services.client_for(waba)
    try:
        info = client.get_media(message.media_id)
        content = client.download_media(info["url"])
    except GraphAPIError as exc:
        if exc.retryable and self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=30 * 2**self.request.retries) from exc
        logger.warning("Media download for message %s failed: %s", message.pk, exc)
        return None
    except (KeyError, TypeError):
        logger.warning("Media info for message %s has no URL", message.pk)
        return None

    mime_type = message.mime_type or str(info.get("mime_type") or "")
    extension = mimetypes.guess_extension(mime_type.split(";")[0].strip()) or ""
    name = message.file_name or f"{message.media_id}{extension}"
    message.file.save(name, ContentFile(content), save=False)
    updated = Message.objects.filter(pk=message.pk, file="").update(
        file=message.file.name,
        size=len(content),
        mime_type=mime_type,
        updated_at=timezone.now(),
    )
    if not updated:  # another run stored it first
        message.file.storage.delete(message.file.name)
        return None
    return message.file.name


@shared_task(name="inbox.fail_stuck_messages")
def fail_stuck_messages() -> int:
    """Mark messages stuck in ``sending`` (worker died mid-send) as failed with
    ``network_unknown``: Meta may or may not have received them, so they are not resent."""
    cutoff = timezone.now() - STUCK_SENDING_AFTER
    count = 0
    for message in Message.objects.filter(status=Status.SENDING, updated_at__lt=cutoff)[:500]:
        count += _fail(message, NETWORK_UNKNOWN, "Sending was interrupted; delivery is unknown.")
    if count:
        logger.warning("Marked %d stuck messages as failed", count)
    return count


@shared_task(name="inbox.dispatch_waiting")
def dispatch_waiting() -> int:
    """Dispatch messages waiting after Meta's 130429 whose own countdown didn't run (a worker
    restart keeps unacknowledged tasks in the broker for an hour). Every 15 seconds; a constant
    number of queries per run, at most ``SWEEP_LIMIT`` rows.

    A row is leased (``lease_until``, committed before the dispatch task is queued) so the next
    runs leave it alone while its task is on the way; if that task is lost too, the lease ends
    and a later run dispatches it again. ``dispatch_message`` claims the message with a
    conditional update, so a message dispatched twice is sent once. A row whose message is no
    longer queued or sending (sent, failed; or sent by older code during a deploy) is deleted
    without sending.

    First, the safety net for held messages (``holds.release_orphans``): held rows whose
    campaign is no longer paused are released, those of a cancelled campaign are stopped.
    Held rows themselves come due only every 30 minutes, when their claim holds them again.
    Returns the number of messages dispatched by the due step."""
    holds.release_orphans()
    now = timezone.now()
    free = Q(lease_until__isnull=True) | Q(lease_until__lt=now)
    with transaction.atomic():
        rows = list(
            SendWait.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(free, next_attempt_at__lte=now - SWEEP_GRACE)
            .order_by("next_attempt_at")
            .values_list("pk", "message_id", "message__status")[:SWEEP_LIMIT]
        )
        finished = [pk for pk, _, status in rows if status not in (Status.QUEUED, Status.SENDING)]
        due = {pk: message_id for pk, message_id, status in rows if status == Status.QUEUED}
        if finished:
            SendWait.objects.filter(pk__in=finished).delete()
        if due:
            SendWait.objects.filter(free, pk__in=list(due)).update(
                lease_until=now + SWEEP_LEASE, updated_at=now
            )
            for message_id in due.values():
                transaction.on_commit(partial(dispatch_message.delay, str(message_id)), robust=True)
    if due:
        logger.info("Dispatched %d messages waiting after Meta's speed limit", len(due))
    return len(due)
