"""Flow publish checks (``flows/graph.py``): one passing graph per node type, every error and
warning, the shape check run on save and the start trigger copied onto the flow."""

import pytest
from rest_framework import serializers

from apps.accounts.factories import UserFactory
from apps.automations.factories import FlowFactory, simple_graph
from apps.automations.flows import spec
from apps.automations.flows.graph import (
    ERROR,
    WARNING,
    Issue,
    check_shape,
    has_errors,
    normalise_start,
    validate_graph,
)
from apps.automations.models import Flow
from apps.billing.tests.test_entitlements import set_status
from apps.catalog.factories import CollectionFactory
from apps.contacts.factories import TagFactory
from apps.inbox.factories import MediaAssetFactory
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.tenants.factories import MembershipFactory
from apps.whatsapp.factories import WhatsAppBusinessAccountFactory
from common.roles import Role

pytestmark = pytest.mark.django_db


def node(node_id: str, node_type: str, config: dict | None = None) -> dict:
    return {"id": node_id, "type": node_type, "position": {"x": 0, "y": 0}, "config": config or {}}


def edge(source: str, handle: str, target: str, edge_id: str | None = None) -> dict:
    return {
        "id": edge_id or f"{source}-{handle}-{target}".replace(":", "_")[:40],
        "source": source,
        "source_handle": handle,
        "target": target,
    }


START = node("start", "start", {"trigger": "keyword", "keywords": ["hi"], "keyword_match": "exact"})


def ready_graph(text: str = "Hi! How can we help?") -> dict:
    """``simple_graph`` plus an end node: ``send_message`` needs its ``next`` connected."""
    graph = simple_graph(text)
    graph["nodes"].append(node("done", "end"))
    graph["edges"].append(edge("welcome", "next", "done", "e_done"))
    return graph


def chain(node_type: str, config: dict, handles=()) -> dict:
    """``start → step``, and each of ``handles`` of ``step`` leading to its own end node."""
    nodes = [START, node("step", node_type, config)]
    edges = [edge("start", "next", "step")]
    for index, handle in enumerate(handles):
        nodes.append(node(f"end{index}", "end"))
        edges.append(edge("step", handle, f"end{index}", f"e{index}"))
    return {"nodes": nodes, "edges": edges}


def codes(issues, severity=None) -> list[str]:
    return [i.code for i in issues if severity is None or i.severity == severity]


def errors(issues) -> list[Issue]:
    return [i for i in issues if i.severity == ERROR]


def config_fields(issues) -> set[str]:
    return {i.field for i in issues if i.code == "invalid_config"}


@pytest.fixture
def check(workspace):
    def run(graph, flow=None):
        return validate_graph(graph, workspace=workspace, flow=flow)

    return run


# --- One passing graph per node type ------------------------------------------------------------


@pytest.fixture
def valid_configs(workspace, template, number):
    tag = TagFactory(workspace=workspace)
    member = MembershipFactory(workspace=workspace, role=Role.AGENT).user
    collection = CollectionFactory(workspace=workspace)
    target = FlowFactory(workspace=workspace, status=Flow.Status.ACTIVE)
    params = [
        {"source": "contact_field", "value": "name", "fallback": "there"},
        {"source": "static", "value": "#{{order}}", "fallback": ""},
    ]
    return {
        "send_message": ({"text": "Hello {{contact.name}}"}, ["next"]),
        "send_buttons": (
            {
                "text": "Pick one",
                "header": "Menu",
                "footer": "Reply anytime",
                "buttons": [{"id": "a", "title": "Sales"}, {"id": "b", "title": "Support"}],
                "no_reply_minutes": 30,
            },
            ["button:a", "button:b", "other", "no_reply"],
        ),
        "send_list": (
            {
                "text": "Our menu",
                "button_label": "View",
                "rows": [{"id": "r1", "title": "Cakes", "description": "Fresh"}],
                "no_reply_minutes": None,
            },
            ["row:r1", "other"],
        ),
        "ask_question": (
            {
                "text": "Your email?",
                "save_to": {"kind": "contact_email"},
                "answer_type": "email",
                "retries": 2,
                "retry_text": "",
                "timeout_minutes": 60,
            },
            ["answered", "invalid", "timeout"],
        ),
        "condition": ({"test": "has_tag", "tag_id": str(tag.pk)}, ["yes", "no"]),
        "add_tags": ({"tag_ids": [str(tag.pk)]}, ["next"]),
        "remove_tags": ({"tag_ids": [str(tag.pk)]}, ["next"]),
        "set_contact_field": (
            {"field": "attribute", "key": "city", "value": "{{last_reply}}"},
            ["next"],
        ),
        "assign": ({"user_id": str(member.pk)}, ["next"]),
        "handover": ({"text": "Connecting you to {{contact.name}}'s agent", "user_id": None}, []),
        "opt_in_request": ({"text": "Can we send offers?", "no_reply_minutes": 60}, ["yes"]),
        "send_template": (
            {"template_id": str(template.pk), "body_params": params},
            ["next", "failed"],
        ),
        "send_store": ({"kind": "collection", "collection_id": str(collection.pk)}, []),
        "wait": ({"amount": 2, "unit": "hours"}, ["next"]),
        "go_to_flow": ({"flow_id": str(target.pk)}, []),
        "end": ({}, []),
    }


@pytest.mark.parametrize("node_type", [t for t in spec.NODE_TYPES if t != "start"])
def test_a_valid_graph_per_node_type(check, valid_configs, workspace, number, node_type):
    config, handles = valid_configs[node_type]
    flow = FlowFactory(workspace=workspace, phone_number=number)

    issues = check(chain(node_type, config, handles), flow=flow)

    assert errors(issues) == []
    if node_type == "send_template":
        # ``{{order}}`` is not saved by any question.
        assert codes(issues) == ["variable_not_saved"]


def test_open_ends_block_publishing(check):
    assert check(ready_graph()) == []
    # The factory graph ends on a send_message whose required ``next`` isn't connected.
    issues = check(simple_graph())
    assert [(i.code, i.node_id, i.field) for i in issues] == [
        ("handle_not_connected", "welcome", "next")
    ]
    assert codes(check(spec.default_graph())) == ["handle_not_connected"]


def test_every_start_trigger(check):
    for trigger in ("first_inbound", "new_contact", "manual"):
        graph = chain("end", {})
        graph["nodes"][0] = node("start", "start", {"trigger": trigger})
        graph["edges"] = [edge("start", "next", "step")]
        assert check(graph) == [], trigger


# --- Structure ----------------------------------------------------------------------------------


def test_not_a_graph(check):
    assert codes(check(None)) == ["invalid_graph"]
    assert codes(check({"nodes": {}, "edges": []})) == ["invalid_graph"]


def test_start_must_exist_once(check):
    assert "missing_start" in codes(check({"nodes": [node("end", "end")], "edges": []}))

    graph = simple_graph()
    graph["nodes"].append(node("start2", "start", {"trigger": "manual"}))
    graph["edges"].append(edge("start2", "next", "welcome", "e2"))
    issues = check(graph)
    assert [(i.code, i.node_id) for i in issues if i.code == "multiple_starts"] == [
        ("multiple_starts", "start2")
    ]


def test_unknown_types_and_bad_ids(check):
    graph = simple_graph()
    graph["nodes"] += [node("x", "teleport"), node("bad id!", "end"), node("welcome", "end")]
    issues = check(graph)
    assert {"unknown_node_type", "invalid_id", "duplicate_node_id"} <= set(codes(issues))
    assert next(i for i in issues if i.code == "unknown_node_type").node_id == "x"


def test_size_limits(check):
    nodes = [START] + [node(f"n{i}", "end") for i in range(spec.MAX_NODES)]
    edges = [edge("start", "next", "n0")] + [
        edge("n0", "next", "n1", f"e{i}") for i in range(spec.MAX_EDGES)
    ]
    issues = check({"nodes": nodes, "edges": edges})
    assert {"too_many_nodes", "too_many_edges"} <= set(codes(issues))


def test_edge_errors(check):
    graph = {
        "nodes": [
            START,
            node("msg", "send_message", {"text": "Hi"}),
            node("btn", "send_buttons", {"text": "Pick", "buttons": [{"id": "a", "title": "A"}]}),
            node("end", "end"),
        ],
        "edges": [
            edge("start", "next", "msg", "e1"),
            edge("msg", "next", "btn", "e1"),  # duplicate edge id
            edge("msg", "next", "btn", "e2"),
            edge("msg", "next", "end", "e3"),  # second edge from the same handle
            edge("btn", "button:a", "end", "e4"),
            edge("btn", "no_reply", "end", "e5"),  # no timer set
            edge("btn", "button:zz", "end", "e6"),  # no such button
            edge("btn", "other", "start", "e7"),  # into start
            edge("btn", "other", "ghost", "e8"),
            edge("ghost", "next", "end", "e9"),
        ],
    }
    issues = check(graph)
    found = codes(issues)
    for code in (
        "duplicate_edge_id",
        "duplicate_handle_edge",
        "unknown_handle",
        "edge_into_start",
        "edge_target_missing",
        "edge_source_missing",
    ):
        assert code in found, code
    unknown = [(i.node_id, i.field) for i in issues if i.code == "unknown_handle"]
    assert unknown == [("btn", "no_reply"), ("btn", "button:zz")]


def test_unreachable_node(check):
    graph = ready_graph()
    graph["nodes"].append(node("orphan", "end"))
    issues = check(graph)
    assert [(i.code, i.node_id) for i in errors(issues)] == [("unreachable_node", "orphan")]


def test_several_starts_still_check_the_rest(check):
    graph = ready_graph()
    graph["nodes"] += [node("start2", "start", {"trigger": "manual"}), node("orphan", "end")]
    graph["edges"].append(edge("start2", "next", "welcome", "e_s2"))
    issues = check(graph)
    assert [(i.code, i.node_id) for i in errors(issues)] == [
        ("multiple_starts", "start2"),
        ("unreachable_node", "orphan"),
    ]


def test_required_and_optional_handles(check):
    config = {"text": "Pick", "buttons": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}]}
    issues = check(chain("send_buttons", config, ["button:a"]))
    assert [(i.code, i.field) for i in errors(issues)] == [("handle_not_connected", "button:b")]
    assert [(i.code, i.field) for i in issues if i.severity == WARNING] == [
        ("optional_handle_not_connected", "other")
    ]

    question = {"text": "Name?", "save_to": {"kind": "contact_name"}}
    issues = check(chain("ask_question", question, []))
    assert [(i.code, i.field) for i in issues] == [
        ("handle_not_connected", "answered"),
        ("optional_handle_not_connected", "invalid"),
    ]

    issues = check(chain("condition", {"test": "business_hours"}, ["yes"]))
    assert [(i.code, i.field) for i in issues] == [("handle_not_connected", "no")]

    # Opt-in handles are all optional.
    assert check(chain("opt_in_request", {"text": "Offers?"}, [])) == []


def test_loops_must_wait(check, workspace):
    tag = TagFactory(workspace=workspace)
    graph = {
        "nodes": [
            START,
            node("cond", "condition", {"test": "business_hours"}),
            node("tag", "add_tags", {"tag_ids": [str(tag.pk)]}),
            node("end", "end"),
        ],
        "edges": [
            edge("start", "next", "cond"),
            edge("cond", "yes", "tag"),
            edge("tag", "next", "cond"),
            edge("cond", "no", "end"),
        ],
    }
    issues = check(graph)
    assert codes(issues) == ["cycle_without_wait"]
    assert "cond" in issues[0].message and "tag" in issues[0].message

    # The same loop through a question is fine.
    graph["nodes"].append(
        node("ask", "ask_question", {"text": "Again?", "save_to": {"kind": "contact_name"}})
    )
    graph["edges"][2] = edge("tag", "next", "ask")
    graph["edges"] += [edge("ask", "answered", "cond"), edge("ask", "invalid", "end")]
    assert check(graph) == []


def test_self_loop_without_wait(check):
    graph = {
        "nodes": [START, node("cond", "condition", {"test": "business_hours"}), node("end", "end")],
        "edges": [
            edge("start", "next", "cond"),
            edge("cond", "yes", "cond"),
            edge("cond", "no", "end"),
        ],
    }
    assert codes(check(graph)) == ["cycle_without_wait"]


def test_a_wait_breaks_a_loop(check):
    graph = {
        "nodes": [
            START,
            node("msg", "send_message", {"text": "Still there?"}),
            node("wait", "wait", {"amount": 1, "unit": "hours"}),
        ],
        "edges": [
            edge("start", "next", "msg"),
            edge("msg", "next", "wait"),
            edge("wait", "next", "msg"),
        ],
    }
    assert check(graph) == []


# --- Node configs -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("node_type", "config", "fields"),
    [
        ("start", {"trigger": "nope"}, {"trigger"}),
        ("start", {"trigger": "keyword", "keywords": []}, {"keywords"}),
        ("start", {"trigger": "keyword", "keywords": ["  "]}, {"keywords"}),
        ("start", {"trigger": "keyword", "keywords": "hi"}, {"keywords"}),
        (
            "start",
            {"trigger": "keyword", "keywords": [f"k{i}" for i in range(51)]},
            {"keywords"},
        ),
        (
            "start",
            {"trigger": "keyword", "keywords": ["hi"], "keyword_match": "x"},
            {"keyword_match"},
        ),
        ("send_message", {"text": ""}, {"text"}),
        ("send_message", {"text": "x" * 4097}, {"text"}),
        ("send_message", {"text": 5}, {"text"}),
        ("send_message", {"text": "Hi", "media_type": "audio"}, {"media_type"}),
        ("send_message", {"text": "Hi", "media_name": "x" * 256}, {"media_name"}),
        ("send_message", {"text": "", "media_id": "not-a-file"}, {"media_id"}),
        ("send_buttons", {"text": "", "buttons": [{"id": "a", "title": "A"}]}, {"text"}),
        ("send_buttons", {"text": "Pick", "buttons": []}, {"buttons"}),
        (
            "send_buttons",
            {"text": "Pick", "buttons": [{"id": f"b{i}", "title": f"B{i}"} for i in range(4)]},
            {"buttons"},
        ),
        (
            "send_buttons",
            {"text": "Pick", "buttons": [{"id": "a", "title": "x" * 21}]},
            {"buttons[0].title"},
        ),
        (
            "send_buttons",
            {"text": "Pick", "buttons": [{"id": "a", "title": "A"}, {"id": "a", "title": "B"}]},
            {"buttons[1].id"},
        ),
        (
            "send_buttons",
            {"text": "Pick", "buttons": [{"id": "a", "title": "Yes"}, {"id": "b", "title": "yes"}]},
            {"buttons[1].title"},
        ),
        (
            "send_buttons",
            {"text": "Pick", "header": "h" * 61, "buttons": [{"id": "a", "title": "A"}]},
            {"header"},
        ),
        (
            "send_buttons",
            {"text": "Pick", "buttons": [{"id": "a", "title": "A"}], "no_reply_minutes": 0},
            {"no_reply_minutes"},
        ),
        (
            "send_buttons",
            {"text": "Pick", "buttons": [{"id": "a", "title": "A"}], "no_reply_minutes": True},
            {"no_reply_minutes"},
        ),
        ("send_list", {"text": "Menu", "rows": [{"id": "r", "title": "R"}]}, {"button_label"}),
        (
            "send_list",
            {
                "text": "Menu",
                "button_label": "View",
                "rows": [{"id": f"r{i}", "title": f"R{i}"} for i in range(11)],
            },
            {"rows"},
        ),
        (
            "send_list",
            {
                "text": "Menu",
                "button_label": "View",
                "rows": [{"id": "r", "title": "x" * 25, "description": "d" * 73}],
            },
            {"rows[0].title", "rows[0].description"},
        ),
        ("ask_question", {"text": "Q?"}, {"save_to"}),
        ("ask_question", {"text": "Q?", "save_to": {"kind": "variable"}}, {"save_to.key"}),
        (
            "ask_question",
            {"text": "Q?", "save_to": {"kind": "variable", "key": "Bad Name"}},
            {"save_to.key"},
        ),
        ("ask_question", {"text": "Q?", "save_to": {"kind": "attribute"}}, {"save_to.key"}),
        ("ask_question", {"text": "Q?", "save_to": {"kind": "elsewhere"}}, {"save_to.kind"}),
        (
            "ask_question",
            {
                "text": "Q?",
                "save_to": {"kind": "contact_name"},
                "answer_type": "colour",
                "retries": 6,
                "timeout_minutes": 10081,
            },
            {"answer_type", "retries", "timeout_minutes"},
        ),
        ("condition", {"test": "magic"}, {"test"}),
        ("condition", {"test": "reply_contains", "values": []}, {"values"}),
        (
            "condition",
            {"test": "reply_contains", "values": [f"w{i}" for i in range(21)]},
            {"values"},
        ),
        ("condition", {"test": "variable_equals", "variable": "Bad!", "value": "x"}, {"variable"}),
        ("condition", {"test": "variable_contains", "variable": "city", "value": ""}, {"value"}),
        (
            "condition",
            {"test": "variable_equals", "variable": "city", "value": "x" * 257},
            {"value"},
        ),
        ("condition", {"test": "has_tag", "tag_id": "nope"}, {"tag_id"}),
        ("add_tags", {"tag_ids": []}, {"tag_ids"}),
        ("remove_tags", {"tag_ids": ["not-a-uuid"]}, {"tag_ids"}),
        ("set_contact_field", {"field": "phone", "value": "x"}, {"field"}),
        ("set_contact_field", {"field": "attribute", "value": "x"}, {"key"}),
        ("set_contact_field", {"field": "name", "value": "x" * 1025}, {"value"}),
        ("assign", {"user_id": None}, {"user_id"}),
        ("handover", {"text": "x" * 4097}, {"text"}),
        ("handover", {"user_id": "00000000-0000-0000-0000-000000000000"}, {"user_id"}),
        ("opt_in_request", {"text": ""}, {"text"}),
        (
            "opt_in_request",
            {"text": "Offers?", "yes_label": "Same", "no_label": "same"},
            {"no_label"},
        ),
        ("opt_in_request", {"text": "Offers?", "no_reply_minutes": -1}, {"no_reply_minutes"}),
        ("send_template", {"template_id": "nope"}, {"template_id"}),
        ("send_store", {"kind": "mall"}, {"kind"}),
        ("send_store", {"kind": "collection"}, {"collection_id"}),
        ("wait", {"amount": 0, "unit": "minutes"}, {"amount"}),
        ("wait", {"amount": 5, "unit": "weeks"}, {"unit"}),
        ("wait", {"amount": 31, "unit": "days"}, {"amount"}),
    ],
)
def test_invalid_configs(check, node_type, config, fields):
    graph = chain(node_type, config, spec.required_handles({"type": node_type, "config": config}))

    issues = check(graph)

    assert config_fields(issues) == fields
    assert all(i.node_id in ("step", "start") for i in issues if i.code == "invalid_config")


def test_config_must_be_an_object(check):
    graph = chain("end", {})
    graph["nodes"][1]["config"] = ["nope"]
    assert codes(check(graph)) == ["invalid_config"]


def test_placeholders(check):
    text = (
        "Hi {{name}} {{contact.name}} {{attr.city}} {{last_reply}} "
        "{{Bad}} {{contact.age}} {{attr.}}"
    )
    issues = check(chain("send_message", {"text": text}, ["next"]))
    bad = [i.message.split(" ")[0] for i in issues if i.code == "invalid_placeholder"]
    assert bad == ["{{Bad}}", "{{contact.age}}", "{{attr.}}"]
    assert all(i.field == "text" for i in issues if i.code == "invalid_placeholder")


def test_workspace_references(check, workspace, other_workspace):
    foreign_tag = TagFactory(workspace=other_workspace)
    outsider = UserFactory()
    foreign_collection = CollectionFactory(workspace=other_workspace)
    for node_type, config, field in [
        ("add_tags", {"tag_ids": [str(foreign_tag.pk)]}, "tag_ids"),
        ("condition", {"test": "has_tag", "tag_id": str(foreign_tag.pk)}, "tag_id"),
        ("assign", {"user_id": str(outsider.pk)}, "user_id"),
        (
            "send_store",
            {"kind": "collection", "collection_id": str(foreign_collection.pk)},
            "collection_id",
        ),
    ]:
        graph = chain(node_type, config, spec.required_handles({"type": node_type}))
        assert config_fields(check(graph)) == {field}, node_type


# --- Templates ----------------------------------------------------------------------------------


def template_config(template) -> dict:
    return {
        "template_id": str(template.pk),
        "body_params": [
            {"source": "contact_field", "value": "name", "fallback": ""},
            {"source": "attribute", "value": "order_id", "fallback": ""},
        ],
    }


def test_template_checks(check, workspace, number, template, other_workspace):
    flow = FlowFactory(workspace=workspace, phone_number=number)
    assert check(chain("send_template", template_config(template), ["next"]), flow=flow) == []

    other_waba = WhatsAppBusinessAccountFactory(workspace=workspace)
    elsewhere = MessageTemplateFactory(waba=other_waba, status=MessageTemplate.Status.APPROVED)
    issues = check(chain("send_template", template_config(elsewhere), ["next"]), flow=flow)
    assert [(i.code, i.field) for i in issues] == [("template_waba_mismatch", "template_id")]
    assert "flow's number" in issues[0].message
    # A flow for every number accepts any WABA of the workspace.
    flow.phone_number = None
    assert check(chain("send_template", template_config(elsewhere), ["next"]), flow=flow) == []

    draft = MessageTemplateFactory(waba=number.waba)
    issues = check(chain("send_template", template_config(draft), ["next"]))
    assert codes(issues) == ["template_not_approved"]

    foreign = MessageTemplateFactory(
        waba=WhatsAppBusinessAccountFactory(workspace=other_workspace),
        status=MessageTemplate.Status.APPROVED,
    )
    issues = check(chain("send_template", template_config(foreign), ["next"]))
    assert config_fields(issues) == {"template_id"}

    wrong_count = {"template_id": str(template.pk), "body_params": []}
    assert config_fields(check(chain("send_template", wrong_count, ["next"]))) == {"body_params"}


# --- go_to_flow ---------------------------------------------------------------------------------


def test_go_to_flow(check, workspace, other_workspace):
    flow = FlowFactory(workspace=workspace)
    paused = FlowFactory(workspace=workspace, status=Flow.Status.PAUSED)
    foreign = FlowFactory(workspace=other_workspace, status=Flow.Status.ACTIVE)

    assert codes(check(chain("go_to_flow", {"flow_id": str(flow.pk)}), flow=flow)) == [
        "go_to_flow_self"
    ]
    assert codes(check(chain("go_to_flow", {"flow_id": str(foreign.pk)}), flow=flow)) == [
        "go_to_flow_missing"
    ]
    assert codes(check(chain("go_to_flow", {"flow_id": "nope"}), flow=flow)) == [
        "go_to_flow_missing"
    ]
    issues = check(chain("go_to_flow", {"flow_id": str(paused.pk)}), flow=flow)
    assert [(i.severity, i.code) for i in issues] == [(WARNING, "go_to_flow_inactive")]


# --- Warnings -----------------------------------------------------------------------------------


def test_variable_used_before_it_is_saved(check):
    ask = node(
        "ask",
        "ask_question",
        {"text": "Your city?", "save_to": {"kind": "variable", "key": "city"}},
    )
    early = node("early", "send_message", {"text": "Hi from {{city}}"})
    late = node("late", "send_message", {"text": "Delivering to {{city}}, {{contact.name}}"})
    cond = node("cond", "condition", {"test": "variable_empty", "variable": "zone"})
    graph = {
        "nodes": [START, early, ask, late, cond, node("end", "end")],
        "edges": [
            edge("start", "next", "early"),
            edge("early", "next", "ask"),
            edge("ask", "answered", "late"),
            edge("ask", "invalid", "end"),
            edge("late", "next", "cond"),
            edge("cond", "yes", "end", "y"),
            edge("cond", "no", "end", "n"),
        ],
    }
    issues = check(graph)
    assert [(i.severity, i.code, i.node_id, i.field) for i in issues] == [
        (WARNING, "variable_not_saved", "early", "text"),
        (WARNING, "variable_not_saved", "cond", "variable"),
    ]


def test_free_form_after_a_long_wait(check):
    graph = {
        "nodes": [
            START,
            node("wait", "wait", {"amount": 1, "unit": "days"}),
            node("cond", "condition", {"test": "business_hours"}),
            node("msg", "send_message", {"text": "Still interested?"}),
            node("after", "send_message", {"text": "Not warned: the first send fails first"}),
            node("handover", "handover", {"text": ""}),
            node("end", "end"),
        ],
        "edges": [
            edge("after", "next", "end"),
            edge("start", "next", "wait"),
            edge("wait", "next", "cond"),
            edge("cond", "yes", "msg"),
            edge("cond", "no", "handover"),
            edge("msg", "next", "after"),
        ],
    }
    issues = check(graph)
    assert [(i.severity, i.code, i.node_id) for i in issues] == [
        (WARNING, "free_form_after_long_wait", "msg")
    ]

    graph["nodes"][1] = node("wait", "wait", {"amount": 23, "unit": "hours"})
    assert check(graph) == []


@pytest.mark.parametrize(
    ("node_type", "config", "handle"),
    [
        (
            "send_buttons",
            {"text": "Pick", "buttons": [{"id": "a", "title": "A"}], "no_reply_minutes": 1440},
            "no_reply",
        ),
        ("opt_in_request", {"text": "Offers?", "no_reply_minutes": 2000}, "no_reply"),
        (
            "ask_question",
            {"text": "Q?", "save_to": {"kind": "contact_name"}, "timeout_minutes": 1440},
            "timeout",
        ),
    ],
)
def test_free_form_after_a_long_timeout(check, node_type, config, handle):
    graph = chain(node_type, config, spec.required_handles({"type": node_type, "config": config}))
    graph["nodes"].append(node("late", "send_message", {"text": "Hello again"}))
    graph["edges"].append(edge("step", handle, "late", "late"))
    graph["nodes"].append(node("tpl_end", "end"))

    issues = check(graph)

    assert ("free_form_after_long_wait", "late") in [(i.code, i.node_id) for i in issues]


def test_store_warns_without_commerce(check, workspace):
    set_status(workspace, "active", plan="marketer")
    issues = check(chain("send_store", {"kind": "shop_menu"}))
    assert [(i.severity, i.code) for i in issues] == [(WARNING, "commerce_not_available")]


def test_issue_helpers():
    issue = Issue(ERROR, "x", "Message")
    assert issue.as_dict() == {
        "severity": "error",
        "code": "x",
        "message": "Message",
        "node_id": None,
        "field": None,
    }
    assert has_errors([issue]) and not has_errors([Issue(WARNING, "y", "m")])


# --- Shape check and start ----------------------------------------------------------------------


def shape_errors(graph) -> dict:
    with pytest.raises(serializers.ValidationError) as exc_info:
        check_shape(graph)
    return exc_info.value.detail


def test_check_shape_accepts_drafts_with_open_ends():
    check_shape(simple_graph())
    check_shape(spec.default_graph())
    check_shape({"nodes": [node("a", "send_message")], "edges": []})  # no start yet


def test_check_shape_errors():
    assert "nodes" in shape_errors({"edges": []})
    assert shape_errors("x")
    too_many = {"nodes": [node(f"n{i}", "end") for i in range(201)], "edges": []}
    assert "nodes" in shape_errors(too_many)

    graph = simple_graph()
    graph["nodes"] += [
        node("welcome", "end"),
        node("start2", "start"),
        node("bad id", "end"),
        node("x", "teleport"),
    ]
    graph["edges"] += [edge("start", "next", "ghost", "e1"), edge("nowhere", "next", "x", "bad id")]
    detail = shape_errors(graph)
    assert set(detail["nodes"]) == {"2", "3", "4", "5"}
    assert "id" in detail["nodes"]["2"] and "type" in detail["nodes"]["3"]
    assert set(detail["edges"]["1"]) == {"id", "target"}
    assert set(detail["edges"]["2"]) == {"id", "source"}


def test_normalise_start():
    graph = simple_graph()
    graph["nodes"][0]["config"] = {
        "trigger": "keyword",
        "keywords": ["  Hello  THERE ", "hello there", "Hi"],
        "keyword_match": "contains",
    }
    assert normalise_start(graph) == ("keyword", ["hello there", "hi"], "contains")
    assert normalise_start(spec.default_graph()) == ("manual", [], "exact")
    assert normalise_start({"nodes": [], "edges": []}) == (None, [], "exact")


def test_send_message_with_an_uploaded_file(check, workspace, other_workspace):
    image = MediaAssetFactory(workspace=workspace, mime_type="image/jpeg", file_name="menu.jpg")
    audio = MediaAssetFactory(workspace=workspace, mime_type="audio/ogg", file_name="hi.ogg")
    elsewhere = MediaAssetFactory(workspace=other_workspace, mime_type="image/png")

    def fields(config):
        return config_fields(check(chain("send_message", config)))

    # A file needs no text; the text becomes its caption.
    assert (
        fields({"media_id": str(image.pk), "media_type": "image", "media_name": "menu.jpg"})
        == set()
    )
    assert fields({"text": "x" * 1025, "media_id": str(image.pk)}) == {"text"}
    assert fields({"text": "x" * 1025}) == set()
    assert fields({"media_id": str(audio.pk)}) == {"media_id"}
    assert fields({"media_id": str(elsewhere.pk)}) == {"media_id"}
