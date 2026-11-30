import pytest

from apps.automations import demo
from apps.automations.flows import spec
from apps.automations.models import AutomationRule, BusinessHours, Flow

pytestmark = pytest.mark.django_db


def test_seed_is_idempotent(workspace):
    demo.seed(workspace)
    demo.seed(workspace)

    rules = AutomationRule.objects.filter(workspace=workspace)
    assert sorted(rules.values_list("trigger", flat=True)) == [
        "first_inbound",
        "keyword",
        "outside_business_hours",
    ]
    assert rules.get(trigger="keyword").keywords == ["price", "prices", "rate"]
    hours = BusinessHours.objects.get(workspace=workspace)
    assert hours.enabled
    assert hours.schedule == [{"day": day, "start": "10:00", "end": "19:00"} for day in range(6)]


def test_seed_keeps_existing_hours_and_rules(workspace):
    custom = [{"day": 0, "start": "08:00", "end": "12:00"}]
    BusinessHours.objects.create(workspace=workspace, enabled=False, schedule=custom)
    AutomationRule.objects.create(
        workspace=workspace, name="Welcome message", trigger="new_contact", actions=[]
    )

    demo.seed(workspace)

    hours = BusinessHours.objects.get(workspace=workspace)
    assert (hours.enabled, hours.schedule) == (False, custom)
    assert AutomationRule.objects.get(workspace=workspace, name="Welcome message").trigger == (
        "new_contact"
    )
    assert AutomationRule.objects.filter(workspace=workspace).count() == 3


def test_seed_publishes_the_lead_capture_flow_once(workspace, user):
    demo.seed(workspace)
    demo.seed(workspace)

    flow = Flow.objects.get(workspace=workspace)
    assert flow.name == demo.LEAD_FLOW_NAME
    assert flow.status == Flow.Status.ACTIVE
    assert (flow.trigger, flow.keywords, flow.keyword_match) == ("keyword", ["lead"], "exact")
    assert flow.published_version.number == 1
    assert flow.published_version.graph == flow.draft_graph
    graph = flow.published_version.graph
    types = [node["type"] for node in graph["nodes"]]
    assert types[:4] == ["start", "ask_question", "ask_question", "send_buttons"]
    assign = next(node for node in graph["nodes"] if node["type"] == "assign")
    assert assign["config"]["user_id"] == str(user.pk)
    for node in graph["nodes"]:
        for handle in spec.required_handles(node):
            assert spec.outgoing(graph, node["id"], handle), (node["id"], handle)


def test_lead_capture_graph_without_members_skips_assign():
    graph = demo.lead_capture_graph(None)

    assert "assign" not in [node["type"] for node in graph["nodes"]]
    assert spec.outgoing(graph, "save_interest", "next") == "thanks"
