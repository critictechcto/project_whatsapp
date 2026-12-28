"""Queue automation processing for messages the inbox stored.

Inbound customer messages are routed in the order of docs/contracts/flows.md ("Order of
handling"):

1. a tap on an opt-in button (``upc:consent:…``) goes to the consent handler;
2. a tap on a chatbot flow button or row (``upc:flow:…``) goes to the flow engine;
3. messages claimed by commerce stop here;
4-6. everything else goes to ``process_inbound``, which gives the message to a live flow session
   or a flow start trigger first and runs rules only when no flow took it.

An outbound message a person sent from the inbox hands a live flow session over to the team.
"""

from functools import partial

from django.db import transaction
from django.dispatch import receiver

from apps.message_templates import services as template_services
from common.commerce import is_claimed_by_commerce
from common.events import MessageRecorded, message_recorded

from . import consent
from .flows import engine as flow_engine
from .models import AutomationRule, Flow, FlowVersion
from .tasks import (
    end_flow_for_manual_reply,
    handle_consent_reply,
    handle_flow_reply,
    process_inbound,
)

INBOUND = "inbound"
OUTBOUND = "outbound"
INBOX = "inbox"


@receiver(message_recorded, dispatch_uid="automations.on_message_recorded")
def on_message_recorded(sender, event: MessageRecorded, **kwargs) -> None:
    """Only customer messages trigger automations. Outbound messages, including the ones
    automations send themselves, are ignored so rules and flows can't loop. Messages commerce
    answers (carts, ``upc:`` replies, store keywords) are skipped so a buyer never gets two
    replies; no run is recorded. Redelivered events are safe: the tasks are idempotent."""
    if event.direction == OUTBOUND:
        if event.source == INBOX and flow_engine.has_live_session(event.conversation_id):
            transaction.on_commit(
                partial(
                    end_flow_for_manual_reply.delay,
                    str(event.conversation_id),
                    str(event.message_id),
                )
            )
        return
    if event.direction != INBOUND or event.source != INBOUND:
        return
    if consent.parse(event.reply_id) is not None:
        # A tap on an opt-in button: recorded and answered by the consent handler, not by rules.
        transaction.on_commit(
            partial(handle_consent_reply.delay, str(event.message_id), event.reply_id)
        )
        return
    if flow_engine.parse_tap(event.reply_id) is not None:
        # A tap on a flow button or list row: only the session that sent it may answer.
        transaction.on_commit(
            partial(handle_flow_reply.delay, str(event.message_id), event.reply_id)
        )
        return
    if is_claimed_by_commerce(event):
        return
    transaction.on_commit(
        partial(
            process_inbound.delay,
            str(event.message_id),
            is_first_inbound=event.is_first_inbound,
            contact_created=event.contact_created,
        )
    )


@receiver(template_services.media_in_use, dispatch_uid="automations.media_in_use")
def media_in_use_by_automations(sender, workspace_id, asset_ids, **kwargs) -> set[str]:
    """Files in rule actions, flow drafts and every published flow version are in use."""
    used: set[str] = set()
    sources = (
        AutomationRule.objects.filter(workspace_id=workspace_id).values_list("actions", flat=True),
        Flow.objects.filter(workspace_id=workspace_id).values_list("draft_graph", flat=True),
        FlowVersion.objects.filter(workspace_id=workspace_id).values_list("graph", flat=True),
    )
    for values in sources:
        used |= template_services.ids_mentioned(values.iterator(), asset_ids)
    return used
