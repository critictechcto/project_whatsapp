"""Order and booking updates whose template has a picture, video or document header."""

import json

import pytest

from apps.contacts.factories import ContactFactory
from apps.inbox.factories import ConversationFactory, MediaAssetFactory
from apps.inbox.models import MediaAsset, Message
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.orders import notifications
from apps.orders.factories import OrderFactory, StoreSettingsFactory
from apps.orders.models import OrderEvent, StoreSettings
from common.roles import Role

pytestmark = pytest.mark.django_db

STORE = "/api/v1/store/settings/"
SHIPPED_BODY = "Hi {{1}}, order {{2}} shipped with {{3}}, AWB {{4}}, track at {{5}} today."
CONFIRMED_BODY = "Hi {{1}}, order {{2}} for {{3}} is confirmed ({{4}}). Thank you!"


def media_template(number, body, header_format="IMAGE"):
    return MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        components=[
            {"type": "HEADER", "format": header_format, "example": {"header_handle": ["4::a"]}},
            {"type": "BODY", "text": body},
        ],
    )


def patch(auth_client, data):
    return auth_client(Role.ADMIN).patch(STORE, data, format="json")


def test_store_maps_a_header_file_with_the_template(auth_client, workspace, number):
    template = media_template(number, CONFIRMED_BODY)
    asset = MediaAssetFactory(workspace=workspace)

    response = patch(
        auth_client,
        {
            "notification_templates": {"confirmed": str(template.pk)},
            "notification_header_media": {"confirmed": str(asset.pk)},
        },
    )

    assert response.status_code == 200, response.content
    assert response.json()["notification_header_media"] == {"confirmed": str(asset.pk)}
    settings = StoreSettings.objects.get(workspace=workspace)
    assert settings.template_header_media == {"confirmed_template": str(asset.pk)}


def test_media_template_without_a_file_is_refused(auth_client, number):
    template = media_template(number, CONFIRMED_BODY)

    response = patch(auth_client, {"notification_templates": {"confirmed": str(template.pk)}})

    assert response.status_code == 400
    details = response.json()["error"]["details"]["notification_header_media"]
    assert details["confirmed"] == [
        "Add the picture, video or document for this template's header."
    ]


def test_another_workspaces_file_is_refused(auth_client, number, other_workspace):
    template = media_template(number, CONFIRMED_BODY)
    foreign = MediaAssetFactory(workspace=other_workspace)

    response = patch(
        auth_client,
        {
            "notification_templates": {"confirmed": str(template.pk)},
            "notification_header_media": {"confirmed": str(foreign.pk)},
        },
    )

    assert response.status_code == 400
    assert "wasn't found" in json.dumps(response.json()["error"]["details"])


def test_wrong_kind_of_file_is_refused(auth_client, workspace, number):
    template = media_template(number, CONFIRMED_BODY, "DOCUMENT")
    image = MediaAssetFactory(workspace=workspace)

    response = patch(
        auth_client,
        {
            "notification_templates": {"confirmed": str(template.pk)},
            "notification_header_media": {"confirmed": str(image.pk)},
        },
    )

    assert response.status_code == 400
    assert "needs a document, but this file is a picture" in json.dumps(
        response.json()["error"]["details"]
    )


def test_switching_to_a_plain_template_drops_the_file(auth_client, workspace, number):
    from apps.message_templates.factories import standard_components

    asset = MediaAssetFactory(workspace=workspace)
    StoreSettingsFactory(
        workspace=workspace,
        confirmed_template=media_template(number, CONFIRMED_BODY),
        template_header_media={"confirmed_template": str(asset.pk)},
    )
    plain = MessageTemplateFactory(waba=number.waba, components=standard_components(CONFIRMED_BODY))

    response = patch(auth_client, {"notification_templates": {"confirmed": str(plain.pk)}})

    assert response.status_code == 200, response.content
    assert response.json()["notification_header_media"] == {}


def test_unknown_update_keys_are_refused(auth_client):
    response = patch(auth_client, {"notification_header_media": {"refunded": None}})

    assert response.status_code == 400


def shipped_order(workspace, number):
    contact = ContactFactory(workspace=workspace, name="Asha Verma")
    ConversationFactory(workspace=workspace, contact=contact, phone_number=number)
    return OrderFactory(
        workspace=workspace,
        contact=contact,
        phone_number=number,
        status="shipped",
        courier_name="Delhivery",
        awb_number="DL1",
    )


def test_update_is_sent_with_its_header_file(workspace, number, fake_graph):
    template = media_template(number, SHIPPED_BODY)
    asset = MediaAssetFactory(workspace=workspace)
    StoreSettingsFactory(
        workspace=workspace,
        shipped_template=template,
        template_header_media={"shipped_template": str(asset.pk)},
    )

    message = notifications.notify_buyer(
        shipped_order(workspace, number), "shipped", actor="dashboard"
    )

    assert message.type == Message.Type.TEMPLATE
    assert message.media_asset_id == asset.pk
    header = next(c for c in message.template_components if c["type"] == "header")
    assert header["parameters"][0]["type"] == "image"


def test_update_without_its_header_file_fails_clearly(workspace, number, fake_graph):
    template = media_template(number, SHIPPED_BODY)
    asset = MediaAssetFactory(workspace=workspace)
    StoreSettingsFactory(
        workspace=workspace,
        shipped_template=template,
        template_header_media={"shipped_template": str(asset.pk)},
    )
    MediaAsset.objects.filter(pk=asset.pk).delete()
    order = shipped_order(workspace, number)

    assert notifications.notify_buyer(order, "shipped", actor="dashboard") is None

    failed = order.events.get(type=OrderEvent.Type.NOTIFICATION_FAILED)
    assert "needs a header picture, video or document" in failed.detail
    assert fake_graph.sent_messages == []
