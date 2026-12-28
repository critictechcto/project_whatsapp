"""Rules and flow steps that send a template with a copy-code (offer code) button, and templates
UpChatz can't send."""

import pytest

from apps.automations.engine import process_inbound
from apps.automations.factories import AutomationRuleFactory
from apps.automations.flows import engine as flow_engine
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from common.roles import Role

from .test_flow_engine import edge, node, publish, start
from .test_header_media import action, config_errors, rule_body

pytestmark = pytest.mark.django_db

RULES = "/api/v1/automations/rules/"
COUPON = {"type": "button", "sub_type": "copy_code", "index": "0"}


@pytest.fixture
def offer_template(number):
    return MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        category=MessageTemplate.Category.MARKETING,
        components=[
            {"type": "BODY", "text": "Our Diwali sale is live."},
            {"type": "BUTTONS", "buttons": [{"type": "COPY_CODE", "example": "SAVE10"}]},
        ],
    )


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (None, "Enter the offer code."),
        ("SAVE 10", "The offer code can't contain spaces."),
        ("A" * 21, "The offer code can have at most 20 characters."),
    ],
)
def test_rule_needs_a_valid_offer_code(auth_client, offer_template, code, message):
    config = {} if code is None else {"coupon_code": code}

    response = auth_client(Role.ADMIN).post(
        RULES, rule_body(action(offer_template, **config)), format="json"
    )

    assert config_errors(response)["coupon_code"] == [message]


def test_rule_takes_a_20_character_code(auth_client, offer_template):
    response = auth_client(Role.ADMIN).post(
        RULES, rule_body(action(offer_template, coupon_code="C" * 20)), format="json"
    )

    assert response.status_code == 201, response.content
    assert response.json()["actions"][0]["config"]["coupon_code"] == "C" * 20


def test_rule_stores_the_offer_code(auth_client, offer_template, number):
    plain = MessageTemplateFactory(waba=number.waba, status=MessageTemplate.Status.APPROVED)
    body_param = {"source": "static", "value": "x", "fallback": ""}

    response = auth_client(Role.ADMIN).post(
        RULES,
        rule_body(
            action(offer_template, coupon_code=" DIWALI26 "),
            # A code for a template without the button is dropped.
            action(plain, coupon_code="DIWALI26", body_params=[body_param, body_param]),
        ),
        format="json",
    )

    assert response.status_code == 201, response.content
    configs = [item["config"] for item in response.json()["actions"]]
    assert configs[0]["coupon_code"] == "DIWALI26"
    assert "coupon_code" not in configs[1]


def test_rule_sends_the_offer_code(
    workspace, conversation, offer_template, inbound, fake_graph, commit
):
    AutomationRuleFactory(
        workspace=workspace, actions=[action(offer_template, coupon_code="DIWALI26")]
    )

    with commit():
        process_inbound(inbound("price").pk)

    [sent] = fake_graph.sent_messages
    assert sent["template"]["components"] == [
        {**COUPON, "parameters": [{"type": "coupon_code", "coupon_code": "DIWALI26"}]}
    ]


def test_rule_without_a_code_fails_clearly(
    workspace, conversation, offer_template, inbound, fake_graph
):
    # The button was added at Meta after the rule was saved.
    AutomationRuleFactory(workspace=workspace, actions=[action(offer_template)])

    [run] = process_inbound(inbound("price").pk)

    [result] = run.action_results
    assert result["status"] == "failed"
    assert "coupon code" in result["message"]
    assert fake_graph.sent_messages == []


def test_flow_step_sends_the_offer_code(
    workspace, conversation, offer_template, fake_graph, commit
):
    graph = {
        "nodes": [
            start(),
            node(
                "t",
                "send_template",
                template_id=str(offer_template.pk),
                body_params=[],
                coupon_code="DIWALI26",
            ),
        ],
        "edges": [edge("start", "next", "t")],
    }

    with commit():
        flow_engine.start_session(
            flow=publish(workspace, graph), conversation=conversation, source="test"
        )

    [payload] = fake_graph.sent_messages
    assert payload["template"]["components"][0]["parameters"] == [
        {"type": "coupon_code", "coupon_code": "DIWALI26"}
    ]


def test_rule_refuses_a_template_upchatz_cant_send(auth_client, number):
    catalog = MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        components=[
            {"type": "BODY", "text": "See what's new."},
            {"type": "BUTTONS", "buttons": [{"type": "CATALOG", "text": "View catalog"}]},
        ],
    )

    response = auth_client(Role.ADMIN).post(RULES, rule_body(action(catalog)), format="json")

    assert config_errors(response)["template_id"] == [
        "Catalog templates can't be sent from UpChatz yet."
    ]
