"""Conversation operations (assign, close, reopen, notes, read receipts), inbox event helpers and
stored media files (uploads, template samples kept for senders).

Each operation sends a ``conversation.updated`` realtime frame on commit. Message frames
(``message.created``, ``message.status``) are sent by ``receivers.py`` from the inbox events.
"""

import logging
import mimetypes
import uuid
from collections.abc import Mapping
from datetime import datetime
from functools import partial

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.message_templates import services as template_services
from apps.tenants.models import Membership
from apps.whatsapp.client.errors import GraphAPIError
from common import events, realtime

from . import media
from .models import Conversation, ConversationNote, MediaAsset, Message

logger = logging.getLogger(__name__)

MAX_NOTE_LENGTH = 10_000


# --- Conversations ------------------------------------------------------------------------------


def get_or_create_conversation(workspace_id, contact, phone_number) -> tuple[Conversation, bool]:
    """The conversation for ``(contact, phone_number)``; safe under concurrent creation."""
    return Conversation.objects.get_or_create(
        workspace_id=workspace_id, contact=contact, phone_number=phone_number
    )


def notify_conversation_updated(conversation: Conversation) -> None:
    """Send a ``conversation.updated`` frame to the workspace once the transaction commits."""
    realtime.broadcast(
        conversation.workspace_id, "conversation.updated", {"conversation_id": conversation.pk}
    )


def _update(conversation: Conversation, **fields) -> Conversation:
    Conversation.objects.filter(pk=conversation.pk).update(**fields, updated_at=timezone.now())
    conversation.refresh_from_db()
    notify_conversation_updated(conversation)
    return conversation


def assign(conversation: Conversation, user_or_none, *, actor) -> Conversation:
    """Assign to a member of the conversation's workspace, or unassign with ``None``."""
    if (
        user_or_none is not None
        and not Membership.objects.filter(
            workspace_id=conversation.workspace_id, user=user_or_none
        ).exists()
    ):
        raise ValidationError({"assignee_id": ["The assignee must be a member of this workspace."]})
    return _update(conversation, assignee=user_or_none)


def close(conversation: Conversation, *, actor) -> Conversation:
    return _update(conversation, status=Conversation.Status.CLOSED)


def reopen(conversation: Conversation, *, actor) -> Conversation:
    return _update(conversation, status=Conversation.Status.OPEN)


def add_note(conversation: Conversation, body: str, *, author) -> ConversationNote:
    body = (body or "").strip()
    if not body:
        raise ValidationError({"body": ["This field may not be blank."]})
    if len(body) > MAX_NOTE_LENGTH:
        raise ValidationError(
            {"body": [f"Ensure this field has no more than {MAX_NOTE_LENGTH} characters."]}
        )
    note = ConversationNote.objects.create(
        workspace_id=conversation.workspace_id,
        conversation=conversation,
        author=author,
        body=body,
    )
    notify_conversation_updated(conversation)
    return note


def mark_read(conversation: Conversation, *, actor) -> Conversation:
    """Reset ``unread_count`` and send Meta a read receipt for the latest inbound message.

    The receipt is only sent when there were unread messages; Graph errors are logged, not raised.
    """
    with transaction.atomic():
        locked = Conversation.objects.select_for_update().get(pk=conversation.pk)
        had_unread = locked.unread_count > 0
        if had_unread:
            Conversation.objects.filter(pk=locked.pk).update(
                unread_count=0, updated_at=timezone.now()
            )
    if had_unread:
        notify_conversation_updated(conversation)
        _send_read_receipt(conversation)
    conversation.refresh_from_db()
    return conversation


def _send_read_receipt(conversation: Conversation) -> None:
    latest = (
        Message.objects.filter(
            conversation_id=conversation.pk,
            direction=Message.Direction.INBOUND,
            wamid__isnull=False,
        )
        .order_by(F("sent_at").desc(nulls_last=True), "-created_at")
        .first()
    )
    if latest is None:
        return
    phone = conversation.phone_number
    if not template_services.is_connected(phone.waba):
        return
    try:
        template_services.client_for(phone.waba).mark_read(phone.phone_number_id, latest.wamid)
    except GraphAPIError as exc:
        logger.info("Read receipt for message %s failed: %s", latest.pk, exc)


# --- Events -------------------------------------------------------------------------------------


def _emit_on_commit(signal, event) -> None:
    transaction.on_commit(lambda: events.emit(signal, event))


def emit_message_recorded(
    message: Message,
    conversation: Conversation,
    *,
    reply_id: str | None = None,
    is_first_inbound: bool = False,
    contact_created: bool = False,
) -> None:
    _emit_on_commit(
        events.message_recorded,
        events.MessageRecorded(
            workspace_id=message.workspace_id,
            message_id=message.pk,
            conversation_id=conversation.pk,
            contact_id=conversation.contact_id,
            phone_number_id=conversation.phone_number_id,
            direction=message.direction,
            source=message.source,
            source_ref=message.source_ref,
            type=message.type,
            text=message.text,
            reply_id=reply_id,
            wamid=message.wamid,
            is_first_inbound=is_first_inbound,
            contact_created=contact_created,
            created_at=message.created_at,
        ),
    )


def emit_delivery_updated(message: Message, *, occurred_at: datetime) -> None:
    _emit_on_commit(
        events.message_delivery_updated,
        events.MessageDeliveryUpdated(
            workspace_id=message.workspace_id,
            message_id=message.pk,
            conversation_id=message.conversation_id,
            source=message.source,
            source_ref=message.source_ref,
            status=message.status,
            error_code=message.error_code,
            occurred_at=occurred_at,
        ),
    )


# --- Stored media files -------------------------------------------------------------------------


def store_media_file(*, workspace, upload, mime_type: str, file_name: str, uploaded_by=None):
    """Keep ``upload`` (an already checked file) as a private workspace file to send later.

    Stored under a random name; the original name is kept for display only.
    """
    asset = MediaAsset(
        workspace=workspace,
        mime_type=mime_type,
        file_name=media.safe_file_name(file_name),
        size=upload.size,
        uploaded_by=uploaded_by,
    )
    extension = mimetypes.guess_extension(mime_type) or ""
    asset.file.save(f"{uuid.uuid4().hex}{extension}", upload, save=False)
    try:
        with transaction.atomic():
            asset.save()
    except Exception:
        asset.file.storage.delete(asset.file.name)
        raise
    return asset


def delete_media_file(asset: MediaAsset) -> None:
    """Delete a file's row, and the stored file once that commits (a rolled-back deletion keeps
    it). Callers check first that nothing refers to it."""
    name = asset.file.name
    storage = asset.file.storage
    asset.delete()
    if name:
        transaction.on_commit(partial(_delete_stored_file, storage, name))


def _delete_stored_file(storage, name: str) -> None:
    try:
        storage.delete(name)
    except Exception:
        # The row is gone; a leftover file in storage is harmless.
        logger.warning("Could not delete stored file %s", name, exc_info=True)


# --- Replies to interactive messages ------------------------------------------------------------


def interactive_reply_ids(payload: object) -> set[str]:
    """The button and list-row ids of an outbound interactive message's stored payload."""
    interactive = payload.get("interactive") if isinstance(payload, Mapping) else None
    action = interactive.get("action") if isinstance(interactive, Mapping) else None
    if not isinstance(action, Mapping):
        return set()
    ids: set[str] = set()
    for button in action.get("buttons") or ():
        reply = button.get("reply") if isinstance(button, Mapping) else None
        if isinstance(reply, Mapping) and isinstance(reply.get("id"), str):
            ids.add(reply["id"])
    for section in action.get("sections") or ():
        rows = section.get("rows") if isinstance(section, Mapping) else None
        for row in rows if isinstance(rows, list) else ():
            if isinstance(row, Mapping) and isinstance(row.get("id"), str):
                ids.add(row["id"])
    return ids


def tapped_interactive_message(message: Message, reply_id: str | None) -> Message | None:
    """The interactive message that inbound ``message`` (a tap) answers, when UpChatz sent it to
    the same contact in the same workspace and its buttons or list rows carry ``reply_id``.

    None when the tap has no reply context, or the message it replied to is another contact's,
    not interactive (a template, say) or without that id. Interactive messages are only built by
    UpChatz itself (``apps.inbox.interactive``), so a match shows the id came from UpChatz.
    """
    if not reply_id or not message.reply_to_wamid:
        return None
    replied_to = (
        Message.objects.filter(
            workspace_id=message.workspace_id,
            conversation__contact_id=message.conversation.contact_id,
            direction=Message.Direction.OUTBOUND,
            type=Message.Type.INTERACTIVE,
            wamid=message.reply_to_wamid,
        )
        .only("pk", "wamid", "payload", "source", "source_ref", "created_at")
        .first()
    )
    if replied_to is None or reply_id not in interactive_reply_ids(replied_to.payload):
        return None
    return replied_to


def inbound_reply_id(payload: object) -> str | None:
    """The tapped button or list-row id in an inbound message's stored Meta payload, if any."""
    if not isinstance(payload, Mapping):
        return None
    if payload.get("type") == "button":
        button = payload.get("button")
        value = button.get("payload") if isinstance(button, Mapping) else None
        return value if isinstance(value, str) else None
    body = payload.get("interactive")
    if not isinstance(body, Mapping) or body.get("type") not in ("button_reply", "list_reply"):
        return None
    reply = body.get(body["type"])
    value = reply.get("id") if isinstance(reply, Mapping) else None
    return value if isinstance(value, str) else None
