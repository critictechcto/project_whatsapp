"""Demo automations for ``manage.py seed_demo``. Safe to run repeatedly: existing rules and flows
(matched by name) and a business-hours schedule someone already set are left untouched."""

from django.db import transaction

from apps.tenants.models import Membership

from .models import AutomationRule, BusinessHours, Flow, FlowVersion

DEMO_SCHEDULE = [{"day": day, "start": "10:00", "end": "19:00"} for day in range(6)]  # Mon-Sat

DEMO_RULES = [
    {
        "name": "Price enquiry reply",
        "trigger": AutomationRule.Trigger.KEYWORD,
        "keywords": ["price", "prices", "rate"],
        "keyword_match": AutomationRule.KeywordMatch.CONTAINS,
        "priority": 10,
        "cooldown_minutes": 60,
        "stop_processing": True,
        "actions": [
            {
                "type": "send_text",
                "config": {
                    "text": (
                        "Thanks for asking! Our plans start at ₹499 a month. "
                        "Reply with the product name and we'll share the exact price."
                    )
                },
            }
        ],
    },
    {
        "name": "Away message",
        "trigger": AutomationRule.Trigger.OUTSIDE_BUSINESS_HOURS,
        "priority": 20,
        "cooldown_minutes": 240,
        "stop_processing": True,
        "actions": [
            {
                "type": "send_text",
                "config": {
                    "text": (
                        "Thanks for your message. We're open Monday to Saturday, 10 AM to 7 PM, "
                        "and will reply as soon as we're back."
                    )
                },
            }
        ],
    },
    {
        "name": "Welcome message",
        "trigger": AutomationRule.Trigger.FIRST_INBOUND,
        "priority": 30,
        "actions": [
            {
                "type": "send_text",
                "config": {"text": "Hi! Welcome. A member of our team will be with you shortly."},
            }
        ],
    },
]


LEAD_FLOW_NAME = "Lead capture"
LEAD_FLOW_KEYWORDS = ["lead"]


STEP_SPACING = 360  # px between steps; the editor lays flows out left to right


def _node(node_id: str, node_type: str, column: int, config: dict) -> dict:
    position = {"x": column * STEP_SPACING, "y": 0}
    return {"id": node_id, "type": node_type, "position": position, "config": config}


def _edge(source: str, handle: str, target: str) -> dict:
    return {
        "id": f"{source}-{handle}".replace(":", "-"),
        "source": source,
        "source_handle": handle,
        "target": target,
    }


def lead_capture_graph(assignee_id: str | None) -> dict:
    """Name, then city, then interest buttons, then assign (when there is a member) and thank."""
    interests = [("products", "Products"), ("pricing", "Pricing"), ("demo", "Book a demo")]
    nodes = [
        _node(
            "start",
            "start",
            0,
            {"trigger": "keyword", "keywords": LEAD_FLOW_KEYWORDS, "keyword_match": "exact"},
        ),
        _node(
            "ask_name",
            "ask_question",
            1,
            {
                "text": "Hi! What's your name?",
                "save_to": {"kind": "contact_name", "key": ""},
                "answer_type": "text",
                "retries": 2,
                "retry_text": "",
                "timeout_minutes": None,
            },
        ),
        _node(
            "ask_city",
            "ask_question",
            2,
            {
                "text": "Thanks {{contact.name}}! Which city are you in?",
                "save_to": {"kind": "attribute", "key": "city"},
                "answer_type": "text",
                "retries": 2,
                "retry_text": "",
                "timeout_minutes": None,
            },
        ),
        _node(
            "interest",
            "send_buttons",
            3,
            {
                "text": "What are you interested in?",
                "header": "",
                "footer": "",
                "buttons": [{"id": key, "title": title} for key, title in interests],
                "no_reply_minutes": None,
            },
        ),
        _node(
            "save_interest",
            "set_contact_field",
            4,
            {"field": "attribute", "key": "interest", "value": "{{last_reply}}"},
        ),
        _node(
            "thanks",
            "send_message",
            6,
            {
                "text": "Thanks {{contact.name}}! Someone from our team will message you soon.",
                "media_id": None,
                "media_type": None,
                "media_name": "",
            },
        ),
        _node("end", "end", 7, {}),
    ]
    edges = [
        _edge("start", "next", "ask_name"),
        _edge("ask_name", "answered", "ask_city"),
        _edge("ask_city", "answered", "interest"),
        *(_edge("interest", f"button:{key}", "save_interest") for key, _ in interests),
        _edge("thanks", "next", "end"),
    ]
    if assignee_id:
        nodes.append(_node("assign", "assign", 5, {"user_id": assignee_id}))
        edges += [_edge("save_interest", "next", "assign"), _edge("assign", "next", "thanks")]
    else:
        edges.append(_edge("save_interest", "next", "thanks"))
    return {"nodes": nodes, "edges": edges}


def seed_lead_flow(workspace) -> Flow:
    """The published "Lead capture" flow (keyword ``lead``). Left untouched when it exists."""
    existing = Flow.objects.filter(workspace=workspace, name=LEAD_FLOW_NAME).first()
    if existing is not None:
        return existing
    owner = (
        Membership.objects.filter(workspace=workspace)
        .order_by("created_at")
        .values_list("user_id", flat=True)
        .first()
    )
    graph = lead_capture_graph(str(owner) if owner else None)
    with transaction.atomic():
        flow = Flow.objects.create(
            workspace=workspace,
            name=LEAD_FLOW_NAME,
            draft_graph=graph,
            priority=10,
        )
        version = FlowVersion.objects.create(workspace=workspace, flow=flow, number=1, graph=graph)
        flow.published_version = version
        flow.status = Flow.Status.ACTIVE
        flow.trigger = "keyword"
        flow.keywords = LEAD_FLOW_KEYWORDS
        flow.keyword_match = "exact"
        flow.save()
    return flow


def seed(workspace) -> None:
    hours, _ = BusinessHours.objects.get_or_create(workspace=workspace)
    if not hours.schedule:
        hours.enabled = True
        hours.schedule = DEMO_SCHEDULE
        hours.save(update_fields=["enabled", "schedule", "updated_at"])

    for definition in DEMO_RULES:
        defaults = {key: value for key, value in definition.items() if key != "name"}
        AutomationRule.objects.get_or_create(
            workspace=workspace, name=definition["name"], defaults=defaults
        )

    seed_lead_flow(workspace)
