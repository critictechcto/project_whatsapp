import factory

from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.tenants.factories import WorkspaceFactory

from .models import AutomationRule, AutomationRun, BusinessHours, Flow, FlowSession, FlowVersion


class AutomationRuleFactory(factory.django.DjangoModelFactory):
    """An active ``PRICE`` keyword rule that replies with text."""

    class Meta:
        model = AutomationRule

    workspace = factory.SubFactory(WorkspaceFactory)
    name = factory.Sequence(lambda n: f"Rule {n}")
    trigger = AutomationRule.Trigger.KEYWORD
    keywords = factory.LazyFunction(lambda: ["price"])
    keyword_match = AutomationRule.KeywordMatch.EXACT
    actions = factory.LazyFunction(
        lambda: [{"type": "send_text", "config": {"text": "Our prices start at ₹499."}}]
    )


class BusinessHoursFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = BusinessHours
        django_get_or_create = ("workspace",)

    workspace = factory.SubFactory(WorkspaceFactory)
    enabled = True
    schedule = factory.LazyFunction(
        lambda: [{"day": day, "start": "10:00", "end": "19:00"} for day in range(6)]
    )


class AutomationRunFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = AutomationRun

    message = factory.SubFactory(MessageFactory, inbound=True)
    conversation = factory.SelfAttribute("message.conversation")
    workspace = factory.SelfAttribute("message.workspace")
    rule = factory.SubFactory(AutomationRuleFactory, workspace=factory.SelfAttribute("..workspace"))
    status = AutomationRun.Status.SUCCEEDED
    detail = "Ran 1 action(s)."


def simple_graph(text: str = "Hi! How can we help?") -> dict:
    """A keyword ``hi`` start and one text message. Its ``next`` handle is open, so it fails the
    publish checks (fine for runtime tests, where an open handle ends the session)."""
    return {
        "nodes": [
            {
                "id": "start",
                "type": "start",
                "position": {"x": 0, "y": 0},
                "config": {"trigger": "keyword", "keywords": ["hi"], "keyword_match": "exact"},
            },
            {
                "id": "welcome",
                "type": "send_message",
                "position": {"x": 0, "y": 160},
                "config": {"text": text},
            },
        ],
        "edges": [{"id": "e1", "source": "start", "source_handle": "next", "target": "welcome"}],
    }


class FlowFactory(factory.django.DjangoModelFactory):
    """A draft flow with :func:`simple_graph` (not published; use ``FlowVersionFactory``)."""

    class Meta:
        model = Flow

    workspace = factory.SubFactory(WorkspaceFactory)
    name = factory.Sequence(lambda n: f"Flow {n}")
    draft_graph = factory.LazyFunction(simple_graph)


class FlowVersionFactory(factory.django.DjangoModelFactory):
    """Version 1 of a flow, with the flow's draft graph. Doesn't publish the flow by itself."""

    class Meta:
        model = FlowVersion

    flow = factory.SubFactory(FlowFactory)
    workspace = factory.SelfAttribute("flow.workspace")
    number = factory.Sequence(lambda n: n + 1)
    graph = factory.LazyAttribute(lambda o: o.flow.draft_graph)


class FlowSessionFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = FlowSession

    version = factory.SubFactory(FlowVersionFactory)
    flow = factory.SelfAttribute("version.flow")
    workspace = factory.SelfAttribute("flow.workspace")
    conversation = factory.SubFactory(
        ConversationFactory, workspace=factory.SelfAttribute("..workspace")
    )
    contact = factory.SelfAttribute("conversation.contact")
    status = FlowSession.Status.WAITING_REPLY
    current_node = "welcome"
