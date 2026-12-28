"""Offer codes of copy-code templates: one fixed code, or each contact's own code from a contact
attribute (which Meta allows), checked per recipient when it is sent."""

import pytest

from apps.campaigns import services, tasks
from apps.campaigns.factories import CampaignFactory
from apps.campaigns.models import CampaignRecipient
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate

from .conftest import BASE, tag_audience

pytestmark = pytest.mark.django_db


@pytest.fixture
def offer_template(number):
    return MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        category=MessageTemplate.Category.MARKETING,
        components=[
            {"type": "BODY", "text": "Our Diwali sale is live."},
            {"type": "BUTTONS", "buttons": [{"type": "COPY_CODE", "example": "DIWALI26"}]},
        ],
    )


def code_mapping(source):
    return {"body": [], "header": None, "buttons": {"0": source}}


ATTRIBUTE_CODE = {"source": "attribute", "value": "coupon", "fallback": "WELCOME10"}


def test_a_saved_campaign_with_each_contacts_code_still_saves_and_launches(
    auth_client, number, offer_template, tag, make_contact
):
    make_contact(attributes={"coupon": "ASHA-2026"})
    # Saved before offer codes were checked: an attribute source for the copy-code button.
    campaign = CampaignFactory(
        phone_number=number,
        template=offer_template,
        audience=tag_audience(tag),
        variable_mapping=code_mapping(ATTRIBUTE_CODE),
    )

    saved = auth_client().patch(
        f"{BASE}/{campaign.pk}/",
        {
            "name": "Diwali codes",
            "template_id": str(offer_template.pk),
            "audience": tag_audience(tag),
            "variable_mapping": code_mapping(ATTRIBUTE_CODE),
        },
        format="json",
    )
    assert saved.status_code == 200, saved.content
    campaign.refresh_from_db()
    assert campaign.variable_mapping["buttons"]["0"]["source"] == "attribute"

    services.launch(campaign, actor=None)
    tasks.send_batch.apply(args=[str(campaign.pk)])

    recipient = CampaignRecipient.objects.select_related("message").get(campaign=campaign)
    assert recipient.status == "queued"
    [button] = recipient.message.template_components
    assert button["parameters"] == [{"type": "coupon_code", "coupon_code": "ASHA-2026"}]


def test_a_recipient_with_a_bad_code_fails_and_the_others_send(
    number, offer_template, tag, make_contact
):
    good = make_contact(attributes={"coupon": "C" * 20})  # Meta takes up to 20 characters
    spaced = make_contact(attributes={"coupon": "SAVE 10"})
    too_long = make_contact(attributes={"coupon": "C" * 21})
    fallback = make_contact(attributes={})  # gets the fallback code
    campaign = CampaignFactory(
        phone_number=number,
        template=offer_template,
        audience=tag_audience(tag),
        variable_mapping=code_mapping(ATTRIBUTE_CODE),
    )

    services.launch(campaign, actor=None)
    tasks.send_batch.apply(args=[str(campaign.pk)])

    by_contact = {
        recipient.contact_id: recipient
        for recipient in CampaignRecipient.objects.filter(campaign=campaign)
    }
    assert by_contact[good.pk].status == "queued"
    assert by_contact[fallback.pk].status == "queued"
    for contact in (spaced, too_long):
        assert by_contact[contact.pk].status == "failed"
        assert by_contact[contact.pk].error_code == tasks.INVALID_OFFER_CODE


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("DIWALI26", None),
        ("C" * 20, None),  # saved before the wizard capped typing at 15
        ("C" * 21, "The offer code can have at most 20 characters."),
        ("SAVE 10", "The offer code can't contain spaces."),
    ],
)
def test_a_fixed_code_is_checked_at_save(code, error):
    from apps.campaigns import variables

    template = MessageTemplate(
        name="t",
        language="en",
        category="MARKETING",
        components=[
            {"type": "BODY", "text": "Sale."},
            {"type": "BUTTONS", "buttons": [{"type": "COPY_CODE", "example": "X"}]},
        ],
    )
    source = {"source": "static", "value": code, "fallback": ""}

    errors = variables.mapping_errors(template, code_mapping(source))

    assert errors == ({"buttons": [error]} if error else {})
