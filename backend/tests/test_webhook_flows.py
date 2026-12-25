"""End-to-end flows across apps: a signed Meta webhook reaches receivers in other apps."""

import hashlib
import hmac
import json
from datetime import UTC, datetime

import pytest
from django.conf import settings
from django.urls import reverse

from apps.campaigns.factories import CampaignFactory
from apps.campaigns.models import Campaign
from apps.contacts.models import ConsentEvent, Contact
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.webhooks.models import WebhookEvent
from apps.whatsapp.factories import PhoneNumberFactory
from apps.whatsapp.models import WhatsAppBusinessAccount

pytestmark = pytest.mark.django_db

WABA_ID = "102290129340398"
PHONE_NUMBER_ID = "106540352242922"
CUSTOMER_WA_ID = "919876543210"


@pytest.fixture
def number(workspace):
    return PhoneNumberFactory(
        workspace=workspace,
        waba__workspace=workspace,
        waba__waba_id=WABA_ID,
        phone_number_id=PHONE_NUMBER_ID,
        display_phone_number="15550783881",
    )


@pytest.fixture
def deliver(client, django_capture_on_commit_callbacks):
    def _deliver(payload: dict) -> None:
        body = json.dumps(payload).encode()
        digest = hmac.new(settings.META_APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(
                reverse("webhooks:meta-callback"),
                data=body,
                content_type="application/json",
                headers={"X-Hub-Signature-256": f"sha256={digest}"},
            )
        assert response.status_code == 200

    return _deliver


def waba_payload(field: str, value: dict, *, entry_time: int | None = None) -> dict:
    entry: dict = {"id": WABA_ID, "changes": [{"field": field, "value": value}]}
    if entry_time is not None:
        entry["time"] = entry_time
    return {"object": "whatsapp_business_account", "entry": [entry]}


def messages_value(**value) -> dict:
    return {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "15550783881", "phone_number_id": PHONE_NUMBER_ID},
        **value,
    }


def inbound_text(text: str, wamid: str, *, entry_time: int | None = None) -> dict:
    value = messages_value(
        contacts=[{"profile": {"name": "Priya Sharma"}, "wa_id": CUSTOMER_WA_ID}],
        messages=[
            {
                "from": CUSTOMER_WA_ID,
                "id": wamid,
                "timestamp": "1757830000",
                "type": "text",
                "text": {"body": text},
            }
        ],
    )
    return waba_payload("messages", value, entry_time=entry_time)


def test_stop_and_start_keywords_update_consent_once_per_message(
    deliver, workspace, other_workspace, number
):
    stop = inbound_text("STOP", "wamid.STOP1")
    deliver(stop)
    deliver(stop)  # identical redelivery is deduplicated by body hash
    deliver(inbound_text("STOP", "wamid.STOP1", entry_time=1757830001))  # same message, new body

    contact = Contact.objects.get(workspace=workspace, phone_e164="+919876543210")
    assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT
    assert contact.name == "Priya Sharma"
    assert contact.last_inbound_at is not None
    assert WebhookEvent.objects.count() == 2
    assert set(WebhookEvent.objects.values_list("status", flat=True)) == {
        WebhookEvent.Status.PROCESSED
    }
    events = ConsentEvent.objects.filter(contact=contact)
    assert [(e.action, e.source) for e in events] == [
        (ConsentEvent.Action.OPT_OUT, ConsentEvent.Source.WHATSAPP_KEYWORD)
    ]

    deliver(inbound_text("start", "wamid.START1"))

    contact.refresh_from_db()
    assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_IN
    assert ConsentEvent.objects.filter(contact=contact).count() == 2
    assert not Contact.objects.filter(workspace=other_workspace).exists()


def test_marketing_opt_out_error_on_status_opts_contact_out(deliver, workspace, number):
    value = messages_value(
        statuses=[
            {
                "id": "wamid.FAILED1",
                "status": "failed",
                "timestamp": "1757830600",
                "recipient_id": "919812345678",
                "errors": [
                    {
                        "code": 131050,
                        "title": "Unable to deliver the message.",
                        "message": "Unable to deliver the message.",
                        "error_data": {"details": "The recipient stopped marketing messages."},
                    }
                ],
            }
        ]
    )

    deliver(waba_payload("messages", value))

    contact = Contact.objects.get(workspace=workspace, phone_e164="+919812345678")
    assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT
    assert contact.consent_events.get().source == ConsentEvent.Source.META_MARKETING_OPTOUT


def test_template_status_webhooks_update_template(deliver, number):
    template = MessageTemplateFactory(
        waba=number.waba,
        meta_template_id="1689556908129832",
        name="diwali_offer_2026",
        language="en_US",
        status=MessageTemplate.Status.PENDING,
    )

    def status_update(event: str, reason: str) -> dict:
        return waba_payload(
            "message_template_status_update",
            {
                "event": event,
                "message_template_id": 1689556908129832,
                "message_template_name": "diwali_offer_2026",
                "message_template_language": "en_US",
                "reason": reason,
            },
        )

    deliver(status_update("APPROVED", "NONE"))
    template.refresh_from_db()
    assert template.status == MessageTemplate.Status.APPROVED
    assert template.rejected_reason == ""

    deliver(status_update("REJECTED", "INVALID_FORMAT"))
    template.refresh_from_db()
    assert template.status == MessageTemplate.Status.REJECTED
    assert template.rejected_reason


# --- Disconnected from Meta's side ----------------------------------------------------------------

PARTNER_BUSINESS_ID = "2949482758682047"
REMOVED_WABA_ID = "980198427658004"


def partner_event(event: str, waba_id: str = REMOVED_WABA_ID, *, entry_time: int = 1748477359):
    """Meta's documented sample: ``entry.id`` is the partner's business, not the account."""
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": PARTNER_BUSINESS_ID,
                "time": entry_time,
                "changes": [
                    {
                        "value": {
                            "event": event,
                            "waba_info": {
                                "waba_id": waba_id,
                                "owner_business_id": "2329417887457253",
                            },
                        },
                        "field": "account_update",
                    }
                ],
            }
        ],
    }


def running_campaign(phone):
    template = MessageTemplateFactory(waba=phone.waba, status=MessageTemplate.Status.APPROVED)
    return CampaignFactory(
        workspace=phone.workspace,
        phone_number=phone,
        template=template,
        status=Campaign.Status.RUNNING,
    )


@pytest.mark.parametrize("event", ["PARTNER_REMOVED", "PARTNER_APP_UNINSTALLED"])
def test_disconnect_in_meta_disconnects_only_that_account(
    deliver, workspace, other_workspace, event
):
    removed = PhoneNumberFactory(
        workspace=workspace,
        waba__workspace=workspace,
        waba__waba_id=REMOVED_WABA_ID,
        is_default=True,
    )
    # Same workspace and another workspace; the latter even holds the id sent in entry.id.
    sibling = PhoneNumberFactory(workspace=workspace, waba__workspace=workspace)
    foreign = PhoneNumberFactory(
        workspace=other_workspace,
        waba__workspace=other_workspace,
        waba__waba_id=PARTNER_BUSINESS_ID,
        is_default=True,
    )
    campaign = running_campaign(removed)
    others = [running_campaign(sibling), running_campaign(foreign)]

    deliver(partner_event(event))

    delivery = WebhookEvent.objects.get()
    assert delivery.status == WebhookEvent.Status.PROCESSED
    assert delivery.workspace_id == workspace.pk
    waba = removed.waba
    waba.refresh_from_db()
    removed.refresh_from_db()
    assert waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED
    assert waba.access_token == ""
    assert removed.is_default is False
    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.PAUSED
    assert "Connect WhatsApp again" in campaign.last_error
    for text in (campaign.last_error, waba.last_error):
        assert "PARTNER" not in text  # Meta's event name means nothing to a shop owner.
    assert "Reconnect required" in waba.last_error

    foreign.refresh_from_db()
    assert foreign.is_default is True
    for phone, other_campaign in zip([sibling, foreign], others, strict=True):
        phone.waba.refresh_from_db()
        other_campaign.refresh_from_db()
        assert phone.waba.status == WhatsAppBusinessAccount.Status.ACTIVE
        assert phone.waba.access_token
        assert other_campaign.status == Campaign.Status.RUNNING


@pytest.mark.parametrize(
    ("app_id", "status"),
    [
        ("1234567890", WhatsAppBusinessAccount.Status.DISCONNECTED),  # META_APP_ID in tests
        ("869361281603019", WhatsAppBusinessAccount.Status.ACTIVE),
    ],
)
def test_uninstalling_another_app_does_not_disconnect(deliver, number, app_id, status):
    campaign = running_campaign(number)
    payload = partner_event("PARTNER_APP_UNINSTALLED", WABA_ID)
    payload["entry"][0]["changes"][0]["value"]["waba_info"]["partner_app_id"] = app_id

    deliver(payload)

    number.waba.refresh_from_db()
    campaign.refresh_from_db()
    assert number.waba.status == status
    paused = status == WhatsAppBusinessAccount.Status.DISCONNECTED
    assert (campaign.status == Campaign.Status.PAUSED) is paused


def test_disconnect_event_for_an_unknown_account_is_unroutable(deliver, number):
    deliver(partner_event("PARTNER_REMOVED"))

    assert WebhookEvent.objects.get().status == WebhookEvent.Status.UNROUTABLE
    number.waba.refresh_from_db()
    assert number.waba.status == WhatsAppBusinessAccount.Status.ACTIVE


def test_partner_added_changes_nothing(deliver, number):
    deliver(partner_event("PARTNER_ADDED", WABA_ID))

    number.waba.refresh_from_db()
    assert number.waba.status == WhatsAppBusinessAccount.Status.ACTIVE
    assert number.waba.last_error == ""


def test_other_account_updates_still_route_by_entry_id(deliver, number):
    campaign = running_campaign(number)

    deliver(
        waba_payload(
            "account_update",
            {"event": "ACCOUNT_VIOLATION", "violation_info": {"violation_type": "SCAM"}},
        )
    )

    number.waba.refresh_from_db()
    campaign.refresh_from_db()
    assert number.waba.status == WhatsAppBusinessAccount.Status.RESTRICTED
    assert campaign.status == Campaign.Status.PAUSED


def test_late_disconnect_event_does_not_undo_a_newer_connection(deliver, number):
    """An old delivery (a Meta retry, or an admin reprocessing it) after the seller reconnected."""
    connected_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    WhatsAppBusinessAccount.objects.filter(pk=number.waba_id).update(subscribed_at=connected_at)
    campaign = running_campaign(number)
    at = int(connected_at.timestamp())

    deliver(partner_event("PARTNER_REMOVED", WABA_ID, entry_time=at - 60))

    number.waba.refresh_from_db()
    campaign.refresh_from_db()
    assert number.waba.status == WhatsAppBusinessAccount.Status.ACTIVE
    assert campaign.status == Campaign.Status.RUNNING

    deliver(partner_event("PARTNER_REMOVED", WABA_ID, entry_time=at + 60))

    number.waba.refresh_from_db()
    campaign.refresh_from_db()
    assert number.waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED
    assert campaign.status == Campaign.Status.PAUSED
