"""Automation rules and flow steps that send a template with a picture, video or document header."""

import pytest

from apps.automations.engine import process_inbound
from apps.automations.factories import AutomationRuleFactory
from apps.automations.flows import engine as flow_engine
from apps.inbox.factories import MediaAssetFactory
from apps.inbox.models import MediaAsset, Message
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from common.roles import Role

from .test_flow_engine import edge, node, publish, start

pytestmark = pytest.mark.django_db

RULES = "/api/v1/automations/rules/"


@pytest.fixture
def image_template(number):
    return MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        components=[
            {"type": "HEADER", "format": "IMAGE", "example": {"header_handle": ["4::a"]}},
            {"type": "BODY", "text": "Our Diwali hampers are here."},
        ],
    )


def action(template, **config):
    return {
        "type": "send_template",
        "config": {"template_id": str(template.pk), "body_params": [], **config},
    }


def rule_body(*actions):
    return {
        "name": "Hamper reply",
        "trigger": "keyword",
        "keywords": ["hamper"],
        "keyword_match": "contains",
        "actions": list(actions),
    }


def config_errors(response):
    assert response.status_code == 400, response.content
    return response.json()["error"]["details"]["actions"]["0"]["config"]


def test_rule_needs_the_header_file(auth_client, image_template):
    response = auth_client(Role.ADMIN).post(RULES, rule_body(action(image_template)), format="json")

    assert config_errors(response)["header_media_id"] == [
        "Add the picture, video or document for the header."
    ]


def test_rule_stores_the_header_file(auth_client, workspace, image_template):
    asset = MediaAssetFactory(workspace=workspace)

    response = auth_client(Role.ADMIN).post(
        RULES, rule_body(action(image_template, header_media_id=str(asset.pk))), format="json"
    )

    assert response.status_code == 201, response.content
    assert response.json()["actions"][0]["config"] == {
        "template_id": str(image_template.pk),
        "body_params": [],
        "header_media_id": str(asset.pk),
    }


def test_rule_refuses_another_workspaces_file(auth_client, other_workspace, image_template):
    foreign = MediaAssetFactory(workspace=other_workspace)

    response = auth_client(Role.ADMIN).post(
        RULES, rule_body(action(image_template, header_media_id=str(foreign.pk))), format="json"
    )

    assert config_errors(response)["header_media_id"] == [
        "The header file wasn't found. Upload it again."
    ]


def test_rule_refuses_the_wrong_kind_of_file(auth_client, workspace, image_template):
    pdf = MediaAssetFactory(workspace=workspace, mime_type="application/pdf", file_name="a.pdf")

    response = auth_client(Role.ADMIN).post(
        RULES, rule_body(action(image_template, header_media_id=str(pdf.pk))), format="json"
    )

    assert (
        "needs a picture, but this file is a document"
        in config_errors(response)["header_media_id"][0]
    )


def test_rule_sends_the_template_with_its_header_file(
    workspace, conversation, image_template, inbound, fake_graph, commit
):
    asset = MediaAssetFactory(workspace=workspace)
    AutomationRuleFactory(
        workspace=workspace,
        actions=[action(image_template, header_media_id=str(asset.pk))],
    )
    message = inbound("price")

    with commit():
        process_inbound(message.pk)

    [sent] = fake_graph.sent_messages
    header = next(c for c in sent["template"]["components"] if c["type"] == "header")
    asset.refresh_from_db()
    assert header["parameters"][0]["image"]["id"] == asset.meta_media_id


def test_rule_with_a_deleted_file_fails_clearly(
    workspace, conversation, image_template, inbound, fake_graph
):
    asset = MediaAssetFactory(workspace=workspace)
    AutomationRuleFactory(
        workspace=workspace,
        actions=[action(image_template, header_media_id=str(asset.pk))],
    )
    MediaAsset.objects.filter(pk=asset.pk).delete()

    [run] = process_inbound(inbound("price").pk)

    assert [(r["status"], r.get("code")) for r in run.action_results] == [
        ("failed", "header_file_missing")
    ]
    assert fake_graph.sent_messages == []


def test_flow_step_sends_the_header_file(
    workspace, conversation, image_template, fake_graph, commit
):
    asset = MediaAssetFactory(workspace=workspace)
    graph = {
        "nodes": [
            start(),
            node(
                "t",
                "send_template",
                template_id=str(image_template.pk),
                body_params=[],
                header_media_id=str(asset.pk),
            ),
        ],
        "edges": [edge("start", "next", "t")],
    }

    with commit():
        flow_engine.start_session(
            flow=publish(workspace, graph), conversation=conversation, source="test"
        )

    sent = Message.objects.get(conversation=conversation, type=Message.Type.TEMPLATE)
    assert sent.media_asset_id == asset.pk
    [payload] = fake_graph.sent_messages
    header = next(c for c in payload["template"]["components"] if c["type"] == "header")
    assert header["parameters"][0]["image"]["id"]
