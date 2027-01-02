"""Inbox Celery tasks: dispatching queued messages to Meta and downloading inbound media."""

import copy
import logging
import mimetypes
from datetime import timedelta

from celery import shared_task
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.message_templates import services as template_services
from apps.whatsapp.client.errors import (
    GraphAPIError,
    NetworkError,
    NeverSentError,
    UnknownOutcomeError,
)

from . import limiter, sending, services
from .models import MediaAsset, Message

logger = logging.getLogger(__name__)

Status = Message.Status

MAX_SEND_RETRIES = 3
SEND_RETRY_COUNTDOWNS = (5, 30, 120)
MAX_MEDIA_RETRIES = 5
# "Not confirmed" (wave-2.md "Not confirmed", ``Message.NOT_CONFIRMED_ERROR_CODES``):
# Meta may have accepted the send, so it is never sent again by itself. ``network_unknown``: no
# answer, or a 5xx without a Graph error code; ``invalid_response``: a success without a message
# id; ``meta_unconfirmed``: Meta answered the send with a code in ``UNCLEAR_META_CODES``.
NETWORK_UNKNOWN = "network_unknown"
MEDIA_UNAVAILABLE = "media_unavailable"
INVALID_RESPONSE = "invalid_response"
META_UNCONFIRMED = "meta_unconfirmed"
# Meta error codes after which a send is "Not confirmed" instead of retried. Code 1 reads
# "Invalid request or possible server error." in Meta's error code reference (checked 2 January
# 2027), which doesn't say the message wasn't accepted. 131000, 2, 131016 and 133004 stay retried.
# Stored as ``meta_unconfirmed`` (Meta's code stays in the error text), so a code 1 that a status
# webhook reports later, for a message Meta did accept, stays a plain failure with code 1.
UNCLEAR_META_CODES = frozenset({1})
# Failed, but nothing reached Meta or Meta refused it, so it is safe to send again:
# ``not_sent_connection``: the request never left UpChatz (``NeverSentError``), after the retries;
# ``graph_refused``: Meta answered 4xx or 429 without an error code (a refusal);
# ``not_sent_error``: a Graph error raised before any request (no HTTP status, no code);
# ``media_upload_failed``: the message's file or header file couldn't be uploaded without a clear
# code (an unclear upload answer only means the file may be on Meta; the message wasn't sent).
NOT_SENT_CONNECTION = "not_sent_connection"
GRAPH_REFUSED = "graph_refused"
NOT_SENT_ERROR = "not_sent_error"
MEDIA_UPLOAD_FAILED = "media_upload_failed"
# Meta keeps uploaded media for 30 days; re-upload a little earlier.
MEDIA_REUSE_MAX_AGE = timedelta(days=25)
STUCK_SENDING_AFTER = timedelta(minutes=15)
ERROR_MESSAGE_MAX_LENGTH = 1000


def _claim(message_id) -> bool:
    return (
        Message.objects.filter(pk=message_id, status=Status.QUEUED).update(
            status=Status.SENDING, updated_at=timezone.now()
        )
        == 1
    )


def _release(message: Message) -> None:
    """Give a claimed message back to the queue (it will be claimed again by a retry)."""
    Message.objects.filter(pk=message.pk, status=Status.SENDING).update(
        status=Status.QUEUED, updated_at=timezone.now()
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
        message.refresh_from_db()
        services.emit_delivery_updated(message, occurred_at=now)
    return bool(updated)


def _graph_error_code(exc: GraphAPIError) -> str:
    if isinstance(exc, NeverSentError):
        return NOT_SENT_CONNECTION
    if exc.code is not None:
        return str(exc.code)
    status = exc.http_status
    if status is None:
        return NOT_SENT_ERROR
    if 400 <= status < 500:
        return GRAPH_REFUSED
    return "graph_error"


def _outcome_unknown(error: GraphAPIError) -> bool:
    """Whether Meta may have accepted a send that raised ``error``: no answer or an unclear one.
    A request that never left UpChatz (``NeverSentError``) is not unknown: it is retried."""
    if isinstance(error, NeverSentError):
        return False
    return isinstance(error, NetworkError | UnknownOutcomeError) or error.code in UNCLEAR_META_CODES


def _unknown_code(error: GraphAPIError) -> str:
    """The "Not confirmed" code of ``error``: ``meta_unconfirmed`` when Meta gave an unclear code,
    else whether Meta answered with a success (``invalid_response``) or not at all
    (``network_unknown``)."""
    if error.code is not None:
        return META_UNCONFIRMED
    status = error.http_status
    if isinstance(error, UnknownOutcomeError) and status is not None and 200 <= status < 300:
        return INVALID_RESPONSE
    return NETWORK_UNKNOWN


def _retry_or_fail(task, message: Message, exc: GraphAPIError) -> str:
    if exc.retryable and task.request.retries < task.max_retries:
        _release(message)
        index = min(task.request.retries, len(SEND_RETRY_COUNTDOWNS) - 1)
        countdown = exc.retry_after or SEND_RETRY_COUNTDOWNS[index]
        raise task.retry(exc=exc, countdown=countdown)
    _fail(message, _graph_error_code(exc), exc.message or type(exc).__name__)
    return Status.FAILED


def _upload_retry_or_fail(task, message: Message, exc: GraphAPIError) -> str:
    """A media or header file upload failed before the message was sent. Retried like a send
    error (``_retry_or_fail``); once the retries run out, an upload with no clear code fails with
    ``media_upload_failed``, never a "Not confirmed" code: the message itself never left."""
    unclear = not isinstance(exc, NeverSentError) and (
        exc.code is None or exc.code in UNCLEAR_META_CODES
    )
    if unclear and not (exc.retryable and task.request.retries < task.max_retries):
        _fail(
            message,
            MEDIA_UPLOAD_FAILED,
            f"The file couldn't be uploaded to Meta, so the message wasn't sent. {exc}",
        )
        return Status.FAILED
    return _retry_or_fail(task, message, exc)


@shared_task(bind=True, name="inbox.dispatch_message", max_retries=MAX_SEND_RETRIES)
def dispatch_message(self, message_id: str) -> str | None:
    """Send one queued message. Safe to run more than once: only the claimant sends."""
    if not _claim(message_id):
        logger.info("Message %s is not queued; skipping dispatch", message_id)
        return None
    message = Message.objects.select_related(
        "workspace",
        "conversation__contact",
        "conversation__phone_number__waba",
        "template",
        "media_asset",
    ).get(pk=message_id)
    phone = message.conversation.phone_number

    try:
        sending.check_dispatch_policy(message)
    except sending.SendPolicyError as exc:
        _fail(message, exc.default_code, str(exc.detail))
        return Status.FAILED

    wait = limiter.get_limiter().acquire(phone.phone_number_id)
    if wait > 0:
        _release(message)
        dispatch_message.apply_async(args=[message_id], countdown=wait)
        return Status.QUEUED

    try:
        client = template_services.client_for(phone.waba)
    except template_services.WabaNotConnected as exc:
        _fail(message, exc.default_code, "The WhatsApp account isn't connected; nothing was sent.")
        return Status.FAILED
    body = copy.deepcopy(message.payload)
    body["to"] = message.conversation.contact.wa_id

    if message.type in Message.MEDIA_TYPES:
        try:
            media_id = _meta_media_id(message.media_asset, phone.phone_number_id, client)
        except MediaUnavailable as exc:
            _fail(message, MEDIA_UNAVAILABLE, str(exc))
            return Status.FAILED
        except GraphAPIError as exc:  # nothing was sent yet, so network errors are retryable
            return _upload_retry_or_fail(self, message, exc)
        body.setdefault(message.type, {})["id"] = media_id
    elif message.type == Message.Type.TEMPLATE and sending.has_pending_header_media(body):
        # The template's header file: uploaded once per sending number, then reused.
        try:
            media_id = _meta_media_id(message.media_asset, phone.phone_number_id, client)
        except MediaUnavailable as exc:
            _fail(message, MEDIA_UNAVAILABLE, f"The header file can't be sent: {exc}")
            return Status.FAILED
        except GraphAPIError as exc:
            return _upload_retry_or_fail(self, message, exc)
        sending.fill_header_media_id(body, media_id)

    blocked, error, response = _send_unless_access_ended(message, client, phone, body)
    if blocked is not None:
        _fail(message, blocked.default_code, str(blocked.detail))
        return Status.FAILED
    if error is not None and _outcome_unknown(error):
        # The request may have reached Meta: retrying could send the message twice.
        _fail(
            message,
            _unknown_code(error),
            f"No clear answer from Meta; delivery is unknown. {error}",
        )
        return Status.FAILED
    if error is not None:
        if message.media_asset_id and error.code in MEDIA_ID_ERROR_CODES:
            # Meta no longer knows the cached media id (expired or deleted): upload it again.
            forget_media_id(message.media_asset_id, phone.phone_number_id)
            if self.request.retries < self.max_retries:
                _release(message)
                raise self.retry(exc=error, countdown=SEND_RETRY_COUNTDOWNS[0])
        return _retry_or_fail(self, message, error)

    wamid = _wamid(response)
    now = timezone.now()
    if not wamid:
        _fail(
            message,
            INVALID_RESPONSE,
            "Meta accepted the request but returned no message id; delivery is unknown.",
        )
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
        except Exception as exc:  # OSError locally, botocore errors on Spaces: nothing was sent
            logger.warning("Media file %s could not be read: %s", locked.pk, type(exc).__name__)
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
