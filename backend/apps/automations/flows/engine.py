"""Flow runtime (docs/contracts/flows.md, "Runtime").

Entry points:

- :func:`handle_inbound` (called by ``engine.process_inbound`` before rules): gives the message to
  the conversation's live session, or starts the first active flow whose ``start`` trigger matches.
  It returns True when a flow took the message, and rules then don't run.
- :func:`handle_tap`: a tap on a flow button or list row (``upc:flow:<session_hex>:<node>:<opt>``).
- :func:`resume_due_sessions` and :func:`expire_sessions`: the beat tasks.
- :func:`end_for_manual_reply`: a person replied in the inbox, so the bot steps back.
- :func:`start_session` and :func:`end_session` (frozen signatures): the API, the rule action
  ``start_flow`` and ``go_to_flow``.

Concurrency: every entry point locks the conversation row (``select_for_update``) and then the
session row, in that order (the rule engine locks the conversation too), so one conversation is
handled by one worker at a time. The timer task takes both locks with ``skip_locked`` and the
expiry task locks only sessions with ``skip_locked``, so neither waits on a busy conversation.

Idempotency: every node run writes a ``FlowStepLog`` keyed on (session, node, trigger_key), where
``trigger_key`` is the inbound wamid (``tick:<wait_until>`` for timers). A message whose wamid
already has a step in the conversation was handled, so a redelivered webhook does nothing. Sends
use the key ``flow:<session_id>:<node_id>:<trigger_key>``.

``expires_at`` is the last activity plus ``Flow.session_timeout_minutes``, counted from
``wait_until`` when the session waits for a later timer, so a long ``wait`` never expires first.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.billing import entitlements
from apps.inbox.models import Conversation, Message

from .. import matching
from ..models import Flow, FlowSession, FlowStepLog
from . import nodes, spec

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Mapping

logger = logging.getLogger(__name__)

Status = FlowSession.Status
StepStatus = FlowStepLog.Status
LIVE = tuple(FlowSession.LIVE_STATUSES)
WAITING = (Status.WAITING_REPLY, Status.WAITING_TIMER)
ENDED = (Status.COMPLETED, Status.HANDED_OVER, Status.EXPIRED, Status.REPLACED, Status.FAILED)
TRIGGERS = ("keyword", "first_inbound", "new_contact")
DETAIL_MAX_LENGTH = 1000
RESUME_BATCH_SIZE = 200
EXPIRE_BATCH_SIZE = 500
MAX_BATCHES_PER_RUN = 10
NOT_IN_PLAN = "Chatbot flows are not included in this workspace's plan."
IGNORED_MESSAGE_TYPES = frozenset(
    {Message.Type.REACTION, Message.Type.UNSUPPORTED, Message.Type.ORDER}
)
END_STEP_STATUS = {
    Status.COMPLETED: StepStatus.SUCCEEDED,
    Status.HANDED_OVER: StepStatus.SUCCEEDED,
    Status.FAILED: StepStatus.FAILED,
}

__all__ = (
    "FlowNotActive",
    "FlowsNotInPlan",
    "end_for_manual_reply",
    "end_session",
    "expire_sessions",
    "handle_inbound",
    "handle_tap",
    "has_live_session",
    "parse_tap",
    "resume_due_sessions",
    "resume_session",
    "start_session",
)

parse_tap = nodes.parse_tap


class FlowNotActive(Exception):
    """The flow can't start: it isn't active or has no published version."""


class FlowsNotInPlan(FlowNotActive):
    """The workspace's plan doesn't include ``chatbot_flows``."""


# --- Public API (frozen signatures) -------------------------------------------------------------


def start_session(
    *,
    flow: Flow,
    conversation: Conversation,
    source: str,
    trigger_message: Message | None = None,
) -> FlowSession:
    """Start ``flow``'s published version in ``conversation`` and run it until it waits or ends.

    Ends any live session in the conversation as ``replaced`` first. Raises
    ``FlowNotActive`` when the flow has no published version or isn't active.
    """
    if source not in FlowSession.Source.values:
        raise ValueError(f"Unknown flow session source {source!r}.")
    with transaction.atomic():
        locked = _lock_conversation(conversation.pk)
        flow = _startable(flow.pk, locked)
        trigger_key = _message_key(trigger_message) if trigger_message is not None else "start"
        return _start(
            locked,
            flow,
            source=source,
            trigger_key=trigger_key,
            message=trigger_message,
            now=timezone.now(),
            budget=nodes.Budget(),
        )


def end_session(session: FlowSession, *, status: str, detail: str = "") -> FlowSession:
    """End a live session with an ended status (``completed``, ``expired`` …); no-op when it has
    already ended."""
    if status not in ENDED:
        raise ValueError(f"{status!r} is not an ended session status.")
    with transaction.atomic():
        locked = FlowSession.objects.select_for_update().filter(pk=session.pk).first()
        if locked is None or not locked.is_live:
            return locked or session
        now = timezone.now()
        _finish(locked, status, now)
        if detail:
            _log_end(locked, status, detail, now)
    return locked


# --- Inbound messages ---------------------------------------------------------------------------


def handle_inbound(
    message: Message,
    *,
    is_first_inbound: bool | None = None,
    contact_created: bool | None = None,
) -> bool:
    """Give an inbound customer message to flows (steps 4 and 5 of the contract's order).

    Returns True when a flow took the message (a live session or a newly started one), so rules
    must not run for it. Safe to call again for the same message.
    """
    if (
        message.direction != Message.Direction.INBOUND
        or message.source != Message.Source.INBOUND
        or message.type in IGNORED_MESSAGE_TYPES
    ):
        return False
    with transaction.atomic():
        conversation = _lock_conversation(message.conversation_id)
        key = _message_key(message)
        if _already_handled(conversation, key):
            return True
        now = timezone.now()
        enabled = entitlements.has_feature(conversation.workspace, entitlements.CHATBOT_FLOWS)
        live = _live_session(conversation)
        if live is not None and live.expires_at is not None and live.expires_at <= now:
            _finish(live, Status.EXPIRED, now)
            _log_end(live, Status.EXPIRED, "The session timed out.", now)
            live = None

        if live is not None:
            if not enabled:
                _skip_for_plan(live, conversation, key, now, message)
                return False
            takeover = _first_matching_flow(conversation, message, keyword_only=True)
            if takeover is not None:
                _start(
                    conversation,
                    takeover,
                    source=FlowSession.Source.TRIGGER,
                    trigger_key=key,
                    message=message,
                    now=now,
                    budget=nodes.Budget(),
                )
                return True
            _reply(live, conversation, key, now, message, option_id=None)
            return True

        if not enabled:
            return False
        if is_first_inbound is None:
            is_first_inbound = not Message.objects.filter(
                conversation_id=conversation.pk,
                direction=Message.Direction.INBOUND,
                created_at__lt=message.created_at,
            ).exists()
        flow = _first_matching_flow(
            conversation,
            message,
            is_first_inbound=bool(is_first_inbound),
            contact_created=bool(contact_created),
        )
        if flow is None:
            return False
        _start(
            conversation,
            flow,
            source=FlowSession.Source.TRIGGER,
            trigger_key=key,
            message=message,
            now=now,
            budget=nodes.Budget(),
        )
        return True


def handle_tap(message_id, reply_id: str | None) -> bool:
    """A tap on a flow button or list row. It is matched to the live session of the message's
    conversation; a stale tap or another session's (or workspace's) tap is ignored. Returns True
    when the tap was handled."""
    tap = nodes.parse_tap(reply_id)
    if tap is None:
        return False
    message = (
        Message.objects.filter(
            pk=message_id,
            direction=Message.Direction.INBOUND,
            source=Message.Source.INBOUND,
        )
        .only("pk", "workspace_id", "conversation_id", "wamid", "text", "sent_at", "created_at")
        .first()
    )
    if message is None:
        return False
    with transaction.atomic():
        conversation = _lock_conversation(message.conversation_id)
        key = _message_key(message)
        if _already_handled(conversation, key):
            return True
        session = (
            FlowSession.objects.select_for_update(of=("self",))
            .select_related("flow", "version")
            .filter(
                pk=tap.session_id,
                workspace_id=message.workspace_id,
                conversation_id=conversation.pk,
                status=Status.WAITING_REPLY,
                current_node=tap.node_id,
            )
            .first()
        )
        if session is None:
            logger.info("Flow tap ignored: no matching live session (message %s)", message.pk)
            return False
        now = timezone.now()
        if not entitlements.has_feature(conversation.workspace, entitlements.CHATBOT_FLOWS):
            _skip_for_plan(session, conversation, key, now, message)
            return True
        _reply(session, conversation, key, now, message, option_id=tap.option_id)
        return True


def has_live_session(conversation_id) -> bool:
    return FlowSession.objects.filter(conversation_id=conversation_id, status__in=LIVE).exists()


def end_for_manual_reply(conversation_id, message_id) -> bool:
    """A person sent a message from the inbox: end the conversation's live session as
    ``handed_over``. Returns True when a session ended."""
    message = (
        Message.objects.filter(
            pk=message_id, conversation_id=conversation_id, source=Message.Source.INBOX
        )
        .only("pk", "created_at")
        .first()
    )
    if message is None:
        return False
    with transaction.atomic():
        conversation = _lock_conversation(conversation_id)
        session = _live_session(conversation)
        if session is None or session.created_at > message.created_at:
            return False
        now = timezone.now()
        _finish(session, Status.HANDED_OVER, now)
        _log_end(session, Status.HANDED_OVER, "A team member replied in the inbox.", now)
        return True


# --- Timers -------------------------------------------------------------------------------------


def resume_due_sessions(now: datetime | None = None) -> int:
    """Resume sessions whose ``wait_until`` has passed (``wait`` nodes, ``no_reply`` and
    ``timeout`` deadlines). Busy conversations are skipped and picked up on the next run.
    Returns the number of sessions resumed."""
    now = now or timezone.now()
    seen: set = set()
    resumed = 0
    for _ in range(MAX_BATCHES_PER_RUN):
        due = list(
            FlowSession.objects.filter(status__in=WAITING, wait_until__lte=now)
            .exclude(pk__in=seen)
            .order_by("wait_until")
            .values_list("pk", "conversation_id")[:RESUME_BATCH_SIZE]
        )
        if not due:
            break
        for session_id, conversation_id in due:
            seen.add(session_id)
            try:
                if resume_session(session_id, conversation_id=conversation_id, now=now):
                    resumed += 1
            except Exception:  # one broken session must not stop every other timer
                logger.exception("Flow session %s could not be resumed", session_id)
    return resumed


def resume_session(session_id, *, conversation_id, now: datetime | None = None) -> bool:
    """Resume one due session; False when it is busy, not due or no longer waiting."""
    now = now or timezone.now()
    with transaction.atomic():
        conversation = _lock_conversation(conversation_id, skip_locked=True)
        if conversation is None:
            return False
        session = (
            FlowSession.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("flow", "version")
            .filter(
                pk=session_id,
                conversation_id=conversation.pk,
                status__in=WAITING,
                wait_until__lte=now,
            )
            .first()
        )
        if session is None:
            return False
        key = f"tick:{session.wait_until.isoformat()}"
        if not entitlements.has_feature(conversation.workspace, entitlements.CHATBOT_FLOWS):
            _skip_for_plan(session, conversation, key, now, None)
            return True
        turn = nodes.Turn(session=session, conversation=conversation, trigger_key=key, now=now)
        node = turn.nodes.get(session.current_node)
        handler = nodes.TIMEOUT.get(node.get("type")) if node is not None else None
        if handler is None:
            _finish(session, Status.FAILED, now)
            _log_end(session, Status.FAILED, "The session was waiting at an unknown node.", now)
            return True
        _handle(turn, node, handler)
        _save(turn)
        return True


def expire_sessions(now: datetime | None = None) -> int:
    """End live sessions whose ``expires_at`` has passed as ``expired``. Returns how many."""
    now = now or timezone.now()
    expired = 0
    for _ in range(MAX_BATCHES_PER_RUN):
        with transaction.atomic():
            sessions = list(
                FlowSession.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("version")
                .filter(status__in=LIVE, expires_at__lte=now)
                .order_by("expires_at")[:EXPIRE_BATCH_SIZE]
            )
            if not sessions:
                break
            for session in sessions:
                session.status = Status.EXPIRED
                session.ended_at = now
                session.wait_until = None
                session.updated_at = now
            FlowSession.objects.bulk_update(
                sessions, ["status", "ended_at", "wait_until", "updated_at"]
            )
            FlowStepLog.objects.bulk_create(
                [
                    _end_step(session, Status.EXPIRED, "The session timed out.", now)
                    for session in sessions
                ],
                ignore_conflicts=True,
            )
            expired += len(sessions)
        if len(sessions) < EXPIRE_BATCH_SIZE:
            break
    if expired:
        logger.info("Expired %s flow session(s)", expired)
    return expired


# --- Starting -----------------------------------------------------------------------------------


def _startable(flow_id, conversation: Conversation) -> Flow:
    flow = (
        Flow.objects.select_related("published_version")
        .filter(pk=flow_id, workspace_id=conversation.workspace_id)
        .first()
    )
    if flow is None or flow.status != Flow.Status.ACTIVE or flow.published_version is None:
        raise FlowNotActive("The flow isn't active.")
    if flow.phone_number_id and flow.phone_number_id != conversation.phone_number_id:
        raise FlowNotActive("The flow is for a different WhatsApp number.")
    if spec.start_node(flow.published_version.graph or {}) is None:
        raise FlowNotActive("The published flow has no start node.")
    if not entitlements.has_feature(conversation.workspace, entitlements.CHATBOT_FLOWS):
        raise FlowsNotInPlan(NOT_IN_PLAN)
    return flow


def _start(
    conversation: Conversation,
    flow: Flow,
    *,
    source: str,
    trigger_key: str,
    message: Message | None,
    now: datetime,
    budget: nodes.Budget,
    variables: dict[str, Any] | None = None,
) -> FlowSession:
    """Create a session for ``flow`` (already checked) and run it. The conversation is locked."""
    live = _live_session(conversation)
    if live is not None:
        _finish(live, Status.REPLACED, now)
        _log_end(live, Status.REPLACED, f"Replaced by flow {flow.name!r}.", now)

    version = flow.published_version
    start = spec.start_node(version.graph or {})
    session = FlowSession.objects.create(
        workspace_id=conversation.workspace_id,
        flow=flow,
        version=version,
        conversation=conversation,
        contact=conversation.contact,
        status=Status.ACTIVE,
        source=source,
        current_node=str(start.get("id")),
        variables=dict(variables or {}),
        expires_at=now + timedelta(minutes=flow.session_timeout_minutes),
    )
    Flow.objects.filter(pk=flow.pk).update(run_count=F("run_count") + 1, last_triggered_at=now)
    budget.flows.add(flow.pk)
    logger.info("Flow session %s started (flow %s, source %s)", session.pk, flow.pk, source)

    turn = nodes.Turn(
        session=session,
        conversation=conversation,
        trigger_key=trigger_key,
        now=now,
        message=message,
        budget=budget,
    )
    if message is not None and message.text:
        nodes.set_variable(turn, nodes.LAST_REPLY, message.text.strip())
    _run_from(turn, session.current_node)
    _save(turn)
    return session


def _first_matching_flow(
    conversation: Conversation,
    message: Message,
    *,
    keyword_only: bool = False,
    is_first_inbound: bool = False,
    contact_created: bool = False,
) -> Flow | None:
    """The first active flow (by priority, then oldest) whose start trigger matches."""
    triggers = ("keyword",) if keyword_only else TRIGGERS
    flows = (
        Flow.objects.select_related("published_version")
        .filter(
            workspace_id=conversation.workspace_id,
            status=Flow.Status.ACTIVE,
            published_version__isnull=False,
            trigger__in=triggers,
        )
        .filter(Q(phone_number__isnull=True) | Q(phone_number_id=conversation.phone_number_id))
        .order_by("priority", "created_at")
    )
    for flow in flows:
        if flow.trigger == "keyword":
            if matching.keyword_matches(message.text, flow.keywords or [], flow.keyword_match):
                return flow
        elif (flow.trigger == "first_inbound" and is_first_inbound) or (
            flow.trigger == "new_contact" and contact_created
        ):
            return flow
    return None


# --- Running ------------------------------------------------------------------------------------


def _reply(
    session: FlowSession,
    conversation: Conversation,
    key: str,
    now: datetime,
    message: Message,
    *,
    option_id: str | None,
) -> None:
    """Give a reply (typed text or a tap) to a live session."""
    turn = nodes.Turn(
        session=session, conversation=conversation, trigger_key=key, now=now, message=message
    )
    nodes.set_variable(turn, nodes.LAST_REPLY, (message.text or "").strip())
    node = turn.nodes.get(session.current_node)
    handler = nodes.REPLY.get(node.get("type")) if node is not None else None
    if session.status != Status.WAITING_REPLY or handler is None:
        # Waiting for a timer: the message is kept in the inbox and the session goes on waiting.
        _save(turn)
        return
    _handle(turn, node, handler, option_id)
    _save(turn)


def _handle(turn: nodes.Turn, node: Mapping[str, Any], handler, *args) -> None:
    """Run a reply or timeout handler on the waiting node, then the nodes after it."""
    turn.budget.steps += 1
    turn.begin(str(node.get("id")))
    outcome = _call(handler, turn, node, *args)
    _run_from(turn, _apply(turn, node, outcome))


def _run_from(turn: nodes.Turn, node_id: str | None) -> None:
    """Enter nodes from ``node_id`` until one waits or the session ends."""
    session = turn.session
    while node_id is not None:
        node = turn.nodes.get(node_id)
        if node is None:
            _finish(session, Status.FAILED, turn.now)
            _log_end(
                session, Status.FAILED, f"The flow points at a missing node {node_id!r}.", turn.now
            )
            return
        if turn.budget.steps >= spec.MAX_STEPS_PER_TURN:
            _finish(session, Status.FAILED, turn.now)
            _log_end(
                session,
                Status.FAILED,
                f"Stopped after {spec.MAX_STEPS_PER_TURN} steps in one turn.",
                turn.now,
            )
            return
        turn.budget.steps += 1
        session.current_node = node_id
        session.retries = 0
        session.wait_until = None
        turn.begin(node_id)
        handler = nodes.ENTER.get(node.get("type"))
        if handler is None:
            outcome = nodes.End(
                Status.FAILED, StepStatus.FAILED, f"Unknown node type {node.get('type')!r}."
            )
        else:
            outcome = _call(handler, turn, node)
        node_id = _apply(turn, node, outcome)


def _call(handler, turn: nodes.Turn, node: Mapping[str, Any], *args) -> nodes.Outcome:
    """Run a handler in a savepoint; a failed node rolls back and fails the session."""
    try:
        with transaction.atomic():
            return handler(turn, node, *args)
    except nodes.NodeFailed as exc:
        logger.info("Flow session %s node %s failed: %s", turn.session.pk, node.get("id"), exc.code)
        return nodes.End(Status.FAILED, StepStatus.FAILED, f"{exc.code}: {exc.message}")


def _apply(turn: nodes.Turn, node: Mapping[str, Any], outcome: nodes.Outcome) -> str | None:
    """Record the step and move the session; returns the next node to enter, if any."""
    session = turn.session
    node_id = str(node.get("id"))
    if isinstance(outcome, nodes.Wait):
        _log(turn, node, StepStatus.WAITING, outcome.detail, outcome.message_id)
        session.status = outcome.status
        session.wait_until = outcome.wait_until
        return None
    if isinstance(outcome, nodes.Follow):
        _log(turn, node, outcome.status, outcome.detail, outcome.message_id)
        target = spec.outgoing(turn.graph, node_id, outcome.handle)
        if target is None:
            _finish(session, outcome.unconnected_status, turn.now)
        return target
    _log(turn, node, outcome.step_status, outcome.detail, outcome.message_id)
    _finish(session, outcome.session_status, turn.now)
    if outcome.then_start is not None:
        _go_to(turn, outcome.then_start)
    return None


def _go_to(turn: nodes.Turn, flow: Flow) -> None:
    """``go_to_flow``: start the target's published version, sharing this turn's step budget."""
    session = turn.session
    try:
        target = _startable(flow.pk, turn.conversation)
    except FlowNotActive as exc:
        session.status = Status.FAILED
        session.save(update_fields=["status", "updated_at"])
        _log_end(session, Status.FAILED, str(exc), turn.now)
        return
    _start(
        turn.conversation,
        target,
        source=FlowSession.Source.FLOW,
        trigger_key=turn.trigger_key,
        message=turn.message,
        now=turn.now,
        budget=turn.budget,
        variables=dict(session.variables or {}),
    )


def _skip_for_plan(
    session: FlowSession,
    conversation: Conversation,
    key: str,
    now: datetime,
    message: Message | None,
) -> None:
    """The plan lost ``chatbot_flows``: a ``skipped`` step and the session ends (``expired``)."""
    turn = nodes.Turn(
        session=session, conversation=conversation, trigger_key=key, now=now, message=message
    )
    node = turn.nodes.get(session.current_node) or {
        "id": session.current_node,
        "type": "",
    }
    turn.begin(str(node.get("id") or "-"))
    _log(turn, node, StepStatus.SKIPPED, NOT_IN_PLAN, None)
    _finish(session, Status.EXPIRED, now)


# --- Persistence --------------------------------------------------------------------------------


def _lock_conversation(conversation_id, *, skip_locked: bool = False) -> Conversation | None:
    queryset = Conversation.objects.select_for_update(
        skip_locked=skip_locked, of=("self",)
    ).select_related("contact", "phone_number__waba", "workspace")
    if skip_locked:
        return queryset.filter(pk=conversation_id).first()
    return queryset.get(pk=conversation_id)


def _live_session(conversation: Conversation) -> FlowSession | None:
    return (
        FlowSession.objects.select_for_update(of=("self",))
        .select_related("flow", "version")
        .filter(conversation_id=conversation.pk, status__in=LIVE)
        .first()
    )


def _message_key(message: Message) -> str:
    return (message.wamid or str(message.pk))[: nodes.TRIGGER_KEY_MAX_LENGTH]


def _already_handled(conversation: Conversation, key: str) -> bool:
    return (
        FlowStepLog.objects.filter(session__conversation_id=conversation.pk, trigger_key=key)
        .exclude(status=StepStatus.SKIPPED)
        .exists()
    )


def _log(
    turn: nodes.Turn,
    node: Mapping[str, Any],
    status: str,
    detail: str,
    message_id,
) -> FlowStepLog:
    return FlowStepLog.objects.create(
        workspace_id=turn.session.workspace_id,
        session=turn.session,
        node_id=str(node.get("id") or "-")[:40],
        node_type=str(node.get("type") or "")[:32],
        status=status,
        detail=(detail or "")[:DETAIL_MAX_LENGTH],
        message_id=message_id,
        trigger_key=turn.key,
    )


def _end_step(session: FlowSession, status: str, detail: str, now: datetime) -> FlowStepLog:
    node = spec.nodes_by_id(session.version.graph or {}).get(session.current_node) or {}
    return FlowStepLog(
        workspace_id=session.workspace_id,
        session=session,
        node_id=(session.current_node or "-")[:40],
        node_type=str(node.get("type") or "")[:32],
        status=END_STEP_STATUS.get(status, StepStatus.SKIPPED),
        detail=detail[:DETAIL_MAX_LENGTH],
        trigger_key=f"end:{now.isoformat()}",
    )


def _log_end(session: FlowSession, status: str, detail: str, now: datetime) -> None:
    FlowStepLog.objects.bulk_create(
        [_end_step(session, status, detail, now)], ignore_conflicts=True
    )


def _finish(session: FlowSession, status: str, now: datetime) -> None:
    """End ``session`` now (saved at once so a new live session can start)."""
    session.status = status
    session.ended_at = now
    session.wait_until = None
    session.save(
        update_fields=[
            "status",
            "ended_at",
            "wait_until",
            "current_node",
            "variables",
            "retries",
            "updated_at",
        ]
    )
    logger.info("Flow session %s ended as %s", session.pk, status)


def _save(turn: nodes.Turn) -> None:
    """Save the session after a turn and push ``expires_at`` out from this activity."""
    session = turn.session
    if session.is_live:
        if session.status == Status.ACTIVE:  # never left running between turns
            _finish(session, Status.COMPLETED, turn.now)
            return
        base = max(turn.now, session.wait_until or turn.now)
        session.expires_at = base + timedelta(minutes=session.flow.session_timeout_minutes)
    session.save(
        update_fields=[
            "status",
            "current_node",
            "variables",
            "retries",
            "wait_until",
            "expires_at",
            "updated_at",
        ]
    )
