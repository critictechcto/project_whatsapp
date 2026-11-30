"""Automation Celery tasks."""

from celery import shared_task
from django.db import OperationalError

from . import consent, engine
from .flows import engine as flow_engine


@shared_task(
    name="automations.process_inbound",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=3,
)
def process_inbound(
    message_id: str,
    is_first_inbound: bool | None = None,
    contact_created: bool | None = None,
) -> int:
    """Give an inbound message to chatbot flows, then (when no flow took it) evaluate automation
    rules. Idempotent: safe to run repeatedly.

    Returns the number of matched rules.
    """
    runs = engine.process_inbound(
        message_id, is_first_inbound=is_first_inbound, contact_created=contact_created
    )
    return len(runs)


@shared_task(
    name="automations.handle_consent_reply",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=3,
)
def handle_consent_reply(message_id: str, reply_id: str) -> str | None:
    """Record a tap on an opt-in button and reply. Idempotent: safe to run repeatedly."""
    return consent.handle_reply(message_id, reply_id)


@shared_task(
    name="automations.handle_flow_reply",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=3,
)
def handle_flow_reply(message_id: str, reply_id: str) -> bool:
    """A tap on a chatbot flow button or list row. Idempotent: safe to run repeatedly."""
    return flow_engine.handle_tap(message_id, reply_id)


@shared_task(
    name="automations.end_flow_for_manual_reply",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=3,
)
def end_flow_for_manual_reply(conversation_id: str, message_id: str) -> bool:
    """A person replied from the inbox: the conversation's live flow session is handed over."""
    return flow_engine.end_for_manual_reply(conversation_id, message_id)


@shared_task(name="automations.resume_flow_waits")
def resume_flow_waits() -> int:
    """Beat, every minute: resume flow sessions whose wait or reply deadline has passed."""
    return flow_engine.resume_due_sessions()


@shared_task(name="automations.expire_flow_sessions")
def expire_flow_sessions() -> int:
    """Beat, every 5 minutes: end flow sessions that saw no activity for the flow's timeout."""
    return flow_engine.expire_sessions()
