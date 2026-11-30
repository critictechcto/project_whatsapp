"""Shared facts about flow graphs (docs/contracts/flows.md): node types, the output handles of a
node, and following an edge. Used by the publish checks (``graph.py``) and the runtime
(``engine.py``); keep it free of model and database imports."""

import re
from collections.abc import Iterator, Mapping
from typing import Any

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
VARIABLE_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
# ``{{name}}``, ``{{contact.name}}``, ``{{attr.city}}``; spaces inside the braces are allowed.
PLACEHOLDER_PATTERN = re.compile(r"\{\{\s*([A-Za-z0-9_.]{1,80})\s*\}\}")
BUILTIN_VARIABLES = frozenset({"contact.name", "contact.phone", "contact.email", "last_reply"})
ATTRIBUTE_PREFIX = "attr."

MAX_NODES = 200
MAX_EDGES = 400
MAX_STEPS_PER_TURN = 30
MAX_FLOW_SENDS_PER_HOUR = 60
MAX_WAIT_MINUTES = 30 * 24 * 60
# Repeats of a buttons/list message when the customer types something else and ``other`` is
# not connected.
MAX_REPROMPTS = 2

START = "start"
SEND_MESSAGE = "send_message"
SEND_BUTTONS = "send_buttons"
SEND_LIST = "send_list"
ASK_QUESTION = "ask_question"
CONDITION = "condition"
ADD_TAGS = "add_tags"
REMOVE_TAGS = "remove_tags"
SET_CONTACT_FIELD = "set_contact_field"
ASSIGN = "assign"
HANDOVER = "handover"
OPT_IN_REQUEST = "opt_in_request"
SEND_TEMPLATE = "send_template"
SEND_STORE = "send_store"
WAIT = "wait"
GO_TO_FLOW = "go_to_flow"
END = "end"

# Nodes that pause the session (for a reply or a timer); a cycle must pass through one.
WAITING_NODE_TYPES = frozenset({SEND_BUTTONS, SEND_LIST, ASK_QUESTION, OPT_IN_REQUEST, WAIT})
# Nodes that send free-form messages, which need the 24-hour customer service window.
FREE_FORM_NODE_TYPES = frozenset(
    {SEND_MESSAGE, SEND_BUTTONS, SEND_LIST, ASK_QUESTION, OPT_IN_REQUEST, HANDOVER}
)

# Fixed output handles per type; buttons and rows add one handle per option.
_FIXED_HANDLES: dict[str, tuple[str, ...]] = {
    START: ("next",),
    SEND_MESSAGE: ("next",),
    SEND_BUTTONS: ("other", "no_reply"),
    SEND_LIST: ("other", "no_reply"),
    ASK_QUESTION: ("answered", "invalid", "timeout"),
    CONDITION: ("yes", "no"),
    ADD_TAGS: ("next",),
    REMOVE_TAGS: ("next",),
    SET_CONTACT_FIELD: ("next",),
    ASSIGN: ("next",),
    HANDOVER: (),
    OPT_IN_REQUEST: ("yes", "no", "no_reply"),
    SEND_TEMPLATE: ("next", "failed"),
    SEND_STORE: (),
    WAIT: ("next",),
    GO_TO_FLOW: (),
    END: (),
}
NODE_TYPES = tuple(_FIXED_HANDLES)
# Handles that must be connected at publish (plus every ``button:``/``row:`` handle).
_REQUIRED_HANDLES = frozenset({"next", "answered", "yes", "no"})
_OPTIONAL_PER_TYPE = {OPT_IN_REQUEST: frozenset({"yes", "no", "no_reply"})}


def button_handle(option_id: str) -> str:
    return f"button:{option_id}"


def row_handle(option_id: str) -> str:
    return f"row:{option_id}"


def handles(node: Mapping[str, Any]) -> tuple[str, ...]:
    """All output handles of ``node``, in display order."""
    node_type = node.get("type")
    config = node.get("config") or {}
    fixed = _FIXED_HANDLES.get(node_type, ())
    if node_type == SEND_BUTTONS:
        options = tuple(button_handle(b.get("id", "")) for b in config.get("buttons") or [])
        return options + fixed
    if node_type == SEND_LIST:
        options = tuple(row_handle(r.get("id", "")) for r in config.get("rows") or [])
        return options + fixed
    return fixed


def required_handles(node: Mapping[str, Any]) -> tuple[str, ...]:
    """Handles that must have an edge before the flow can be published."""
    node_type = node.get("type")
    optional = _OPTIONAL_PER_TYPE.get(node_type, frozenset())
    result = []
    for handle in handles(node):
        if handle in optional:
            continue
        if handle in _REQUIRED_HANDLES or handle.startswith(("button:", "row:")):
            result.append(handle)
    return tuple(result)


def nodes_by_id(graph: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {node.get("id"): node for node in graph.get("nodes") or []}


def start_node(graph: Mapping[str, Any]) -> Mapping[str, Any] | None:
    return next((n for n in graph.get("nodes") or [] if n.get("type") == START), None)


def outgoing(graph: Mapping[str, Any], node_id: str, handle: str) -> str | None:
    """The node an output handle leads to, or None when it isn't connected."""
    for edge in graph.get("edges") or []:
        if edge.get("source") == node_id and edge.get("source_handle") == handle:
            return edge.get("target")
    return None


def edges_from(graph: Mapping[str, Any], node_id: str) -> Iterator[Mapping[str, Any]]:
    return (e for e in graph.get("edges") or [] if e.get("source") == node_id)


def placeholders(text: str | None) -> list[str]:
    """Variable names used in ``text`` (``{{ name }}`` → ``name``)."""
    return PLACEHOLDER_PATTERN.findall(text or "")


def default_graph() -> dict[str, Any]:
    """A new flow: one manual start node and nothing else."""
    return {
        "nodes": [
            {
                "id": "start",
                "type": START,
                "position": {"x": 0, "y": 0},
                "config": {"trigger": "manual", "keywords": [], "keyword_match": "exact"},
            }
        ],
        "edges": [],
    }
