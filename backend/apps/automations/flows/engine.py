"""Flow runtime (docs/contracts/flows.md, "Runtime"). Owned by the runtime build (agent B).

The signatures below are frozen: the API (``flow_views.py``) and the rule action ``start_flow``
call them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from apps.inbox.models import Conversation, Message

    from ..models import Flow, FlowSession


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
    raise NotImplementedError("Implemented by the flow runtime build.")


def end_session(session: FlowSession, *, status: str, detail: str = "") -> FlowSession:
    """End a live session with an ended status (``completed``, ``expired`` …); no-op when it has
    already ended."""
    raise NotImplementedError("Implemented by the flow runtime build.")


class FlowNotActive(Exception):
    """The flow can't start: it isn't active or has no published version."""
