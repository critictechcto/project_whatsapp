"""A read-only check of past WhatsApp-button opt-ins (``manage.py audit_button_consents``).

Each marketing opt-in with source ``whatsapp_button`` should come from a customer's tap on an
opt-in request UpChatz sent them: the tap (the inbound message with the event's ``wamid``) replied
to an interactive message sent to the same contact, before the event, whose buttons carry the
tapped id. This module classifies every such event and changes nothing.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from apps.inbox import services as inbox_services
from apps.inbox.models import Message

from .models import ConsentEvent

MATCHED = "matched"
# No inbound message with the event's wamid for this contact.
TAP_NOT_FOUND = "tap_not_found"
# The tap replied to no message (a chatbot flow also accepts a typed answer).
NO_REPLY_CONTEXT = "no_reply_context"
# The tap replied to a message that isn't an interactive message UpChatz sent this contact
# before the event with the tapped id (a template, say).
NOT_AN_OPT_IN_REQUEST = "not_an_opt_in_request"
STATUSES = (MATCHED, TAP_NOT_FOUND, NO_REPLY_CONTEXT, NOT_AN_OPT_IN_REQUEST)


@dataclass
class WorkspaceAudit:
    counts: Counter = field(default_factory=Counter)
    # Status -> consent event ids, for every status but MATCHED.
    unmatched: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def classify(event: ConsentEvent) -> str:
    """One of :data:`STATUSES` for a ``whatsapp_button`` opt-in event."""
    if not event.wamid:
        return TAP_NOT_FOUND
    tap = (
        Message.objects.select_related("conversation")
        .filter(
            workspace_id=event.workspace_id,
            conversation__contact_id=event.contact_id,
            direction=Message.Direction.INBOUND,
            wamid=event.wamid,
        )
        .first()
    )
    if tap is None:
        return TAP_NOT_FOUND
    if not tap.reply_to_wamid:
        return NO_REPLY_CONTEXT
    request = inbox_services.tapped_interactive_message(
        tap, inbox_services.inbound_reply_id(tap.payload)
    )
    if request is None or request.created_at > event.created_at:
        return NOT_AN_OPT_IN_REQUEST
    return MATCHED


def audit_button_consents(workspace_id=None) -> dict[str, WorkspaceAudit]:
    """Workspace id -> :class:`WorkspaceAudit` of its ``whatsapp_button`` opt-ins. Read-only."""
    events = ConsentEvent.objects.filter(
        source=ConsentEvent.Source.WHATSAPP_BUTTON, action=ConsentEvent.Action.OPT_IN
    )
    if workspace_id is not None:
        events = events.filter(workspace_id=workspace_id)
    results: dict[str, WorkspaceAudit] = defaultdict(WorkspaceAudit)
    for event in (
        events.order_by("workspace_id", "created_at", "pk")
        .only("pk", "workspace_id", "contact_id", "wamid", "created_at")
        .iterator(chunk_size=500)
    ):
        status = classify(event)
        audit = results[str(event.workspace_id)]
        audit.counts[status] += 1
        if status != MATCHED:
            audit.unmatched[status].append(str(event.pk))
    return dict(results)
