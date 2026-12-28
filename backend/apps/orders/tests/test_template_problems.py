"""Store updates take only templates the store can fill: checked when mapped, shown for saved
mappings and checked again before each send."""

import pytest

from apps.contacts.factories import ContactFactory
from apps.inbox.factories import ConversationFactory
from apps.inbox.models import Message
from apps.message_templates.factories import MessageTemplateFactory, standard_components
from apps.message_templates.models import MessageTemplate
from apps.orders import notifications, store_setup
from apps.orders.factories import OrderFactory, StoreSettingsFactory
from apps.orders.models import OrderEvent
from common.roles import Role

pytestmark = pytest.mark.django_db

STORE_SETTINGS = "/api/v1/store/settings/"
PACKED_BODY = "Hi {{1}}, your order {{2}} is packed."


def packed_template(number, *extra, status=MessageTemplate.Status.APPROVED):
    return MessageTemplateFactory(
        waba=number.waba, status=status, components=[*standard_components(PACKED_BODY), *extra]
    )


def buttons(*items):
    return {"type": "BUTTONS", "buttons": list(items)}


TEXT_HEADER = {"type": "HEADER", "format": "TEXT", "text": "Order {{1}}"}
URL_BUTTON = {"type": "URL", "text": "Track", "url": "https://example.com/t/{{1}}"}
COPY_CODE = {"type": "COPY_CODE", "example": "SAVE10"}
LOCATION = {"type": "HEADER", "format": "LOCATION"}


@pytest.mark.parametrize(
    ("extra", "words"),
    [
        ([TEXT_HEADER], "a header variable the store can't fill"),
        ([buttons(URL_BUTTON)], "a website button with a variable the store can't fill"),
        ([buttons(COPY_CODE)], "an offer code button the store can't fill"),
        ([LOCATION], "location header can't be sent from UpChatz"),
        ([buttons({"type": "CATALOG", "text": "View catalog"})], "Catalog templates"),
    ],
)
def test_mapping_refuses_templates_the_store_cant_fill(auth_client, number, extra, words):
    template = packed_template(number, *extra)

    response = auth_client(Role.ADMIN).patch(
        STORE_SETTINGS, {"notification_templates": {"packed": str(template.pk)}}, format="json"
    )

    assert response.status_code == 400, response.content
    [message] = response.json()["error"]["details"]["notification_templates"]["packed"]
    assert words in message
    assert message.endswith("Pick another template.")


def test_mapping_accepts_quick_replies_and_a_static_url_button(auth_client, number):
    template = packed_template(
        number,
        buttons(
            {"type": "QUICK_REPLY", "text": "Thanks"},
            {"type": "URL", "text": "Shop", "url": "https://example.com/shop"},
        ),
    )

    response = auth_client(Role.ADMIN).patch(
        STORE_SETTINGS, {"notification_templates": {"packed": str(template.pk)}}, format="json"
    )

    assert response.status_code == 200, response.content
    assert response.json()["notification_template_problems"] == {}


def test_saved_mappings_show_their_problem(auth_client, workspace, number):
    good = packed_template(number)
    # Mapped before the check existed, or changed at Meta after it was mapped.
    bad = packed_template(number, buttons(URL_BUTTON))
    StoreSettingsFactory(workspace=workspace, packed_template=good, booking_reminder_template=bad)

    response = auth_client(Role.VIEWER).get(STORE_SETTINGS)

    assert response.status_code == 200, response.content
    problems = response.json()["notification_template_problems"]
    assert set(problems) == {"booking_reminder"}
    assert problems["booking_reminder"] == (
        "This update fills 5 body variables, but the template has 2. Pick another template."
    )


def test_problem_follows_the_template(number):
    template = packed_template(number)
    assert store_setup.template_problem(template, "packed") is None

    template.components = [*template.components, buttons(COPY_CODE)]

    assert "offer code button" in store_setup.template_problem(template, "packed")


def test_a_bad_mapping_fails_the_send_with_a_clear_note(workspace, number):
    template = packed_template(number, buttons(URL_BUTTON))
    StoreSettingsFactory(workspace=workspace, packed_template=template)
    contact = ContactFactory(workspace=workspace)
    ConversationFactory(workspace=workspace, contact=contact, phone_number=number)
    order = OrderFactory(workspace=workspace, contact=contact, phone_number=number)

    assert notifications.notify_buyer(order, "packed", actor="dashboard") is None

    event = order.events.get()
    assert event.type == OrderEvent.Type.NOTIFICATION_FAILED
    assert event.detail == (
        f"The template {template.name} can't be sent. This template has a website button with "
        "a variable the store can't fill. Pick another template."
    )
    assert not Message.objects.exists()


def test_a_saved_bad_mapping_does_not_block_saving_other_updates(auth_client, workspace, number):
    bad = packed_template(number, buttons(URL_BUTTON))
    StoreSettingsFactory(workspace=workspace, packed_template=bad)
    good = MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        components=standard_components("Hi {{1}}, order {{2}} was delivered."),
    )

    response = auth_client(Role.ADMIN).patch(
        STORE_SETTINGS,
        {"notification_templates": {"packed": str(bad.pk), "delivered": str(good.pk)}},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["notification_templates"]["delivered"] == str(good.pk)
    assert set(response.json()["notification_template_problems"]) == {"packed"}
