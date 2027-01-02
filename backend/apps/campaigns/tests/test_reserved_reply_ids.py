"""Quick-reply values starting with the reserved ``upc:`` prefix: refused when a campaign is saved
or launched, and failed per recipient (``reserved_reply_id``) when a running campaign holds one.
Reserved reply ids can only come from UpChatz's own messages."""

import pytest
from rest_framework.exceptions import ValidationError

from apps.campaigns import services, tasks, variables
from apps.campaigns.factories import CampaignFactory
from apps.campaigns.models import CampaignRecipient
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate

from .conftest import BASE, tag_audience

pytestmark = pytest.mark.django_db

RESERVED = "upc:consent:yes:0123456789abcdef0123456789abcdef:0"
MESSAGE = "Button 0: Button replies starting with 'upc:' are reserved for UpChatz."


@pytest.fixture
def quick_reply_template(number):
    return MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        category=MessageTemplate.Category.MARKETING,
        components=[
            {"type": "BODY", "text": "New arrivals are in."},
            {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "Show me"}]},
        ],
    )


def button_mapping(source):
    return {"body": [], "header": None, "buttons": {"0": source}}


def static(value, fallback=""):
    return {"source": "static", "value": value, "fallback": fallback}


@pytest.mark.parametrize(
    "source",
    [
        static(RESERVED),
        static("UPC:shop:menu"),
        static("  upc:shop:menu"),
        {"source": "attribute", "value": "reply", "fallback": "upc:shop:menu"},
        {"source": "contact_field", "value": "name", "fallback": "Upc:x"},
    ],
)
def test_mapping_refuses_reserved_values(quick_reply_template, source):
    errors = variables.mapping_errors(quick_reply_template, button_mapping(source))

    assert errors == {"buttons": [MESSAGE]}


@pytest.mark.parametrize(
    "source",
    [static("show-me"), {"source": "attribute", "value": "upc", "fallback": "more"}],
)
def test_mapping_keeps_other_values(quick_reply_template, source):
    assert variables.mapping_errors(quick_reply_template, button_mapping(source)) == {}


def test_saving_a_draft_with_a_reserved_value_is_a_validation_error(
    auth_client, number, quick_reply_template, tag
):
    campaign = CampaignFactory(phone_number=number, template=quick_reply_template)

    response = auth_client().patch(
        f"{BASE}/{campaign.pk}/",
        {
            "name": "New arrivals",
            "template_id": str(quick_reply_template.pk),
            "audience": tag_audience(tag),
            "variable_mapping": button_mapping(static(RESERVED)),
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    details = response.json()["error"]["details"]
    assert details["variable_mapping"]["buttons"] == [MESSAGE]


def test_launching_a_saved_draft_with_a_reserved_value_is_refused(
    number, quick_reply_template, tag, make_contact
):
    make_contact()
    # Saved before the check.
    campaign = CampaignFactory(
        phone_number=number,
        template=quick_reply_template,
        audience=tag_audience(tag),
        variable_mapping=button_mapping(static(RESERVED)),
    )

    with pytest.raises(ValidationError) as exc_info:
        services.launch(campaign, actor=None)

    assert exc_info.value.detail["variable_mapping"]["buttons"] == [MESSAGE]
    assert not CampaignRecipient.objects.filter(campaign=campaign).exists()


def test_a_running_campaign_fails_only_the_reserved_recipients(
    number, quick_reply_template, tag, make_contact, fake_graph
):
    fine = make_contact(attributes={"reply": "show-me"})
    reserved = make_contact(attributes={"reply": "upc:shop:add:x:1"})
    campaign = CampaignFactory(
        phone_number=number,
        template=quick_reply_template,
        audience=tag_audience(tag),
        variable_mapping=button_mapping({"source": "attribute", "value": "reply", "fallback": ""}),
    )
    services.launch(campaign, actor=None)
    # A value saved before the check on a recipient of a running campaign.
    held = make_contact(tagged=False)
    CampaignRecipient.objects.create(
        workspace=campaign.workspace,
        campaign=campaign,
        contact=held,
        params={"body": [], "header": None, "buttons": {"0": RESERVED}},
    )

    tasks.send_batch.apply(args=[str(campaign.pk)])

    by_contact = {r.contact_id: r for r in CampaignRecipient.objects.filter(campaign=campaign)}
    assert by_contact[fine.pk].status == "queued"
    for contact in (reserved, held):
        assert by_contact[contact.pk].status == "failed"
        assert by_contact[contact.pk].error_code == tasks.RESERVED_REPLY_ID
        assert by_contact[contact.pk].message_id is None
    campaign.refresh_from_db()
    assert campaign.status != "paused"


def test_a_reserved_quick_reply_text_needs_a_mapped_value(number):
    template = MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        components=[
            {"type": "BODY", "text": "New arrivals are in."},
            {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "upc:shop:menu"}]},
        ],
    )

    assert variables.mapping_errors(template, {"body": [], "header": None, "buttons": {}}) == {
        "buttons": [MESSAGE]
    }
    assert variables.mapping_errors(template, button_mapping(static("menu"))) == {}
