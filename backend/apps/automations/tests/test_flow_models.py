import pytest
from django.db import IntegrityError, transaction

from apps.automations.factories import FlowFactory, FlowSessionFactory
from apps.automations.flows import spec
from apps.automations.models import FlowSession

pytestmark = pytest.mark.django_db


def test_new_flow_gets_the_default_graph():
    flow = FlowFactory(draft_graph=spec.default_graph())
    assert flow.status == "draft"
    assert spec.start_node(flow.draft_graph)["config"]["trigger"] == "manual"


def test_one_live_session_per_conversation():
    session = FlowSessionFactory()
    with pytest.raises(IntegrityError), transaction.atomic():
        FlowSessionFactory(conversation=session.conversation, workspace=session.workspace)
    session.status = FlowSession.Status.COMPLETED
    session.save()
    assert FlowSessionFactory(
        conversation=session.conversation, workspace=session.workspace
    ).is_live


def test_spec_handles():
    node = {"type": "send_buttons", "config": {"buttons": [{"id": "a"}, {"id": "b"}]}}
    assert spec.handles(node) == ("button:a", "button:b", "other", "no_reply")
    assert spec.required_handles(node) == ("button:a", "button:b")
    assert spec.required_handles({"type": "opt_in_request", "config": {}}) == ()
    graph = spec.default_graph()
    assert spec.outgoing(graph, "start", "next") is None
    assert spec.placeholders("Hi {{ name }}, from {{attr.city}}") == ["name", "attr.city"]
