"""Checks on flow graphs (docs/contracts/flows.md, "Publish checks").

- :func:`check_shape` is the light check run when a draft is saved (PATCH/POST): ids, sizes, one
  start at most, and edges that point at existing nodes. It raises a DRF ``ValidationError``.
- :func:`validate_graph` runs every publish check and returns :class:`Issue` objects; errors block
  publishing, warnings don't.
- :func:`normalise_start` reads the published start trigger that is copied onto the flow.

Issue codes are stable snake_case strings that the dashboard may key on.
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from rest_framework import serializers

from apps.billing import entitlements
from apps.catalog.models import Collection
from apps.contacts.models import Tag
from apps.inbox.models import MediaAsset
from apps.inbox.sending import MAX_CAPTION_LENGTH, media_type_for
from apps.message_templates.models import MessageTemplate

from .. import matching
from ..models import Flow
from ..schema_enums import FLOW_TRIGGERS, KEYWORD_MATCHES
from ..serializers import (
    MAX_KEYWORDS,
    MAX_TEXT_LENGTH,
    TEMPLATE_WABA_MISMATCH,
    ConfigError,
    _clean_add_tags,
    _clean_assign,
    _clean_send_opt_in_request,
    _clean_send_template,
)
from . import spec

ERROR = "error"
WARNING = "warning"

MAX_INTERACTIVE_TEXT = 1024
MAX_HEADER_FOOTER = 60
MAX_BUTTONS = 3
MAX_BUTTON_TITLE = 20
MAX_ROWS = 10
MAX_ROW_TITLE = 24
MAX_ROW_DESCRIPTION = 72
MAX_LIST_BUTTON_LABEL = 20
MAX_MEDIA_NAME = 255
MAX_ATTRIBUTE_KEY = 64
MAX_KEYWORD_LENGTH = 100
MAX_TIMER_MINUTES = 10080
MAX_RETRIES = 5
MAX_REPLY_VALUES = 20
MAX_REPLY_VALUE_LENGTH = 100
MAX_CONDITION_VALUE = 256
MAX_FIELD_VALUE = 1024
# A wait or timeout this long closes the 24-hour customer service window.
SERVICE_WINDOW_MINUTES = 24 * 60

SAVE_TO_KINDS = ("variable", "contact_name", "contact_email", "attribute")
ANSWER_TYPES = ("text", "number", "email", "phone", "date")
CONDITION_TESTS = (
    "reply_contains",
    "variable_equals",
    "variable_contains",
    "variable_empty",
    "has_tag",
    "business_hours",
)
CONTACT_FIELD_TARGETS = ("name", "email", "attribute")
# Files a send_message step can attach (uploaded with POST /api/v1/inbox/media/).
MEDIA_TYPES = ("image", "video", "document")
STORE_KINDS = ("shop_menu", "catalog", "collection")
WAIT_UNITS = {"minutes": 1, "hours": 60, "days": 24 * 60}


@dataclass(frozen=True)
class Issue:
    """One publish check result; serialises as the ``FlowIssue`` API shape."""

    severity: str
    code: str
    message: str
    node_id: str | None = None
    field: str | None = None

    @property
    def is_error(self) -> bool:
        return self.severity == ERROR

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def has_errors(issues: Iterable[Issue]) -> bool:
    return any(issue.is_error for issue in issues)


# --- Shape check (on save) ----------------------------------------------------------------------


def check_shape(graph: Any) -> None:
    """Raise ``ValidationError`` when ``graph`` is malformed: not ``{nodes, edges}`` lists, over
    the size limits, duplicate or invalid ids, more than one ``start``, or edges that point at
    nodes that don't exist. Error keys follow the request body (``nodes.3.id``)."""
    if not isinstance(graph, Mapping):
        raise serializers.ValidationError(["Send an object with nodes and edges."])
    nodes, edges = graph.get("nodes"), graph.get("edges")
    errors: dict[str, Any] = {}
    if not isinstance(nodes, list):
        errors["nodes"] = ["Send a list of nodes."]
    elif len(nodes) > spec.MAX_NODES:
        errors["nodes"] = [f"A flow can have at most {spec.MAX_NODES} nodes."]
    if not isinstance(edges, list):
        errors["edges"] = ["Send a list of edges."]
    elif len(edges) > spec.MAX_EDGES:
        errors["edges"] = [f"A flow can have at most {spec.MAX_EDGES} edges."]
    if errors:
        raise serializers.ValidationError(errors)

    node_errors: dict[str, dict[str, list[str]]] = {}
    node_ids: set[str] = set()
    starts = 0
    for index, node in enumerate(nodes):
        if not isinstance(node, Mapping):
            node_errors[str(index)] = {"non_field_errors": ["Each node must be an object."]}
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not spec.ID_PATTERN.match(node_id):
            node_errors[str(index)] = {"id": ["Use 1-40 letters, digits, _ or -."]}
        elif node_id in node_ids:
            node_errors[str(index)] = {"id": [f"Another node already uses the id {node_id!r}."]}
        else:
            node_ids.add(node_id)
        if node.get("type") not in spec.NODE_TYPES:
            node_errors.setdefault(str(index), {})["type"] = ["Unknown node type."]
        elif node.get("type") == spec.START:
            starts += 1
            if starts > 1:
                node_errors.setdefault(str(index), {})["type"] = [
                    "A flow can have only one start node."
                ]

    edge_errors: dict[str, dict[str, list[str]]] = {}
    edge_ids: set[str] = set()
    for index, edge in enumerate(edges):
        if not isinstance(edge, Mapping):
            edge_errors[str(index)] = {"non_field_errors": ["Each edge must be an object."]}
            continue
        problems: dict[str, list[str]] = {}
        edge_id = edge.get("id")
        if not isinstance(edge_id, str) or not spec.ID_PATTERN.match(edge_id):
            problems["id"] = ["Use 1-40 letters, digits, _ or -."]
        elif edge_id in edge_ids:
            problems["id"] = [f"Another edge already uses the id {edge_id!r}."]
        else:
            edge_ids.add(edge_id)
        for key in ("source", "target"):
            if edge.get(key) not in node_ids:
                problems[key] = ["This node doesn't exist in the graph."]
        if problems:
            edge_errors[str(index)] = problems

    if node_errors:
        errors["nodes"] = node_errors
    if edge_errors:
        errors["edges"] = edge_errors
    if errors:
        raise serializers.ValidationError(errors)


# --- Start trigger ------------------------------------------------------------------------------


def normalise_start(graph: Mapping[str, Any]) -> tuple[str | None, list[str], str]:
    """``(trigger, keywords, keyword_match)`` from the start node. Keywords are normalised like
    rule keywords and kept only for the ``keyword`` trigger."""
    start = spec.start_node(graph)
    if start is None:
        return None, [], matching.EXACT
    config = start.get("config") or {}
    trigger = config.get("trigger") if config.get("trigger") in FLOW_TRIGGERS else None
    keyword_match = config.get("keyword_match")
    if keyword_match not in KEYWORD_MATCHES:
        keyword_match = matching.EXACT
    keywords: list[str] = []
    raw = config.get("keywords")
    if trigger == "keyword" and isinstance(raw, list):
        keywords = matching.normalize_keywords(str(k) for k in raw if isinstance(k, str))
    return trigger, keywords, keyword_match


# --- Publish checks -----------------------------------------------------------------------------


def validate_graph(graph: Any, *, workspace, flow=None) -> list[Issue]:
    """Every publish check from the contract. ``flow`` (when given) supplies its number for the
    template WABA check and its id for the ``go_to_flow`` self check."""
    return _Validator(graph, workspace=workspace, flow=flow).run()


class _Validator:
    def __init__(self, graph: Any, *, workspace, flow) -> None:
        self.graph = graph
        self.workspace = workspace
        self.flow = flow
        self.issues: list[Issue] = []
        self.nodes: dict[str, Mapping[str, Any]] = {}
        # Valid edges only: (source, handle) -> target.
        self.links: dict[tuple[str, str], str] = {}

    # Reporting

    def error(self, code: str, message: str, node_id=None, field=None) -> None:
        self.issues.append(Issue(ERROR, code, message, node_id, field))

    def warning(self, code: str, message: str, node_id=None, field=None) -> None:
        self.issues.append(Issue(WARNING, code, message, node_id, field))

    # Driver

    def run(self) -> list[Issue]:
        graph = self.graph
        if (
            not isinstance(graph, Mapping)
            or not isinstance(graph.get("nodes"), list)
            or not isinstance(graph.get("edges"), list)
        ):
            self.error("invalid_graph", "The flow graph must have a list of nodes and edges.")
            return self.issues
        nodes, edges = graph["nodes"], graph["edges"]
        if len(nodes) > spec.MAX_NODES:
            self.error("too_many_nodes", f"A flow can have at most {spec.MAX_NODES} nodes.")
        if len(edges) > spec.MAX_EDGES:
            self.error("too_many_edges", f"A flow can have at most {spec.MAX_EDGES} edges.")

        self.check_nodes(nodes)
        self.check_edges(edges)
        start_id = self.check_start()
        reachable = self.check_reachable(start_id)
        self.check_handles()
        self.check_cycles()
        self.check_variables(start_id)
        self.check_service_window(reachable)
        return self.issues

    # Nodes and configs

    def check_nodes(self, nodes: list) -> None:
        for index, node in enumerate(nodes):
            if not isinstance(node, Mapping):
                self.error("invalid_node", f"Node {index + 1} must be an object.")
                continue
            node_id = node.get("id")
            if not isinstance(node_id, str) or not spec.ID_PATTERN.match(node_id):
                self.error(
                    "invalid_id",
                    f"Node {index + 1} needs an id of 1-40 letters, digits, _ or -.",
                    field="id",
                )
                continue
            if node_id in self.nodes:
                self.error("duplicate_node_id", f"Two nodes use the id {node_id!r}.", node_id, "id")
                continue
            node_type = node.get("type")
            if node_type not in spec.NODE_TYPES:
                self.error(
                    "unknown_node_type",
                    f"Unknown node type {node_type!r}.",
                    node_id,
                    "type",
                )
                continue
            self.nodes[node_id] = node
            config = node.get("config")
            if config is None:
                config = {}
            if not isinstance(config, Mapping):
                self.error("invalid_config", "The node settings must be an object.", node_id)
                continue
            checker = _CONFIG_CHECKS[node_type]
            checker(self, node_id, config)

    def config_error(self, node_id: str, field: str | None, message: str) -> None:
        self.error("invalid_config", message, node_id, field)

    # Edges

    def available_handles(self, node: Mapping[str, Any]) -> tuple[str, ...]:
        """The node's handles, without the timer handles whose timer isn't set."""
        config = node.get("config") if isinstance(node.get("config"), Mapping) else {}
        result = []
        for handle in spec.handles({"type": node.get("type"), "config": _safe_options(config)}):
            if handle == "no_reply" and not config.get("no_reply_minutes"):
                continue
            if handle == "timeout" and not config.get("timeout_minutes"):
                continue
            result.append(handle)
        return tuple(result)

    def check_edges(self, edges: list) -> None:
        edge_ids: set[str] = set()
        for index, edge in enumerate(edges):
            if not isinstance(edge, Mapping):
                self.error("invalid_edge", f"Connection {index + 1} must be an object.")
                continue
            edge_id = edge.get("id")
            source, handle, target = (
                edge.get("source"),
                edge.get("source_handle"),
                edge.get("target"),
            )
            if not isinstance(edge_id, str) or not spec.ID_PATTERN.match(edge_id):
                self.error(
                    "invalid_id",
                    f"Connection {index + 1} needs an id of 1-40 letters, digits, _ or -.",
                    source if isinstance(source, str) else None,
                )
                continue
            if edge_id in edge_ids:
                self.error(
                    "duplicate_edge_id",
                    f"Two connections use the id {edge_id!r}.",
                    source if isinstance(source, str) else None,
                )
                continue
            edge_ids.add(edge_id)
            if source not in self.nodes:
                self.error(
                    "edge_source_missing",
                    f"Connection {edge_id!r} starts at a node that doesn't exist.",
                )
                continue
            if target not in self.nodes:
                self.error(
                    "edge_target_missing",
                    f"Connection {edge_id!r} leads to a node that doesn't exist.",
                    source,
                    handle if isinstance(handle, str) else None,
                )
                continue
            if self.nodes[target].get("type") == spec.START:
                self.error(
                    "edge_into_start",
                    "Nothing can connect back into the start node.",
                    source,
                    handle if isinstance(handle, str) else None,
                )
                continue
            if handle not in self.available_handles(self.nodes[source]):
                self.error(
                    "unknown_handle",
                    f"This node has no output {handle!r} to connect.",
                    source,
                    handle if isinstance(handle, str) else None,
                )
                continue
            if (source, handle) in self.links:
                self.error(
                    "duplicate_handle_edge",
                    f"The output {handle!r} has more than one connection.",
                    source,
                    handle,
                )
                continue
            self.links[(source, handle)] = target

    def successors(self, node_id: str) -> list[str]:
        return [target for (source, _), target in self.links.items() if source == node_id]

    # Graph-wide checks

    def check_start(self) -> str | None:
        starts = [nid for nid, node in self.nodes.items() if node.get("type") == spec.START]
        if not starts:
            self.error("missing_start", "Add a start node.")
            return None
        for node_id in starts[1:]:
            self.error("multiple_starts", "A flow can have only one start node.", node_id)
        # With several starts, the remaining checks follow the first one.
        return starts[0]

    def check_reachable(self, start_id: str | None) -> set[str]:
        if start_id is None:
            return set()
        seen = {start_id}
        queue = deque([start_id])
        while queue:
            for target in self.successors(queue.popleft()):
                if target not in seen:
                    seen.add(target)
                    queue.append(target)
        for node_id, node in self.nodes.items():
            # Extra start nodes are already reported as multiple_starts.
            if node_id not in seen and node.get("type") != spec.START:
                self.error(
                    "unreachable_node",
                    "This node can't be reached from the start node.",
                    node_id,
                )
        return seen

    def check_handles(self) -> None:
        for node_id, node in self.nodes.items():
            available = self.available_handles(node)
            required = set(spec.required_handles(node))
            for handle in available:
                if (node_id, handle) in self.links:
                    continue
                if handle in required:
                    self.error(
                        "handle_not_connected",
                        f"Connect the {_handle_label(node, handle)} output.",
                        node_id,
                        handle,
                    )
                elif handle in ("other", "invalid"):
                    self.warning(
                        "optional_handle_not_connected",
                        f"The {handle!r} output isn't connected; "
                        + (
                            "the message is sent again, then the flow ends."
                            if handle == "other"
                            else "the flow ends when the retries are used up."
                        ),
                        node_id,
                        handle,
                    )

    def check_cycles(self) -> None:
        """A loop must pass through a node that waits for a reply or a timer; otherwise it would
        run without pause. Loops are the strongly connected components of the graph without
        waiting nodes."""
        allowed = {
            nid
            for nid, node in self.nodes.items()
            if node.get("type") not in spec.WAITING_NODE_TYPES
        }
        adjacency = {nid: [t for t in self.successors(nid) if t in allowed] for nid in allowed}
        for component in _strongly_connected(adjacency):
            looped = len(component) > 1 or component[0] in adjacency[component[0]]
            if looped:
                names = ", ".join(sorted(component))
                self.error(
                    "cycle_without_wait",
                    f"These nodes loop without waiting for a reply or a timer: {names}.",
                    sorted(component)[0],
                )

    def check_variables(self, start_id: str | None) -> None:
        """Warn about a flow variable used where no earlier ``ask_question`` saves it."""
        if start_id is None:
            return
        saved_by = {
            nid: _saved_variable(node)
            for nid, node in self.nodes.items()
            if _saved_variable(node) is not None
        }
        predecessors: dict[str, set[str]] = {nid: set() for nid in self.nodes}
        for (source, _), target in self.links.items():
            predecessors[target].add(source)
        for node_id, node in self.nodes.items():
            used = _used_variables(node)
            if not used:
                continue
            ancestors = _ancestors(node_id, predecessors)
            available = {saved_by[a] for a in ancestors if a in saved_by}
            for name, field in used:
                if name not in available:
                    self.warning(
                        "variable_not_saved",
                        f"{{{{{name}}}}} is used before any question saves it; it will be empty.",
                        node_id,
                        field,
                    )

    def check_service_window(self, reachable: set[str]) -> None:
        """Warn about a free-form send that follows a wait or timeout of 24 hours or more: only
        a template reaches the customer outside the 24-hour customer service window."""
        starts: list[str] = []
        for node_id, node in self.nodes.items():
            handle = _long_timer_handle(node)
            if handle and (node_id, handle) in self.links:
                starts.append(self.links[(node_id, handle)])
        warned: set[str] = set()
        seen: set[str] = set()
        queue = deque(starts)
        while queue:
            node_id = queue.popleft()
            if node_id in seen:
                continue
            seen.add(node_id)
            node = self.nodes[node_id]
            if _is_free_form(node):
                if node_id not in warned and node_id in reachable:
                    warned.add(node_id)
                    self.warning(
                        "free_form_after_long_wait",
                        "This message may be sent more than 24 hours after the customer's last "
                        "reply. Only a template reaches the customer outside the 24-hour "
                        "customer service window.",
                        node_id,
                    )
                continue  # A failed free-form send ends the session.
            queue.extend(self.successors(node_id))

    # Reference checks used by the config checkers

    @property
    def flow_waba_id(self):
        number = getattr(self.flow, "phone_number", None) if self.flow is not None else None
        return number.waba_id if number is not None else None


# --- Config checkers ----------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text(
    v: _Validator,
    node_id: str,
    config: Mapping[str, Any],
    key: str,
    max_length: int,
    *,
    required: bool = False,
    placeholders: bool = False,
    label: str = "text",
) -> str:
    value = config.get(key)
    if value is None:
        value = ""
    if not isinstance(value, str):
        v.config_error(node_id, key, f"Enter the {label} as text.")
        return ""
    stripped = value.strip()
    if required and not stripped:
        v.config_error(node_id, key, f"Enter the {label}.")
    elif len(stripped) > max_length:
        v.config_error(node_id, key, f"The {label} can have at most {max_length} characters.")
    if placeholders:
        _check_placeholders(v, node_id, key, stripped)
    return stripped


def _check_placeholders(v: _Validator, node_id: str, field: str, text: str) -> None:
    for name in spec.placeholders(text):
        if not _valid_variable_reference(name):
            v.error(
                "invalid_placeholder",
                f"{{{{{name}}}}} isn't a variable. Use a saved answer (lowercase letters, digits "
                "and _), contact.name, contact.phone, contact.email, attr.<key> or last_reply.",
                node_id,
                field,
            )


def _valid_variable_reference(name: str) -> bool:
    if name in spec.BUILTIN_VARIABLES or spec.VARIABLE_NAME_PATTERN.match(name):
        return True
    if name.startswith(spec.ATTRIBUTE_PREFIX):
        key = name[len(spec.ATTRIBUTE_PREFIX) :]
        return 0 < len(key) <= MAX_ATTRIBUTE_KEY and "." not in key
    return False


def _minutes(
    v: _Validator, node_id: str, config: Mapping[str, Any], key: str, *, nullable: bool = True
) -> int | None:
    value = config.get(key)
    if value is None and nullable:
        return None
    if not _is_int(value) or not 1 <= value <= MAX_TIMER_MINUTES:
        v.config_error(
            node_id, key, f"Use a whole number of minutes from 1 to {MAX_TIMER_MINUTES}."
        )
        return None
    return value


def _choice(
    v: _Validator, node_id: str, config: Mapping[str, Any], key: str, choices, *, default=None
):
    value = config.get(key, default)
    if value not in choices:
        v.config_error(node_id, key, f"Choose one of: {', '.join(choices)}.")
        return None
    return value


def _report_config_error(v: _Validator, node_id: str, exc: ConfigError) -> None:
    for field, messages in exc.errors.items():
        for message in messages if isinstance(messages, list) else [messages]:
            v.config_error(node_id, field, str(message))


def _check_start(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    trigger = _choice(v, node_id, config, "trigger", FLOW_TRIGGERS)
    _choice(v, node_id, config, "keyword_match", KEYWORD_MATCHES, default=matching.EXACT)
    if trigger != "keyword":
        return
    raw = config.get("keywords")
    if not isinstance(raw, list) or not all(isinstance(k, str) for k in raw):
        v.config_error(node_id, "keywords", "Send the keywords as a list of words.")
        return
    if any(len(k.strip()) > MAX_KEYWORD_LENGTH for k in raw):
        v.config_error(
            node_id, "keywords", f"A keyword can have at most {MAX_KEYWORD_LENGTH} characters."
        )
    keywords = matching.normalize_keywords(raw)
    if not keywords:
        v.config_error(node_id, "keywords", "Add at least one keyword for the keyword trigger.")
    elif len(keywords) > MAX_KEYWORDS:
        v.config_error(node_id, "keywords", f"Use at most {MAX_KEYWORDS} keywords.")


def _check_send_message(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    """Text, an attached file, or both (the text is then the file's caption). ``media_type`` and
    ``media_name`` only describe the file for the editor; sending reads the stored file."""
    media_id = config.get("media_id")
    has_media = media_id not in (None, "")
    if has_media:
        _text(v, node_id, config, "text", MAX_CAPTION_LENGTH, placeholders=True, label="caption")
        asset_id = _as_uuid(media_id)
        asset = (
            MediaAsset.objects.filter(workspace=v.workspace, pk=asset_id).only("mime_type").first()
            if asset_id
            else None
        )
        if asset is None:
            v.config_error(node_id, "media_id", "The file is missing. Upload it again.")
        elif media_type_for(asset.mime_type) not in MEDIA_TYPES:
            v.config_error(node_id, "media_id", "Attach an image, a video or a document.")
    else:
        _text(v, node_id, config, "text", MAX_TEXT_LENGTH, required=True, placeholders=True)
    media_type = config.get("media_type")
    if media_type not in (None, "") and media_type not in MEDIA_TYPES:
        v.config_error(node_id, "media_type", "Choose image, video or document.")
    _text(v, node_id, config, "media_name", MAX_MEDIA_NAME, label="file name")


def _check_interactive_common(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    _text(v, node_id, config, "text", MAX_INTERACTIVE_TEXT, required=True, placeholders=True)
    _text(v, node_id, config, "header", MAX_HEADER_FOOTER, label="header")
    _text(v, node_id, config, "footer", MAX_HEADER_FOOTER, label="footer")
    _minutes(v, node_id, config, "no_reply_minutes")


def _check_options(
    v: _Validator,
    node_id: str,
    config: Mapping[str, Any],
    key: str,
    *,
    max_count: int,
    max_title: int,
    max_description: int | None = None,
    noun: str,
) -> None:
    options = config.get(key)
    if not isinstance(options, list) or not options:
        v.config_error(node_id, key, f"Add at least one {noun}.")
        return
    if len(options) > max_count:
        v.config_error(node_id, key, f"Use at most {max_count} {noun}s.")
    ids: set[str] = set()
    titles: set[str] = set()
    for index, option in enumerate(options):
        prefix = f"{key}[{index}]"
        if not isinstance(option, Mapping):
            v.config_error(node_id, prefix, f"Each {noun} must be an object.")
            continue
        option_id = option.get("id")
        if not isinstance(option_id, str) or not spec.ID_PATTERN.match(option_id):
            v.config_error(node_id, f"{prefix}.id", "Use 1-40 letters, digits, _ or -.")
        elif option_id in ids:
            v.config_error(node_id, f"{prefix}.id", f"Two {noun}s use the id {option_id!r}.")
        else:
            ids.add(option_id)
        title = option.get("title")
        if not isinstance(title, str) or not title.strip():
            v.config_error(node_id, f"{prefix}.title", f"Enter the {noun} title.")
        elif len(title.strip()) > max_title:
            v.config_error(
                node_id,
                f"{prefix}.title",
                f"A {noun} title can have at most {max_title} characters.",
            )
        elif title.strip().casefold() in titles:
            v.config_error(node_id, f"{prefix}.title", f"Give each {noun} a different title.")
        else:
            titles.add(title.strip().casefold())
        if max_description is not None:
            description = option.get("description")
            if description is None:
                description = ""
            if not isinstance(description, str):
                v.config_error(node_id, f"{prefix}.description", "Enter the description as text.")
            elif len(description.strip()) > max_description:
                v.config_error(
                    node_id,
                    f"{prefix}.description",
                    f"A description can have at most {max_description} characters.",
                )


def _check_send_buttons(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    _check_interactive_common(v, node_id, config)
    _check_options(
        v,
        node_id,
        config,
        "buttons",
        max_count=MAX_BUTTONS,
        max_title=MAX_BUTTON_TITLE,
        noun="button",
    )


def _check_send_list(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    _check_interactive_common(v, node_id, config)
    _text(
        v,
        node_id,
        config,
        "button_label",
        MAX_LIST_BUTTON_LABEL,
        required=True,
        label="list button label",
    )
    _check_options(
        v,
        node_id,
        config,
        "rows",
        max_count=MAX_ROWS,
        max_title=MAX_ROW_TITLE,
        max_description=MAX_ROW_DESCRIPTION,
        noun="row",
    )


def _check_ask_question(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    _text(v, node_id, config, "text", MAX_INTERACTIVE_TEXT, required=True, placeholders=True)
    save_to = config.get("save_to")
    if not isinstance(save_to, Mapping):
        v.config_error(node_id, "save_to", "Choose where to save the answer.")
    else:
        kind = save_to.get("kind")
        key = save_to.get("key")
        if kind not in SAVE_TO_KINDS:
            v.config_error(node_id, "save_to.kind", f"Choose one of: {', '.join(SAVE_TO_KINDS)}.")
        elif kind == "variable":
            if not isinstance(key, str) or not spec.VARIABLE_NAME_PATTERN.match(key):
                v.config_error(
                    node_id,
                    "save_to.key",
                    "Name the variable with lowercase letters, digits and _ (starting with a "
                    "letter, at most 40 characters).",
                )
        elif kind == "attribute":
            if not isinstance(key, str) or not key.strip():
                v.config_error(node_id, "save_to.key", "Enter the contact attribute key.")
            elif len(key.strip()) > MAX_ATTRIBUTE_KEY:
                v.config_error(
                    node_id,
                    "save_to.key",
                    f"An attribute key can have at most {MAX_ATTRIBUTE_KEY} characters.",
                )
    _choice(v, node_id, config, "answer_type", ANSWER_TYPES, default="text")
    retries = config.get("retries", 2)
    if not _is_int(retries) or not 0 <= retries <= MAX_RETRIES:
        v.config_error(node_id, "retries", f"Use a whole number from 0 to {MAX_RETRIES}.")
    _text(
        v,
        node_id,
        config,
        "retry_text",
        MAX_INTERACTIVE_TEXT,
        placeholders=True,
        label="retry text",
    )
    _minutes(v, node_id, config, "timeout_minutes")


def _check_condition(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    test = _choice(v, node_id, config, "test", CONDITION_TESTS)
    if test == "reply_contains":
        values = config.get("values")
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(value, str) and value.strip() for value in values)
        ):
            v.config_error(node_id, "values", "Add at least one word to look for.")
        elif len(values) > MAX_REPLY_VALUES:
            v.config_error(node_id, "values", f"Use at most {MAX_REPLY_VALUES} words.")
        elif any(len(value.strip()) > MAX_REPLY_VALUE_LENGTH for value in values):
            v.config_error(
                node_id, "values", f"A word can have at most {MAX_REPLY_VALUE_LENGTH} characters."
            )
    elif test in ("variable_equals", "variable_contains", "variable_empty"):
        variable = config.get("variable")
        if not isinstance(variable, str) or not _valid_variable_reference(variable.strip()):
            v.config_error(node_id, "variable", "Choose the variable to check.")
        if test != "variable_empty":
            _text(
                v,
                node_id,
                config,
                "value",
                MAX_CONDITION_VALUE,
                required=test == "variable_contains",
                label="value",
            )
    elif test == "has_tag":
        tag_id = _as_uuid(config.get("tag_id"))
        if tag_id is None or not Tag.objects.filter(workspace=v.workspace, pk=tag_id).exists():
            v.config_error(node_id, "tag_id", "Choose a tag from this workspace.")


def _check_tags(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    try:
        _clean_add_tags(v.workspace, config)
    except ConfigError as exc:
        _report_config_error(v, node_id, exc)


def _check_set_contact_field(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    field = _choice(v, node_id, config, "field", CONTACT_FIELD_TARGETS)
    if field == "attribute":
        key = config.get("key")
        if not isinstance(key, str) or not key.strip():
            v.config_error(node_id, "key", "Enter the contact attribute key.")
        elif len(key.strip()) > MAX_ATTRIBUTE_KEY:
            v.config_error(
                node_id, "key", f"An attribute key can have at most {MAX_ATTRIBUTE_KEY} characters."
            )
    _text(v, node_id, config, "value", MAX_FIELD_VALUE, placeholders=True, label="value")


def _check_assign(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    try:
        _clean_assign(v.workspace, config)
    except ConfigError as exc:
        _report_config_error(v, node_id, exc)


def _check_handover(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    _text(v, node_id, config, "text", MAX_TEXT_LENGTH, placeholders=True)
    if config.get("user_id") not in (None, ""):
        _check_assign(v, node_id, config)


def _check_opt_in_request(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    try:
        _clean_send_opt_in_request(v.workspace, config)
    except ConfigError as exc:
        _report_config_error(v, node_id, exc)
    _minutes(v, node_id, config, "no_reply_minutes")


def _check_send_template(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    try:
        _clean_send_template(v.workspace, config)
    except ConfigError as exc:
        _report_config_error(v, node_id, exc)
        return
    except serializers.ValidationError as exc:
        for field, messages in _flatten(exc.detail):
            v.config_error(node_id, field or "template_id", messages)
        return
    for index, param in enumerate(config.get("body_params") or []):
        if isinstance(param, Mapping) and param.get("source") == "static":
            for key in ("value", "fallback"):
                if isinstance(param.get(key), str):
                    _check_placeholders(v, node_id, f"body_params[{index}].{key}", param[key])
    template = (
        MessageTemplate.objects.filter(workspace=v.workspace, pk=_as_uuid(config["template_id"]))
        .only("status", "waba_id")
        .first()
    )
    if template is None:  # pragma: no cover - the cleaner checked it
        return
    if template.status != MessageTemplate.Status.APPROVED:
        v.error(
            "template_not_approved",
            "This template isn't approved by Meta yet, so it can't be sent.",
            node_id,
            "template_id",
        )
    waba_id = v.flow_waba_id
    if waba_id is not None and template.waba_id != waba_id:
        v.error(
            "template_waba_mismatch",
            TEMPLATE_WABA_MISMATCH.replace("the rule's number", "the flow's number"),
            node_id,
            "template_id",
        )


def _check_send_store(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    kind = _choice(v, node_id, config, "kind", STORE_KINDS)
    if kind == "collection":
        collection_id = _as_uuid(config.get("collection_id"))
        if (
            collection_id is None
            or not Collection.objects.filter(workspace=v.workspace, pk=collection_id).exists()
        ):
            v.config_error(node_id, "collection_id", "Choose a collection from your store.")
    if kind is not None and not entitlements.has_feature(v.workspace, entitlements.COMMERCE):
        v.warning(
            "commerce_not_available",
            "Your plan doesn't include the store, so this step will be skipped.",
            node_id,
        )


def _check_wait(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    amount = config.get("amount")
    unit = _choice(v, node_id, config, "unit", tuple(WAIT_UNITS))
    if not _is_int(amount) or not 1 <= amount <= MAX_TIMER_MINUTES:
        v.config_error(node_id, "amount", f"Use a whole number from 1 to {MAX_TIMER_MINUTES}.")
    elif unit is not None and amount * WAIT_UNITS[unit] > spec.MAX_WAIT_MINUTES:
        v.config_error(node_id, "amount", "A wait can be at most 30 days.")


def _check_go_to_flow(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    flow_id = _as_uuid(config.get("flow_id"))
    if v.flow is not None and flow_id == v.flow.pk:
        v.error("go_to_flow_self", "A flow can't go to itself.", node_id, "flow_id")
        return
    target = (
        Flow.objects.filter(workspace=v.workspace, pk=flow_id).only("status").first()
        if flow_id
        else None
    )
    if target is None:
        v.error("go_to_flow_missing", "Choose another flow of this workspace.", node_id, "flow_id")
    elif target.status != Flow.Status.ACTIVE:
        v.warning(
            "go_to_flow_inactive",
            "The target flow isn't active; the customer's session will end here until it is.",
            node_id,
            "flow_id",
        )


def _check_nothing(v: _Validator, node_id: str, config: Mapping[str, Any]) -> None:
    return None


_CONFIG_CHECKS: dict[str, Callable[[_Validator, str, Mapping[str, Any]], None]] = {
    spec.START: _check_start,
    spec.SEND_MESSAGE: _check_send_message,
    spec.SEND_BUTTONS: _check_send_buttons,
    spec.SEND_LIST: _check_send_list,
    spec.ASK_QUESTION: _check_ask_question,
    spec.CONDITION: _check_condition,
    spec.ADD_TAGS: _check_tags,
    spec.REMOVE_TAGS: _check_tags,
    spec.SET_CONTACT_FIELD: _check_set_contact_field,
    spec.ASSIGN: _check_assign,
    spec.HANDOVER: _check_handover,
    spec.OPT_IN_REQUEST: _check_opt_in_request,
    spec.SEND_TEMPLATE: _check_send_template,
    spec.SEND_STORE: _check_send_store,
    spec.WAIT: _check_wait,
    spec.GO_TO_FLOW: _check_go_to_flow,
    spec.END: _check_nothing,
}


# --- Helpers ------------------------------------------------------------------------------------


def _as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _flatten(detail: Any, prefix: str = "") -> list[tuple[str, str]]:
    """``(field path, message)`` pairs from a DRF error detail."""
    if isinstance(detail, Mapping):
        pairs = []
        for key, value in detail.items():
            pairs.extend(_flatten(value, f"{prefix}.{key}" if prefix else str(key)))
        return pairs
    if isinstance(detail, list):
        pairs = []
        for item in detail:
            pairs.extend(_flatten(item, prefix))
        return pairs
    return [(prefix, str(detail))]


def _safe_options(config: Mapping[str, Any]) -> dict[str, Any]:
    """``config`` with only well-formed button/row options, so handles never crash."""
    safe = dict(config)
    for key in ("buttons", "rows"):
        options = config.get(key)
        safe[key] = (
            [o for o in options if isinstance(o, Mapping) and isinstance(o.get("id"), str)]
            if isinstance(options, list)
            else []
        )
    return safe


def _handle_label(node: Mapping[str, Any], handle: str) -> str:
    """A readable name for a handle: the button or row title, else the handle."""
    config = node.get("config") if isinstance(node.get("config"), Mapping) else {}
    for prefix, key in (("button:", "buttons"), ("row:", "rows")):
        if handle.startswith(prefix):
            option_id = handle[len(prefix) :]
            for option in _safe_options(config)[key]:
                if option.get("id") == option_id and isinstance(option.get("title"), str):
                    return repr(option["title"])
    return repr(handle)


def _saved_variable(node: Mapping[str, Any]) -> str | None:
    if node.get("type") != spec.ASK_QUESTION:
        return None
    save_to = (node.get("config") or {}).get("save_to")
    if isinstance(save_to, Mapping) and save_to.get("kind") == "variable":
        key = save_to.get("key")
        return key if isinstance(key, str) else None
    return None


_PLACEHOLDER_FIELDS: dict[str, tuple[str, ...]] = {
    spec.SEND_MESSAGE: ("text",),
    spec.SEND_BUTTONS: ("text",),
    spec.SEND_LIST: ("text",),
    spec.ASK_QUESTION: ("text", "retry_text"),
    spec.SET_CONTACT_FIELD: ("value",),
    spec.HANDOVER: ("text",),
}


def _used_variables(node: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Flow variables (not built-ins) a node reads, as ``(name, field)``."""
    config = node.get("config")
    if not isinstance(config, Mapping):
        return []
    used: list[tuple[str, str]] = []
    for field in _PLACEHOLDER_FIELDS.get(node.get("type"), ()):
        value = config.get(field)
        if isinstance(value, str):
            used.extend((name, field) for name in spec.placeholders(value))
    if node.get("type") == spec.SEND_TEMPLATE:
        for index, param in enumerate(config.get("body_params") or []):
            if isinstance(param, Mapping) and param.get("source") == "static":
                for key in ("value", "fallback"):
                    if isinstance(param.get(key), str):
                        field = f"body_params[{index}].{key}"
                        used.extend((name, field) for name in spec.placeholders(param[key]))
    if node.get("type") == spec.CONDITION and str(config.get("test", "")).startswith("variable_"):
        variable = config.get("variable")
        if isinstance(variable, str):
            used.append((variable.strip(), "variable"))
    return [
        (name, field)
        for name, field in used
        if spec.VARIABLE_NAME_PATTERN.match(name) and name not in spec.BUILTIN_VARIABLES
    ]


def _ancestors(node_id: str, predecessors: Mapping[str, set[str]]) -> set[str]:
    seen: set[str] = set()
    queue = deque(predecessors.get(node_id, ()))
    while queue:
        current = queue.popleft()
        if current in seen:
            continue
        seen.add(current)
        queue.extend(predecessors.get(current, ()))
    return seen


def _long_timer_handle(node: Mapping[str, Any]) -> str | None:
    """The handle that follows a wait or timeout of 24 hours or more, if the node has one."""
    config = node.get("config")
    if not isinstance(config, Mapping):
        return None
    node_type = node.get("type")
    if node_type == spec.WAIT:
        amount, unit = config.get("amount"), config.get("unit")
        if _is_int(amount) and unit in WAIT_UNITS:
            return "next" if amount * WAIT_UNITS[unit] >= SERVICE_WINDOW_MINUTES else None
        return None
    key, handle = {
        spec.SEND_BUTTONS: ("no_reply_minutes", "no_reply"),
        spec.SEND_LIST: ("no_reply_minutes", "no_reply"),
        spec.OPT_IN_REQUEST: ("no_reply_minutes", "no_reply"),
        spec.ASK_QUESTION: ("timeout_minutes", "timeout"),
    }.get(node_type, (None, None))
    if key is None:
        return None
    minutes = config.get(key)
    return handle if _is_int(minutes) and minutes >= SERVICE_WINDOW_MINUTES else None


def _is_free_form(node: Mapping[str, Any]) -> bool:
    node_type = node.get("type")
    if node_type not in spec.FREE_FORM_NODE_TYPES:
        return False
    if node_type == spec.HANDOVER:
        text = (node.get("config") or {}).get("text")
        return isinstance(text, str) and bool(text.strip())
    return True


def _strongly_connected(adjacency: Mapping[str, list[str]]) -> list[list[str]]:
    """Tarjan's algorithm, iterative so large graphs don't hit the recursion limit."""
    index_of: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[list[str]] = []
    counter = 0
    for root in adjacency:
        if root in index_of:
            continue
        work = [(root, iter(adjacency[root]))]
        index_of[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index_of:
                    index_of[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(adjacency[child])))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index_of[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index_of[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(component)
    return components
