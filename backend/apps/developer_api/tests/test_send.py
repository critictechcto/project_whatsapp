import pytest

from apps.billing.models import Plan
from apps.contacts import services as contact_services
from apps.contacts.factories import ContactFactory
from apps.contacts.models import ConsentEvent, Contact
from apps.developer_api.models import ApiRequest
from apps.inbox.models import Message
from apps.message_templates.factories import MessageTemplateFactory, standard_components
from apps.message_templates.models import MessageTemplate
from apps.tenants.factories import WorkspaceFactory
from apps.whatsapp.factories import PhoneNumberFactory

from .conftest import PHONE, URL, error, payload, set_plan, set_status

pytestmark = pytest.mark.django_db


def send(api, **overrides):
    return api.post(URL, payload(**overrides), format="json")


def test_accepted_request_queues_the_template_through_the_inbox(api, workspace, template):
    response = send(api)
    assert response.status_code == 202, response.content
    body = response.json()
    assert body["status"] == "accepted"
    assert body["message_status"] == "queued"
    assert body["replayed"] is False
    assert body["phone"] == PHONE
    assert body["template"] == {"name": "welcome", "language": "en", "category": "UTILITY"}

    row = ApiRequest.objects.get(pk=body["id"])
    assert row.outcome == ApiRequest.Outcome.ACCEPTED
    assert row.permission_at is not None
    assert row.key_name == "Website"
    message = row.message
    assert message.source == Message.Source.API
    assert message.source_ref == str(row.pk)
    assert message.idempotency_key == f"developer-api:{row.pk}"
    assert body["message_id"] == str(message.pk)
    assert row.phone_masked == "+9198******10"
    assert row.reference_hash and row.reference_hash != "user-1001-welcome"
    assert message.status == Message.Status.QUEUED
    assert message.template_id == template.pk
    components = message.payload["template"]["components"]
    assert components == [
        {
            "type": "body",
            "parameters": [
                {"type": "text", "text": "Asha"},
                {"type": "text", "text": "Example Store"},
            ],
        }
    ]
    contact = row.contact
    assert contact.workspace_id == workspace.pk
    assert contact.phone_e164 == PHONE and contact.name == "Asha Rao"
    # A general permission is not a marketing opt-in.
    assert contact.marketing_opt_in_status == Contact.OptInStatus.UNKNOWN
    assert not ConsentEvent.objects.filter(contact=contact).exists()


def test_message_is_sent_on_commit(api, template, fake_graph, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        response = send(api)
    assert response.status_code == 202
    row = ApiRequest.objects.get(pk=response.json()["id"])
    row.message.refresh_from_db()
    assert row.message.status == Message.Status.SENT
    assert fake_graph.sent_messages[0]["to"] == "919876543210"


@pytest.mark.parametrize(
    "phone", ["9876543210", "919876543210", "+91 98765 43210", "+91-9876543210", "+12", "abc", ""]
)
def test_phone_must_be_e164(api, template, phone):
    response = send(api, phone=phone)
    assert response.status_code == 400
    assert error(response)["code"] in {"invalid_phone", "invalid"}
    if phone:
        assert error(response)["code"] == "invalid_phone"
    assert not Contact.objects.exists()


def test_an_invalid_number_with_a_plus_is_refused(api, template):
    response = send(api, phone="+910000000000")
    assert response.status_code == 400
    assert error(response)["code"] == "invalid_phone"


@pytest.mark.parametrize("permission", [False, None, "no"])
def test_whatsapp_permission_must_be_true(api, template, permission):
    body = payload()
    if permission is None:
        body.pop("whatsapp_permission")
    else:
        body["whatsapp_permission"] = permission
    response = api.post(URL, body, format="json")
    assert response.status_code == 400
    assert error(response)["code"] in {"permission_required", "invalid"}
    assert not Message.objects.exists()


def test_permission_false_gives_permission_required(api, template):
    response = send(api, whatsapp_permission=False)
    assert error(response)["code"] == "permission_required"


def test_an_existing_name_is_never_overwritten(api, workspace, template):
    ContactFactory(workspace=workspace, phone_e164=PHONE, name="Asha R.")
    assert send(api, name="Somebody Else").status_code == 202
    assert Contact.objects.get(workspace=workspace, phone_e164=PHONE).name == "Asha R."


def test_a_blank_name_is_filled(api, workspace, template):
    ContactFactory(workspace=workspace, phone_e164=PHONE, name="")
    assert send(api, name="Asha Rao").status_code == 202
    assert Contact.objects.get(workspace=workspace, phone_e164=PHONE).name == "Asha Rao"


def test_template_in_the_wrong_language(api, template):
    response = send(api, language="hi")
    assert response.status_code == 404
    assert error(response)["code"] == "template_not_found"
    assert error(response)["details"] == {"languages": ["en"]}


def test_unknown_template(api, template):
    response = send(api, template="nope")
    assert response.status_code == 404
    assert error(response)["code"] == "template_not_found"


def test_a_name_in_several_languages_needs_the_language(api, number, template):
    MessageTemplateFactory(
        waba=number.waba,
        name="welcome",
        language="hi",
        status=MessageTemplate.Status.APPROVED,
        components=standard_components("Namaste {{1}}, {{2}} mein swagat hai."),
    )
    response = send(api)
    assert response.status_code == 400
    assert error(response)["code"] == "language_required"
    assert error(response)["details"] == {"languages": ["en", "hi"]}
    assert send(api, language="hi").status_code == 202


@pytest.mark.parametrize("values", [[], ["Asha"], ["Asha", "Store", "extra"]])
def test_wrong_value_count(api, template, values):
    response = send(api, values=values)
    assert response.status_code == 400
    assert error(response)["code"] == "wrong_value_count"
    assert error(response)["details"] == {"expected": 2, "given": len(values)}


@pytest.mark.parametrize("value", ["two\nlines", "tab\there", "five     spaces", "   "])
def test_values_follow_whatsapp_rules(api, template, value):
    response = send(api, values=["Asha", value])
    assert response.status_code == 400
    assert error(response)["code"] == "invalid"
    assert "values" in error(response)["details"]


def _template_with(number, name, components, **kwargs):
    return MessageTemplateFactory(
        waba=number.waba,
        name=name,
        status=MessageTemplate.Status.APPROVED,
        components=components,
        **kwargs,
    )


@pytest.mark.parametrize(
    ("components", "words"),
    [
        (
            [
                {"type": "HEADER", "format": "IMAGE", "example": {"header_handle": ["h"]}},
                {"type": "BODY", "text": "Hello"},
            ],
            "needs a picture",
        ),
        (
            [
                {"type": "HEADER", "format": "TEXT", "text": "Hi {{1}}"},
                {"type": "BODY", "text": "Hello"},
            ],
            "header has a variable",
        ),
        (
            [
                {"type": "BODY", "text": "Hello"},
                {
                    "type": "BUTTONS",
                    "buttons": [{"type": "URL", "text": "Open", "url": "https://x.in/{{1}}"}],
                },
            ],
            "website button",
        ),
        (
            [
                {"type": "BODY", "text": "Hello"},
                {"type": "BUTTONS", "buttons": [{"type": "COPY_CODE", "example": "SAVE10"}]},
            ],
            "copy-code",
        ),
        (
            [
                {"type": "HEADER", "format": "LOCATION"},
                {"type": "BODY", "text": "Hello"},
            ],
            "location",
        ),
    ],
)
def test_templates_needing_more_than_body_values_are_refused(api, number, components, words):
    _template_with(number, "special", components)
    response = send(api, template="special", values=[])
    assert response.status_code == 400
    assert error(response)["code"] == "template_not_supported"
    assert words in error(response)["message"]


def test_fixed_buttons_and_a_plain_text_header_are_fine(api, number):
    _template_with(
        number,
        "fine",
        [
            {"type": "HEADER", "format": "TEXT", "text": "Welcome"},
            {"type": "BODY", "text": "Hi {{1}}", "example": {"body_text": [["A"]]}},
            {
                "type": "BUTTONS",
                "buttons": [
                    {"type": "URL", "text": "Open", "url": "https://example.com/start"},
                    {"type": "QUICK_REPLY", "text": "Stop"},
                ],
            },
        ],
    )
    assert send(api, template="fine", values=["Asha"]).status_code == 202


def test_authentication_templates_are_refused(api, number):
    _template_with(
        number,
        "otp",
        [{"type": "BODY", "add_security_recommendation": True}],
        category=MessageTemplate.Category.AUTHENTICATION,
    )
    response = send(api, template="otp", values=["123456"])
    assert response.status_code == 400
    assert error(response)["code"] == "template_category_not_supported"


def test_a_template_that_is_not_approved(api, template):
    MessageTemplate.objects.filter(pk=template.pk).update(status=MessageTemplate.Status.PENDING)
    response = send(api)
    assert response.status_code == 409
    assert error(response)["code"] == "template_not_approved"


def test_a_deleted_template_is_not_found(api, template):
    MessageTemplate.objects.filter(pk=template.pk).update(status=MessageTemplate.Status.DELETED)
    assert error(send(api))["code"] == "template_not_found"


# --- Plans ---------------------------------------------------------------------------------------


def _marketing(number, name="offer"):
    return _template_with(
        number,
        name,
        standard_components("Hi {{1}}, 10% off at {{2}} this week."),
        category=MessageTemplate.Category.MARKETING,
    )


def test_utility_on_every_plan(api, workspace, template):
    for index, slug in enumerate(("seller", "marketer", "complete", "starter", "growth", "pro")):
        set_plan(workspace, slug)
        response = send(api, reference=f"ref-{index}")
        assert response.status_code == 202, (slug, response.content)


def test_marketing_needs_campaigns(api, workspace, number):
    _marketing(number)
    set_plan(workspace, "seller")
    response = send(api, template="offer", marketing_permission=True)
    assert response.status_code == 409
    assert error(response)["code"] == "feature_not_available"
    assert error(response)["details"] == {"feature": "campaigns"}

    set_plan(workspace, "marketer")
    assert send(api, template="offer", marketing_permission=True).status_code == 202


def test_marketing_needs_marketing_permission(api, number):
    _marketing(number)
    response = send(api, template="offer")
    assert response.status_code == 400
    assert error(response)["code"] == "marketing_permission_required"
    assert not Contact.objects.exists()


def test_marketing_permission_is_recorded_as_an_opt_in_with_evidence(api, workspace, number):
    _marketing(number)
    response = send(api, template="offer", marketing_permission=True)
    assert response.status_code == 202
    contact = Contact.objects.get(workspace=workspace, phone_e164=PHONE)
    assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_IN
    assert contact.opt_in_source == ConsentEvent.Source.API
    event = ConsentEvent.objects.get(contact=contact)
    assert event.source == ConsentEvent.Source.API
    assert event.action == ConsentEvent.Action.OPT_IN
    assert "Website" in event.evidence and "user-1001-welcome" in event.evidence
    row = ApiRequest.objects.get(pk=response.json()["id"])
    assert row.marketing_permission is True
    assert event.occurred_at == row.permission_at


@pytest.mark.parametrize(
    ("status", "code"),
    [("awaiting_payment", "trial_required")]
    + [(status, "plan_ended") for status in ("halted", "cancelled", "expired")],
)
def test_sending_stops_when_the_plan_does(api, workspace, template, status, code):
    set_status(workspace, status)
    response = send(api)
    assert response.status_code == 409
    assert error(response)["code"] == code
    assert not Message.objects.exists()
    assert not Contact.objects.exists()


def test_new_contacts_respect_the_plan_limit(api, workspace, template):
    set_plan(workspace, "starter")
    plan = Plan.objects.get(slug="starter")
    plan.limits = {**plan.limits, "contacts": 1}
    plan.save(update_fields=["limits"])
    ContactFactory(workspace=workspace)
    response = send(api)
    assert response.status_code == 409
    assert error(response)["code"] == "quota_exceeded"


# --- Consent -------------------------------------------------------------------------------------


@pytest.mark.parametrize("marketing", [False, True])
def test_opted_out_people_get_nothing_and_stay_opted_out(api, workspace, number, marketing):
    _marketing(number)
    contact = ContactFactory(workspace=workspace, phone_e164=PHONE)
    contact_services.record_opt_out(contact, source=ConsentEvent.Source.WHATSAPP_KEYWORD)
    events_before = ConsentEvent.objects.count()

    if marketing:
        response = send(api, template="offer", marketing_permission=True)
    else:
        response = send(api, marketing_permission=True)
    assert response.status_code == 409
    assert error(response)["code"] == "contact_opted_out"
    contact.refresh_from_db()
    assert contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT
    assert ConsentEvent.objects.count() == events_before
    assert not Message.objects.exists()


# --- Workspace and numbers -----------------------------------------------------------------------


def test_the_workspace_header_is_refused(api, workspace, template):
    api.credentials(
        HTTP_AUTHORIZATION=api._credentials["HTTP_AUTHORIZATION"],
        HTTP_X_WORKSPACE_ID=str(workspace.pk),
    )
    response = send(api)
    assert response.status_code == 400
    assert error(response)["code"] == "workspace_header_not_allowed"


def test_the_key_decides_the_workspace(api, workspace, template):
    """Another workspace's template, number and contact are never used."""
    other = WorkspaceFactory()
    other_number = PhoneNumberFactory(waba__workspace=other, is_default=True)
    MessageTemplateFactory(
        waba=other_number.waba,
        name="other_only",
        status=MessageTemplate.Status.APPROVED,
        components=standard_components("Hi"),
    )
    ContactFactory(workspace=other, phone_e164=PHONE, name="Other Person")

    assert error(send(api, template="other_only", values=[]))["code"] == "template_not_found"
    response = send(api, from_number=other_number.phone_e164)
    assert error(response)["code"] == "phone_number_not_found"

    response = send(api)
    assert response.status_code == 202
    row = ApiRequest.objects.get(pk=response.json()["id"])
    assert row.workspace_id == workspace.pk
    assert row.contact.workspace_id == workspace.pk
    assert row.contact.name == "Asha Rao"
    assert Contact.objects.get(workspace=other).name == "Other Person"


def test_from_number_picks_the_sending_number(api, workspace, number, template):
    second = PhoneNumberFactory(waba=number.waba, is_default=False)
    response = send(api, from_number=second.phone_e164)
    assert response.status_code == 202
    row = ApiRequest.objects.get(pk=response.json()["id"])
    assert row.message.conversation.phone_number_id == second.pk


def test_without_a_default_number(api, number, template):
    type(number).objects.filter(pk=number.pk).update(is_default=False)
    response = send(api)
    assert response.status_code == 409
    assert error(response)["code"] == "whatsapp_not_connected"


def test_an_unregistered_number(api, number, template):
    type(number).objects.filter(pk=number.pk).update(registration_status="pending")
    response = send(api)
    assert response.status_code == 409
    assert error(response)["code"] == "phone_number_not_registered"


def test_invalid_json_is_a_400(api, template):
    response = api.post(URL, "{not json", content_type="application/json")
    assert response.status_code == 400


def test_without_the_trailing_slash(api, template):
    response = api.post(URL.rstrip("/"), payload(), format="json")
    assert response.status_code == 202
