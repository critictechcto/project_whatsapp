"""Resend to failed contacts: ``GET .../resend-failed/preview/`` and ``POST .../resend-failed/``
(docs/contracts/campaign-resend.md)."""

import uuid
from datetime import datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.billing import entitlements
from apps.campaigns import resend, schema_enums, services
from apps.campaigns.factories import CampaignFactory, CampaignRecipientFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.campaigns.tasks import send_batch
from apps.contacts.models import Contact
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.whatsapp.factories import PhoneNumberFactory
from common.roles import Role

from .conftest import BASE

pytestmark = pytest.mark.django_db

FAILED = CampaignRecipient.Status.FAILED
OPTED_IN = Contact.OptInStatus.OPTED_IN


def preview_url(campaign, code=None) -> str:
    query = f"?error_code={code}" if code is not None else ""
    return f"{BASE}/{campaign.pk}/resend-failed/preview/{query}"


def create_url(campaign) -> str:
    return f"{BASE}/{campaign.pk}/resend-failed/"


def error(response):
    return response.json()["error"]


HEADER_FILE = str(uuid.uuid4())
SOURCE_MAPPING = {
    "body": [
        {"source": "contact_field", "value": "name", "fallback": "there"},
        {"source": "static", "value": "ORD-1001", "fallback": ""},
    ],
    "header": {"source": "media", "value": HEADER_FILE, "fallback": ""},
    "buttons": {"0": {"source": "attribute", "value": "offer", "fallback": "DIWALI10"}},
}


@pytest.fixture
def source(number, template):
    """A completed marketing campaign."""
    return CampaignFactory(
        phone_number=number,
        template=template,
        status=Campaign.Status.COMPLETED,
        name="Diwali sale",
        completed_at=timezone.now(),
        sent_count=10,
        failed_count=0,
    )


@pytest.fixture
def fail(source, make_contact):
    """``fail(code, status=..., failed_at=..., contact=...)``: a failed recipient of the source."""

    def make(code, *, consent=OPTED_IN, failed_at=None, contact=None, campaign=None, **fields):
        contact = contact or make_contact(consent, tagged=False)
        return CampaignRecipientFactory(
            campaign=campaign or source,
            contact=contact,
            status=fields.pop("status", FAILED),
            error_code=code,
            failed_at=failed_at or timezone.now() - timedelta(days=2),
            **fields,
        )

    return make


def draft_contacts(campaign_id) -> set[str]:
    return set(Campaign.objects.get(pk=campaign_id).audience["contact_ids"])


# --- Who is included ----------------------------------------------------------------------------


def test_preview_counts_included_and_left_out_by_reason(auth_client, source, fail, make_contact):
    # The header picture of this mapping was deleted.
    Campaign.objects.filter(pk=source.pk).update(variable_mapping=SOURCE_MAPPING)
    now = timezone.now()
    fail("130429")
    fail("130429")
    fail("131042")  # fix first: payment
    fail("132015")  # fix first: template
    fail("network_unknown")
    fail("invalid_response")
    fail("131026")
    fail("131050")
    fail("130472")
    fail("130429", consent=Contact.OptInStatus.OPTED_OUT)
    fail("130429", consent=Contact.OptInStatus.UNKNOWN)
    fail("131049", failed_at=now - timedelta(hours=1))
    fail("131049", failed_at=now - timedelta(hours=25))
    fail("130429", contact=make_contact(wa_id=""))
    # Not failed now: never counted.
    fail("130429", status=CampaignRecipient.Status.DELIVERED)
    fail("", status=CampaignRecipient.Status.SKIPPED, skip_reason="opted_out")

    response = auth_client(Role.ADMIN).get(preview_url(source))

    assert response.status_code == 200, response.content
    data = response.json()
    assert data["failed"] == 14
    assert data["included"] == 5
    assert data["left_out"] == 9
    assert data["existing_draft_id"] is None
    assert data["error_code"] is None
    assert sorted((row["error_code"], row["count"], row["fix"]) for row in data["include"]) == [
        ("130429", 2, ""),
        ("131042", 1, "payment"),
        ("131049", 1, ""),
        ("132015", 1, "template"),
    ]
    left_out = {(row["reason"], row["error_code"]): row for row in data["leave_out"]}
    assert {key: row["count"] for key, row in left_out.items()} == {
        ("unconfirmed", "network_unknown"): 1,
        ("unconfirmed", "invalid_response"): 1,
        ("cannot_help", "131026"): 1,
        ("cannot_help", "131050"): 1,
        ("cannot_help", "130472"): 1,
        ("opted_out", "130429"): 1,
        ("not_opted_in", "130429"): 1,
        ("invalid", "130429"): 1,
        ("wait_24_hours", "131049"): 1,
    }
    waiting = left_out[("wait_24_hours", "131049")]["available_at"]
    assert waiting is not None
    assert abs(datetime.fromisoformat(waiting) - (now + timedelta(hours=23))) < timedelta(minutes=1)
    # The header file was deleted: the launch asks for it again.
    assert data["header_file_missing"] is True
    assert data["template_problem"] == ""


def test_the_24_hour_rule_for_131049(auth_client, source, fail):
    now = timezone.now()
    recent = fail("131049", failed_at=now - timedelta(hours=23, minutes=50))
    old = fail("131049", failed_at=now - timedelta(hours=24, minutes=10))

    response = auth_client().post(create_url(source), {"error_code": "131049"}, format="json")

    assert response.status_code == 201, response.content
    assert draft_contacts(response.json()["id"]) == {str(old.contact_id)}
    assert str(recent.contact_id) not in draft_contacts(response.json()["id"])


def test_unconfirmed_and_opted_out_are_left_out_of_the_draft(auth_client, source, fail):
    keep = fail("130429")
    fail("network_unknown")
    fail("invalid_response")
    fail("130429", consent=Contact.OptInStatus.OPTED_OUT)

    response = auth_client().post(create_url(source), {}, format="json")

    assert response.status_code == 201, response.content
    assert draft_contacts(response.json()["id"]) == {str(keep.contact_id)}


def test_utility_templates_need_no_marketing_opt_in(auth_client, source, fail):
    MessageTemplate.objects.filter(pk=source.template_id).update(
        category=MessageTemplate.Category.UTILITY
    )
    unknown = fail("130429", consent=Contact.OptInStatus.UNKNOWN)
    fail("130429", consent=Contact.OptInStatus.OPTED_OUT)  # opted out still applies

    data = auth_client().get(preview_url(source)).json()

    assert data["included"] == 1
    assert [row["reason"] for row in data["leave_out"]] == ["opted_out"]
    response = auth_client().post(create_url(source), {}, format="json")
    assert draft_contacts(response.json()["id"]) == {str(unknown.contact_id)}


def test_fix_first_codes_are_included_with_their_fix(auth_client, source, fail):
    codes = {
        "131042": "payment",
        "132016": "template",
        "invalid_offer_code": "values",
        "131031": "account",
        "131048": "number",
        "190": "connection",
        "250": "connection",
        "header_file_missing": "file",
        "131053": "file_type",
        "plan_ended": "plan",
        "131000": "",
    }
    for code in codes:
        fail(code)

    data = auth_client().get(preview_url(source)).json()

    assert data["left_out"] == 0
    assert {row["error_code"]: row["fix"] for row in data["include"]} == codes


def test_preview_for_one_code(auth_client, source, fail):
    fail("130429")
    fail("130429")
    fail("131042")

    data = auth_client().get(preview_url(source, "130429")).json()

    assert data["error_code"] == "130429"
    assert data["failed"] == 2
    assert data["include"] == [{"error_code": "130429", "count": 2, "fix": ""}]


def test_more_than_the_audience_limit(auth_client, source, fail, monkeypatch):
    monkeypatch.setattr(resend, "MAX_RESEND_CONTACTS", 2)
    contacts = sorted(str(fail("130429").contact_id) for _ in range(3))

    data = auth_client().get(preview_url(source)).json()
    assert data["included"] == 2
    assert data["left_out"] == 1
    assert data["leave_out"] == [
        {"reason": "over_limit", "error_code": "", "count": 1, "available_at": None}
    ]

    response = auth_client().post(create_url(source), {}, format="json")
    assert draft_contacts(response.json()["id"]) == set(contacts[:2])


def test_enum_values_match_the_schema():
    assert resend.FIX_GROUPS == schema_enums.RESEND_FIXES
    assert resend.LEFT_OUT_REASONS == schema_enums.RESEND_LEFT_OUT_REASONS


# --- The new draft ------------------------------------------------------------------------------


def test_the_draft_copies_template_values_and_number(auth_client, user, source, fail):
    Campaign.objects.filter(pk=source.pk).update(variable_mapping=SOURCE_MAPPING)
    source.refresh_from_db()
    recipient = fail("130429")

    response = auth_client().post(create_url(source), {}, format="json")

    assert response.status_code == 201, response.content
    data = response.json()
    assert data["status"] == "draft"
    assert data["name"] == "Resend: Diwali sale"
    assert data["resent_from"] == {"id": str(source.pk), "name": "Diwali sale"}
    assert data["resend_error_code"] == ""
    assert data["template"]["id"] == str(source.template_id)
    assert data["phone_number"]["id"] == str(source.phone_number_id)
    assert data["scheduled_at"] is None
    assert data["consent_attested"] is False
    assert data["audience"] == {
        "tag_ids": [],
        "match": "any",
        "contact_ids": [str(recipient.contact_id)],
    }
    draft = Campaign.objects.get(pk=data["id"])
    # Body values, the header file and the offer code button, unchanged.
    assert draft.variable_mapping == SOURCE_MAPPING
    assert draft.template_snapshot == source.template_snapshot
    assert draft.created_by == user
    assert draft.workspace_id == source.workspace_id
    assert not CampaignRecipient.objects.filter(campaign=draft).exists()


def test_the_original_campaign_is_untouched(auth_client, source, fail):
    recipients = [fail("130429"), fail("131042"), fail("131026")]
    before_campaign = Campaign.objects.filter(pk=source.pk).values().get()
    before_rows = list(CampaignRecipient.objects.filter(campaign=source).order_by("pk").values())

    assert auth_client().post(create_url(source), {}, format="json").status_code == 201

    assert Campaign.objects.filter(pk=source.pk).values().get() == before_campaign
    assert (
        list(CampaignRecipient.objects.filter(campaign=source).order_by("pk").values())
        == before_rows
    )
    assert len(before_rows) == len(recipients)


def test_a_long_name_is_cut_to_fit(auth_client, source, fail):
    Campaign.objects.filter(pk=source.pk).update(name="x" * 200)
    fail("130429")

    response = auth_client().post(create_url(source), {}, format="json")

    assert len(response.json()["name"]) == resend.MAX_NAME_LENGTH


def test_resent_from_is_never_taken_from_the_request(auth_client, source, fail, number, template):
    other = CampaignFactory(phone_number=number, template=template)
    fail("130429")
    client = auth_client()

    draft = client.post(create_url(source), {"resent_from": str(other.pk)}, format="json").json()
    assert draft["resent_from"]["id"] == str(source.pk)

    # A PATCH can't change it either.
    patched = client.patch(f"{BASE}/{draft['id']}/", {"resent_from": str(other.pk)}, format="json")
    assert patched.status_code == 200, patched.content
    assert patched.json()["resent_from"]["id"] == str(source.pk)
    assert Campaign.objects.get(pk=draft["id"]).resent_from_id == source.pk


# --- Double sends -------------------------------------------------------------------------------


def test_a_second_click_returns_the_same_draft(auth_client, source, fail):
    fail("130429")
    client = auth_client()

    first = client.post(create_url(source), {}, format="json")
    second = client.post(create_url(source), {}, format="json")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert Campaign.objects.filter(resent_from=source).count() == 1
    preview = client.get(preview_url(source)).json()
    assert preview["existing_draft_id"] == first.json()["id"]
    # Its own contacts count as in it, not as resent elsewhere.
    assert preview["included"] == 1


def test_a_deleted_draft_no_longer_blocks_a_new_one(auth_client, source, fail):
    fail("130429")
    client = auth_client()
    first = client.post(create_url(source), {}, format="json").json()
    Campaign.objects.filter(pk=first["id"]).delete()

    again = client.post(create_url(source), {}, format="json")

    assert again.status_code == 201
    assert again.json()["id"] != first["id"]


def test_contacts_in_another_open_resend_are_left_out(auth_client, source, fail):
    throttled = fail("130429")
    payment = fail("131042")
    client = auth_client()
    by_code = client.post(create_url(source), {"error_code": "130429"}, format="json").json()
    assert draft_contacts(by_code["id"]) == {str(throttled.contact_id)}

    preview = client.get(preview_url(source)).json()
    assert {(row["reason"], row["count"]) for row in preview["leave_out"]} == {
        ("already_resent", 1)
    }
    every = client.post(create_url(source), {}, format="json")

    assert every.status_code == 201
    assert every.json()["id"] != by_code["id"]
    assert draft_contacts(every.json()["id"]) == {str(payment.contact_id)}


def test_an_earlier_successful_resend_is_left_out(auth_client, source, fail, number, template):
    delivered = fail("130429")
    failed_again = fail("130429")
    sending = fail("130429")
    earlier = CampaignFactory(
        phone_number=number,
        template=template,
        status=Campaign.Status.COMPLETED,
        resent_from=source,
    )
    for recipient, status in (
        (delivered, CampaignRecipient.Status.DELIVERED),
        (failed_again, FAILED),
        (sending, CampaignRecipient.Status.QUEUED),
    ):
        CampaignRecipientFactory(campaign=earlier, contact=recipient.contact, status=status)
    # A resend of another campaign doesn't count.
    unrelated = CampaignFactory(
        phone_number=number, template=template, status=Campaign.Status.COMPLETED
    )
    CampaignRecipientFactory(
        campaign=unrelated, contact=failed_again.contact, status=CampaignRecipient.Status.READ
    )

    response = auth_client().post(create_url(source), {}, format="json")

    assert response.status_code == 201, response.content
    assert draft_contacts(response.json()["id"]) == {str(failed_again.contact_id)}


def test_nothing_to_resend(auth_client, source, fail):
    fail("131026")
    fail("network_unknown")

    response = auth_client().post(create_url(source), {}, format="json")

    assert response.status_code == 409
    assert error(response)["code"] == "nothing_to_resend"
    assert not Campaign.objects.filter(resent_from=source).exists()


# --- When it is allowed -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status", [Campaign.Status.COMPLETED, Campaign.Status.FAILED, Campaign.Status.CANCELLED]
)
def test_finished_or_cancelled_campaigns_can_be_resent(auth_client, source, fail, status):
    Campaign.objects.filter(pk=source.pk).update(status=status)
    fail("130429")

    assert auth_client().post(create_url(source), {}, format="json").status_code == 201


@pytest.mark.parametrize(
    "status",
    [
        Campaign.Status.DRAFT,
        Campaign.Status.SCHEDULED,
        Campaign.Status.RUNNING,
        Campaign.Status.PAUSED,
    ],
)
def test_other_campaigns_cannot(auth_client, source, fail, status):
    Campaign.objects.filter(pk=source.pk).update(status=status)
    fail("130429")
    client = auth_client()

    for response in (client.get(preview_url(source)), client.post(create_url(source))):
        assert response.status_code == 409
        assert error(response)["code"] == "invalid_campaign_transition"
    assert not Campaign.objects.filter(resent_from=source).exists()


def test_a_deleted_template(auth_client, source, fail):
    Campaign.objects.filter(pk=source.pk).update(template=None)
    fail("130429")
    client = auth_client()

    assert client.get(preview_url(source)).json()["template_problem"]
    response = client.post(create_url(source), {}, format="json")
    assert response.status_code == 409
    assert error(response)["code"] == "template_not_approved"


def test_preview_names_a_template_problem(auth_client, source, fail):
    MessageTemplate.objects.filter(pk=source.template_id).update(
        status=MessageTemplate.Status.PAUSED
    )
    fail("132015")

    data = auth_client().get(preview_url(source)).json()

    assert "approved" in data["template_problem"]
    # Still made: the launch refuses it until the template is fixed.
    assert auth_client().post(create_url(source), {}, format="json").status_code == 201


@pytest.mark.parametrize("role", [Role.AGENT, Role.VIEWER])
def test_members_below_admin_cannot(auth_client, source, fail, role):
    fail("130429")
    client = auth_client(role)

    assert client.get(preview_url(source)).status_code == 403
    assert client.post(create_url(source), {}, format="json").status_code == 403
    assert not Campaign.objects.filter(resent_from=source).exists()


def test_admins_can(auth_client, source, fail):
    fail("130429")

    assert auth_client(Role.ADMIN).post(create_url(source), {}, format="json").status_code == 201


def test_needs_the_campaigns_feature(auth_client, source, fail, monkeypatch):
    fail("130429")
    monkeypatch.setattr(entitlements, "has_feature", lambda workspace, feature: False)

    response = auth_client().post(create_url(source), {}, format="json")

    assert response.status_code == 409
    assert error(response)["code"] == "feature_not_available"
    assert error(response)["details"] == {"feature": entitlements.CAMPAIGNS}
    assert not Campaign.objects.filter(resent_from=source).exists()


def test_tenant_isolation(auth_client, source, fail, other_workspace):
    fail("130429")
    theirs = CampaignFactory(
        phone_number__workspace=other_workspace,
        phone_number__waba__workspace=other_workspace,
        status=Campaign.Status.COMPLETED,
    )
    CampaignRecipientFactory(campaign=theirs, status=FAILED, error_code="130429")

    # Their campaign is unknown here, and ours is unknown to them: 404, no draft.
    mine = auth_client()
    assert mine.get(preview_url(theirs)).status_code == 404
    assert mine.post(create_url(theirs), {}, format="json").status_code == 404
    them = auth_client(workspace=other_workspace)
    assert them.get(preview_url(source)).status_code == 404
    assert them.post(create_url(source), {}, format="json").status_code == 404
    assert not Campaign.objects.filter(resent_from__isnull=False).exists()
    # Only our own failed contact is counted.
    assert mine.get(preview_url(source)).json()["failed"] == 1


def test_a_too_long_error_code(auth_client, source):
    client = auth_client()

    assert client.get(preview_url(source, "x" * 65)).status_code == 400
    assert client.post(create_url(source), {"error_code": "x" * 65}, format="json").status_code == (
        400
    )


@pytest.mark.parametrize("failures", [1, 40])
def test_preview_query_count_is_bounded(auth_client, source, fail, failures, number, template):
    for index in range(failures):
        fail(["130429", "131042", "131026", "131049"][index % 4])
    # An earlier resend, launched and in draft.
    CampaignFactory(
        phone_number=number,
        template=template,
        status=Campaign.Status.COMPLETED,
        resent_from=source,
    )
    CampaignFactory(phone_number=number, template=template, resent_from=source)
    client = auth_client()

    with CaptureQueriesContext(connection) as queries:
        response = client.get(preview_url(source))

    assert response.status_code == 200
    # Auth and workspace lookups, the campaign, the resend drafts, the one aggregate, the open
    # draft; the same for any number of failures.
    assert len(queries) <= 9, [query["sql"] for query in queries]


def test_create_query_count_is_bounded(auth_client, source, fail):
    for index in range(30):
        fail("130429" if index % 2 else "131042")
    client = auth_client()

    with CaptureQueriesContext(connection) as queries:
        response = client.post(create_url(source), {}, format="json")

    assert response.status_code == 201
    assert len(queries) <= 20, [query["sql"] for query in queries]


# --- The normal launch checks the draft again ---------------------------------------------------


def test_the_launch_checks_template_consent_and_plan_again(
    auth_client, source, fail, commit, fake_graph, monkeypatch
):
    stays = fail("130429")
    opts_out = fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    launch_url = f"{BASE}/{draft['id']}/launch/"

    # The template is no longer approved.
    MessageTemplate.objects.filter(pk=source.template_id).update(
        status=MessageTemplate.Status.PAUSED
    )
    response = client.post(launch_url, {"consent_attested": True}, format="json")
    assert response.status_code == 409
    assert error(response)["code"] == "template_not_approved"

    # The plan lost campaigns.
    MessageTemplate.objects.filter(pk=source.template_id).update(
        status=MessageTemplate.Status.APPROVED
    )
    real_has_feature = entitlements.has_feature
    monkeypatch.setattr(entitlements, "has_feature", lambda workspace, feature: False)
    response = client.post(launch_url, {"consent_attested": True}, format="json")
    assert response.status_code == 409
    assert error(response)["code"] == "feature_not_available"
    monkeypatch.setattr(entitlements, "has_feature", real_has_feature)

    # A contact opted out after the draft was made: dropped at launch, and said so.
    Contact.objects.filter(pk=opts_out.contact_id).update(
        marketing_opt_in_status=Contact.OptInStatus.OPTED_OUT
    )
    with commit():
        response = client.post(launch_url, {"consent_attested": True}, format="json")
    assert response.status_code == 200, response.content
    assert response.json()["resend_dropped"] == {
        "total": 1,
        "reasons": [{"reason": "opted_out", "count": 1}],
    }
    launched = CampaignRecipient.objects.filter(campaign_id=draft["id"])
    assert {(row.contact_id, row.status) for row in launched} == {
        (stays.contact_id, CampaignRecipient.Status.SENT),
    }
    assert len(fake_graph.calls_to("send_message")) == 1
    # The source still has its own results.
    assert CampaignRecipient.objects.filter(campaign=source, status=FAILED).count() == 2


def test_after_launch_a_new_resend_leaves_the_resent_contacts_out(
    auth_client, source, fail, commit, fake_graph
):
    fail("130429")
    fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    with commit():
        client.post(f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json")

    preview = client.get(preview_url(source)).json()

    assert preview["included"] == 0
    assert preview["leave_out"] == [
        {"reason": "already_resent", "error_code": "", "count": 2, "available_at": None}
    ]
    response = client.post(create_url(source), {}, format="json")
    assert response.status_code == 409
    assert error(response)["code"] == "nothing_to_resend"


def test_services_and_resend_share_the_marketing_limit_code():
    assert services.MARKETING_LIMIT_ERROR == "131049"


# --- The family: the original and every resend of it ----------------------------------------


def launched_resend(source, number, template, attempts):
    """A finished resend of ``source``; ``attempts``: ``[(contact, status, code, failed_at)]``."""
    resend_campaign = CampaignFactory(
        phone_number=number,
        template=template,
        status=Campaign.Status.COMPLETED,
        resent_from=source,
    )
    for contact, status, code, failed_at in attempts:
        CampaignRecipientFactory(
            campaign=resend_campaign,
            contact=contact,
            status=status,
            error_code=code,
            failed_at=failed_at,
        )
    return resend_campaign


def test_a_resend_of_a_resend_belongs_to_the_original(auth_client, source, fail, number, template):
    x = fail("130429")
    y = fail("130429")
    # Resend A (of the original) failed again for X; Y was delivered.
    first = launched_resend(
        source,
        number,
        template,
        [
            (x.contact, FAILED, "130429", timezone.now() - timedelta(days=1)),
            (y.contact, CampaignRecipient.Status.DELIVERED, "", None),
        ],
    )
    client = auth_client()

    # Resend B, made from A's page, names the original and includes X only.
    response = client.post(create_url(first), {}, format="json")

    assert response.status_code == 201, response.content
    second = response.json()
    assert second["resent_from"] == {"id": str(source.pk), "name": source.name}
    assert draft_contacts(second["id"]) == {str(x.contact_id)}

    # B is sent and X gets it: a later resend from the original leaves X out too.
    Campaign.objects.filter(pk=second["id"]).update(status=Campaign.Status.COMPLETED)
    CampaignRecipientFactory(
        campaign=Campaign.objects.get(pk=second["id"]),
        contact=x.contact,
        status=CampaignRecipient.Status.DELIVERED,
    )
    for page in (source, first):
        preview = client.get(preview_url(page)).json()
        assert preview["root_campaign_id"] == str(source.pk)
        assert preview["included"] == 0
        assert {row["reason"] for row in preview["leave_out"]} == {"already_resent"}
    response = client.post(create_url(source), {}, format="json")
    assert response.status_code == 409
    assert error(response)["code"] == "nothing_to_resend"


def test_two_open_drafts_of_one_family_never_overlap(auth_client, source, fail, number, template):
    x = fail("130429")
    y = fail("131042")
    first = launched_resend(
        source, number, template, [(y.contact, FAILED, "131042", timezone.now())]
    )
    client = auth_client()

    by_code = client.post(create_url(source), {"error_code": "130429"}, format="json").json()
    every = client.post(create_url(first), {}, format="json").json()

    assert draft_contacts(by_code["id"]) == {str(x.contact_id)}
    assert draft_contacts(every["id"]) == {str(y.contact_id)}
    assert every["resent_from"]["id"] == str(source.pk)
    # "Every failed contact" from the original is the same family and code: the same draft.
    again = client.post(create_url(source), {}, format="json")
    assert again.status_code == 200
    assert again.json()["id"] == every["id"]


def test_the_latest_attempt_decides_the_rules(auth_client, source, fail, number, template):
    now = timezone.now()
    held_back = fail("130429", failed_at=now - timedelta(days=3))
    not_on_whatsapp = fail("130429", failed_at=now - timedelta(days=3))
    launched_resend(
        source,
        number,
        template,
        [
            (held_back.contact, FAILED, "131049", now - timedelta(hours=1)),
            (not_on_whatsapp.contact, FAILED, "131026", now - timedelta(hours=1)),
        ],
    )

    data = auth_client().get(preview_url(source)).json()

    assert data["included"] == 0
    assert {(row["reason"], row["error_code"]) for row in data["leave_out"]} == {
        ("wait_24_hours", "131049"),
        ("cannot_help", "131026"),
    }
    # One code's scope uses the latest attempt's code too.
    assert auth_client().get(preview_url(source, "130429")).json()["failed"] == 0


def test_graph_error_is_unconfirmed(auth_client, source, fail):
    fail("graph_error")

    data = auth_client().get(preview_url(source)).json()

    assert data["included"] == 0
    assert data["leave_out"] == [
        {"reason": "unconfirmed", "error_code": "graph_error", "count": 1, "available_at": None}
    ]


def test_131051_cannot_help(auth_client, source, fail):
    fail("131051")

    data = auth_client().get(preview_url(source)).json()

    assert [row["reason"] for row in data["leave_out"]] == ["cannot_help"]


# --- Launch checks the family again ------------------------------------------------------------


def test_a_late_delivered_contact_is_dropped_at_launch(
    auth_client, source, fail, commit, fake_graph
):
    late = fail("130429")
    still_failed = fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    # Meta reports the original message delivered after the draft was made.
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    with commit():
        response = client.post(
            f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json"
        )

    assert response.status_code == 200, response.content
    assert response.json()["resend_dropped"] == {
        "total": 1,
        "reasons": [{"reason": "no_longer_failed", "count": 1}],
    }
    assert set(
        CampaignRecipient.objects.filter(campaign_id=draft["id"]).values_list(
            "contact_id", flat=True
        )
    ) == {still_failed.contact_id}
    assert len(fake_graph.calls_to("send_message")) == 1


def test_launch_refuses_a_resend_nobody_qualifies_for_any_more(
    auth_client, source, fail, number, template
):
    x = fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    # Meanwhile another resend of the family reached X.
    launched_resend(
        source, number, template, [(x.contact, CampaignRecipient.Status.READ, "", None)]
    )

    response = client.post(
        f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json"
    )

    assert response.status_code == 409
    assert error(response)["code"] == "nothing_to_resend"
    campaign = Campaign.objects.get(pk=draft["id"])
    assert campaign.status == Campaign.Status.DRAFT
    assert campaign.audience["contact_ids"] == [str(x.contact_id)]
    assert not CampaignRecipient.objects.filter(campaign=campaign).exists()


def test_a_plain_campaign_has_no_resend_fields(auth_client, number, template):
    campaign = CampaignFactory(
        phone_number=number,
        template=template,
        audience={"tag_ids": [], "match": "any", "contact_ids": []},
    )

    data = auth_client().get(f"{BASE}/{campaign.pk}/").json()

    assert data["resent_from"] is None
    assert data["resend_error_code"] == ""
    assert data["resend_dropped"] is None


# --- A resend's audience and template are fixed ------------------------------------------------


def test_a_resend_draft_keeps_its_audience_and_template(
    auth_client, source, fail, number, make_contact
):
    fail("130429")
    other_template = MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        category=MessageTemplate.Category.MARKETING,
    )
    someone_else = make_contact()
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    url = f"{BASE}/{draft['id']}/"

    for change in (
        {"template_id": str(other_template.pk)},
        {"audience": {"tag_ids": [], "match": "any", "contact_ids": [str(someone_else.pk)]}},
    ):
        response = client.patch(url, change, format="json")
        assert response.status_code == 409, response.content
        assert error(response)["code"] == "resend_draft_locked"

    # The name and the values can still change, and the wizard resends the same audience.
    response = client.patch(
        url, {"name": "Second try", "audience": draft["audience"]}, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.json()["name"] == "Second try"
    saved = Campaign.objects.get(pk=draft["id"])
    assert saved.template_id == source.template_id
    assert saved.audience == draft["audience"]


# --- A scheduled resend is checked again when it starts ---------------------------------------


def scheduled_resend(client, source) -> Campaign:
    """A resend of every failed contact, scheduled for later, then made due."""
    draft = client.post(create_url(source), {}, format="json").json()
    later = (timezone.now() + timedelta(hours=2)).isoformat()
    response = client.post(
        f"{BASE}/{draft['id']}/launch/",
        {"consent_attested": True, "scheduled_at": later},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["status"] == "scheduled"
    Campaign.objects.filter(pk=draft["id"]).update(
        scheduled_at=timezone.now() - timedelta(minutes=1)
    )
    return Campaign.objects.get(pk=draft["id"])


def pending_contacts(campaign) -> set:
    return set(
        CampaignRecipient.objects.filter(
            campaign=campaign, status=CampaignRecipient.Status.PENDING
        ).values_list("contact_id", flat=True)
    )


def test_a_contact_delivered_before_the_start_is_dropped(auth_client, source, fail):
    late = fail("130429")
    still_failed = fail("130429")
    campaign = scheduled_resend(auth_client(), source)
    assert pending_contacts(campaign) == {late.contact_id, still_failed.contact_id}
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    assert services.start_scheduled(campaign.pk) is True

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.RUNNING
    assert pending_contacts(campaign) == {still_failed.contact_id}
    assert campaign.audience["contact_ids"] == [str(still_failed.contact_id)]
    assert campaign.resend_dropped == {
        "total": 1,
        "reasons": [{"reason": "no_longer_failed", "count": 1}],
    }
    assert campaign.total_count == 1


def test_a_family_resend_sent_meanwhile_is_dropped_at_start(
    auth_client, source, fail, number, template
):
    overlap = fail("130429")
    other = fail("130429")
    campaign = scheduled_resend(auth_client(), source)
    # Meanwhile another resend of the family reached one of them.
    launched_resend(
        source, number, template, [(overlap.contact, CampaignRecipient.Status.READ, "", None)]
    )

    assert services.start_scheduled(campaign.pk) is True

    campaign.refresh_from_db()
    assert pending_contacts(campaign) == {other.contact_id}
    assert campaign.resend_dropped == {
        "total": 1,
        "reasons": [{"reason": "already_resent", "count": 1}],
    }


def test_nobody_left_at_the_start_cancels_the_resend(auth_client, source, fail):
    x = fail("130429")
    campaign = scheduled_resend(auth_client(), source)
    CampaignRecipient.objects.filter(pk=x.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    assert services.start_scheduled(campaign.pk) is False
    # Due again: nothing happens, no error loop.
    assert services.start_scheduled(campaign.pk) is False

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.CANCELLED
    assert campaign.cancelled_at is not None
    assert not CampaignRecipient.objects.filter(campaign=campaign).exists()
    assert campaign.total_count == 0
    assert campaign.resend_dropped == {
        "total": 1,
        "reasons": [{"reason": "no_longer_failed", "count": 1}],
    }
    data = auth_client().get(f"{BASE}/{campaign.pk}/").json()
    assert data["status"] == "cancelled"
    assert data["resend_dropped"]["total"] == 1


def test_editing_a_scheduled_resend_checks_its_family_again(auth_client, source, fail):
    late = fail("130429")
    still_failed = fail("130429")
    client = auth_client()
    campaign = scheduled_resend(client, source)
    later = (timezone.now() + timedelta(hours=3)).isoformat()
    Campaign.objects.filter(pk=campaign.pk).update(scheduled_at=later)
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    response = client.patch(
        f"{BASE}/{campaign.pk}/",
        {"name": "Second try", "audience": campaign.audience},
        format="json",
    )

    assert response.status_code == 200, response.content
    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.SCHEDULED
    assert pending_contacts(campaign) == {still_failed.contact_id}
    assert campaign.resend_dropped == {
        "total": 1,
        "reasons": [{"reason": "no_longer_failed", "count": 1}],
    }


# --- Every attempt must be a definite failure ---------------------------------------------------


def test_an_older_attempt_delivered_late_leaves_the_contact_out(
    auth_client, source, fail, number, template
):
    # A fails for C, then R1 fails for C, then Meta reports A's message delivered after all.
    original = fail("130429")
    launched_resend(
        source,
        number,
        template,
        [(original.contact, FAILED, "130429", timezone.now() - timedelta(days=1))],
    )
    CampaignRecipient.objects.filter(pk=original.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )
    client = auth_client()

    data = client.get(preview_url(source)).json()

    assert data["included"] == 0
    assert [(row["reason"], row["count"]) for row in data["leave_out"]] == [("no_longer_failed", 1)]
    assert client.post(create_url(source), {}, format="json").status_code == 409


def test_an_older_attempt_still_waiting_leaves_the_contact_out(
    auth_client, source, fail, number, template
):
    # An older attempt still queued (waiting on Meta's speed limit) isn't a definite failure.
    waiting = fail("130429", status=CampaignRecipient.Status.QUEUED)
    launched_resend(
        source,
        number,
        template,
        [(waiting.contact, FAILED, "130429", timezone.now() - timedelta(days=1))],
    )

    data = auth_client().get(preview_url(source)).json()

    assert data["included"] == 0
    assert [row["reason"] for row in data["leave_out"]] == ["no_longer_failed"]


def test_an_older_unconfirmed_attempt_leaves_the_contact_out(
    auth_client, source, fail, number, template
):
    unsure = fail("network_unknown")
    launched_resend(
        source,
        number,
        template,
        [(unsure.contact, FAILED, "130429", timezone.now() - timedelta(days=1))],
    )

    data = auth_client().get(preview_url(source)).json()

    assert data["included"] == 0
    assert [(row["reason"], row["error_code"]) for row in data["leave_out"]] == [
        ("unconfirmed", "130429")
    ]


# --- Resuming a resend checks its family again -------------------------------------------------


def running_resend(client, source) -> Campaign:
    draft = client.post(create_url(source), {}, format="json").json()
    response = client.post(
        f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json"
    )
    assert response.status_code == 200, response.content
    campaign = Campaign.objects.get(pk=draft["id"])
    assert campaign.status == Campaign.Status.RUNNING
    return services.pause(campaign)


def test_resuming_a_resend_drops_a_contact_delivered_meanwhile(auth_client, source, fail):
    late = fail("130429")
    still_failed = fail("130429")
    campaign = running_resend(auth_client(), source)
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    services.resume(campaign)

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.RUNNING
    assert pending_contacts(campaign) == {still_failed.contact_id}
    assert campaign.total_count == 1
    assert campaign.resend_dropped == {
        "total": 1,
        "reasons": [{"reason": "no_longer_failed", "count": 1}],
    }


def test_resuming_a_resend_with_nobody_left_cancels_it(auth_client, source, fail):
    late = fail("130429")
    campaign = running_resend(auth_client(), source)
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    services.resume(campaign)

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.CANCELLED
    assert not CampaignRecipient.objects.filter(campaign=campaign).exists()
    assert campaign.resend_dropped["total"] == 1


# --- Deleting ----------------------------------------------------------------------------------


def test_deleting_a_workspace_with_a_resend_family(auth_client, workspace, source, fail):
    fail("130429")
    draft = auth_client().post(create_url(source), {}, format="json").json()
    Campaign.objects.filter(pk=draft["id"]).update(status=Campaign.Status.COMPLETED)

    workspace.delete()

    assert not Campaign.objects.filter(pk__in=[source.pk, draft["id"]]).exists()


def test_a_draft_with_resends_cannot_be_deleted(auth_client, source, number, template):
    # Resends are made only from finished campaigns, so this can't happen through the API: a
    # guard for data changed by hand.
    root = CampaignFactory(phone_number=number, template=template)
    CampaignFactory(phone_number=number, template=template, resent_from=root)

    response = auth_client().delete(f"{BASE}/{root.pk}/")

    assert response.status_code == 409
    assert error(response)["code"] == "campaign_has_resends"
    assert Campaign.objects.filter(pk=root.pk).exists()


# --- Stored data -------------------------------------------------------------------------------


def test_a_bad_stored_contact_id_does_not_break_the_family(
    auth_client, source, fail, number, template
):
    x = fail("130429")
    CampaignFactory(
        phone_number=number,
        template=template,
        resent_from=source,
        resend_error_code="131042",
        audience={"tag_ids": [], "match": "any", "contact_ids": ["not-a-uuid", 7]},
    )

    data = auth_client().get(preview_url(source)).json()

    assert data["included"] == 1
    response = auth_client().post(create_url(source), {}, format="json")
    assert draft_contacts(response.json()["id"]) == {str(x.contact_id)}


def test_a_resend_of_a_resend_takes_values_from_its_page(
    auth_client, source, fail, number, template
):
    x = fail("130429")
    fixed_mapping = {
        **SOURCE_MAPPING,
        "header": {"source": "media", "value": str(uuid.uuid4()), "fallback": ""},
    }
    first = launched_resend(
        source, number, template, [(x.contact, FAILED, "130429", timezone.now())]
    )
    Campaign.objects.filter(pk=first.pk).update(variable_mapping=fixed_mapping)

    draft = auth_client().post(create_url(first), {}, format="json").json()

    saved = Campaign.objects.get(pk=draft["id"])
    assert saved.variable_mapping == fixed_mapping
    assert saved.template_id == source.template_id
    assert saved.phone_number_id == source.phone_number_id
    assert saved.resent_from_id == source.pk


def test_a_deleted_contact_does_not_block_edits_and_is_counted_at_launch(
    auth_client, source, fail, commit, fake_graph
):
    gone = fail("130429")
    stays = fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    audience = draft["audience"]
    Contact.objects.filter(pk=gone.contact_id).delete()

    # The wizard sends the audience it loaded, with the deleted contact.
    response = client.patch(
        f"{BASE}/{draft['id']}/", {"name": "Second try", "audience": audience}, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.json()["audience"]["contact_ids"] == [str(stays.contact_id)]

    # Deleted after the last edit: counted under its own reason at launch.
    other = fail("130429")
    Campaign.objects.filter(pk=draft["id"]).update(
        audience={
            "tag_ids": [],
            "match": "any",
            "contact_ids": sorted([str(stays.contact_id), str(other.contact_id)]),
        }
    )
    Contact.objects.filter(pk=other.contact_id).delete()
    with commit():
        response = client.post(
            f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json"
        )
    assert response.status_code == 200, response.content
    assert response.json()["resend_dropped"] == {
        "total": 1,
        "reasons": [{"reason": "contact_deleted", "count": 1}],
    }


def test_a_resend_keeps_its_number(auth_client, source, fail, workspace, number):
    fail("130429")
    other_number = PhoneNumberFactory(workspace=workspace, waba=number.waba)
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()

    response = client.patch(
        f"{BASE}/{draft['id']}/", {"phone_number_id": str(other_number.pk)}, format="json"
    )

    assert response.status_code == 409
    assert error(response)["code"] == "resend_draft_locked"


# --- Round 4: the send batch, skipped attempts, the number, Meta code 1 --------------------------


def test_the_send_batch_skips_a_contact_delivered_after_launch(auth_client, source, fail):
    late = fail("130429")
    still_failed = fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    response = client.post(
        f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json"
    )
    assert response.status_code == 200, response.content
    # Meta reports the original message delivered after the launch, before the batch runs.
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    send_batch.apply(args=[draft["id"]])

    rows = {
        row.contact_id: row for row in CampaignRecipient.objects.filter(campaign_id=draft["id"])
    }
    assert rows[late.contact_id].status == CampaignRecipient.Status.SKIPPED
    assert rows[late.contact_id].skip_reason == "no_longer_failed"
    assert rows[late.contact_id].message_id is None
    assert rows[still_failed.contact_id].status == CampaignRecipient.Status.QUEUED
    campaign = Campaign.objects.get(pk=draft["id"])
    assert campaign.skipped_count == 1
    assert campaign.queued_count == 1


def test_a_skipped_attempt_that_was_queued_is_not_a_definite_failure(
    auth_client, source, fail, number, template
):
    # The original's message reached the inbox, then was skipped: today by a dispatch policy skip,
    # after the speed-limit-retry merge also by Cancel. It may have gone out.
    stopped = fail(
        "",
        status=CampaignRecipient.Status.SKIPPED,
        skip_reason=CampaignRecipient.SkipReason.CANCELLED,
        queued_at=timezone.now() - timedelta(days=1),
    )
    launched_resend(
        source,
        number,
        template,
        [(stopped.contact, FAILED, "130429", timezone.now() - timedelta(hours=30))],
    )

    data = auth_client().get(preview_url(source)).json()

    assert data["included"] == 0
    assert [row["reason"] for row in data["leave_out"]] == ["no_longer_failed"]


def test_nobody_left_on_resume_goes_through_the_normal_cancel(
    auth_client, source, fail, monkeypatch
):
    in_flight = fail("130429")
    late = fail("130429")
    campaign = running_resend(auth_client(), source)
    # One message is already with the inbox; the other contact got the original meanwhile.
    CampaignRecipient.objects.filter(campaign=campaign, contact=in_flight.contact).update(
        status=CampaignRecipient.Status.QUEUED, queued_at=timezone.now()
    )
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )
    cancels = []
    real_cancel = services.cancel
    monkeypatch.setattr(services, "cancel", lambda c: cancels.append(c.pk) or real_cancel(c))

    services.resume(campaign)

    assert cancels == [campaign.pk]
    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.CANCELLED
    assert not CampaignRecipient.objects.filter(
        campaign=campaign, status=CampaignRecipient.Status.PENDING
    ).exists()
    assert campaign.resend_dropped["reasons"] == [{"reason": "no_longer_failed", "count": 1}]


def disconnect(number):
    type(number).objects.filter(pk=number.pk).update(
        registration_status=type(number).RegistrationStatus.FAILED
    )


def test_a_disconnected_number_is_named_clearly(auth_client, source, fail, number):
    fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    Campaign.objects.filter(pk=draft["id"]).delete()
    disconnect(number)

    assert client.get(preview_url(source)).json()["number_disconnected"] is True
    response = client.post(create_url(source), {}, format="json")
    assert response.status_code == 409
    assert error(response)["code"] == "resend_number_disconnected"
    assert "no longer connected" in error(response)["message"]


def test_launching_a_resend_on_a_disconnected_number(auth_client, source, fail, number):
    fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    disconnect(number)

    response = client.post(
        f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json"
    )

    assert response.status_code == 409
    assert error(response)["code"] == "resend_number_disconnected"
    assert Campaign.objects.get(pk=draft["id"]).status == Campaign.Status.DRAFT


def test_meta_code_1_is_unconfirmed_and_not_sent_connection_is_resent(auth_client, source, fail):
    fail("1")
    never_left = fail("not_sent_connection")

    data = auth_client().get(preview_url(source)).json()

    assert data["include"] == [
        {"error_code": "not_sent_connection", "count": 1, "fix": "connection"}
    ]
    assert [(row["reason"], row["error_code"]) for row in data["leave_out"]] == [
        ("unconfirmed", "1")
    ]
    draft = auth_client().post(create_url(source), {}, format="json").json()
    assert draft_contacts(draft["id"]) == {str(never_left.contact_id)}


# --- Round 4: more launch, start and delete cases ----------------------------------------------


def test_the_launch_applies_the_definite_failure_rule(
    auth_client, source, fail, number, template, commit, fake_graph
):
    older = fail("130429")
    plain = fail("130429")
    launched_resend(
        source,
        number,
        template,
        [(older.contact, FAILED, "130429", timezone.now() - timedelta(days=1))],
    )
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    assert draft_contacts(draft["id"]) == {str(older.contact_id), str(plain.contact_id)}
    # The original's message to ``older`` turns out delivered.
    CampaignRecipient.objects.filter(pk=older.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    with commit():
        response = client.post(
            f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json"
        )

    assert response.status_code == 200, response.content
    assert response.json()["resend_dropped"] == {
        "total": 1,
        "reasons": [{"reason": "no_longer_failed", "count": 1}],
    }


def test_a_resend_resumed_back_to_scheduled_is_checked_at_its_start(auth_client, source, fail):
    late = fail("130429")
    still_failed = fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    later = (timezone.now() + timedelta(hours=2)).isoformat()
    client.post(
        f"{BASE}/{draft['id']}/launch/",
        {"consent_attested": True, "scheduled_at": later},
        format="json",
    )
    campaign = services.pause(Campaign.objects.get(pk=draft["id"]))
    campaign = services.resume(campaign)
    assert campaign.status == Campaign.Status.SCHEDULED
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )
    Campaign.objects.filter(pk=campaign.pk).update(
        scheduled_at=timezone.now() - timedelta(minutes=1)
    )

    assert services.start_scheduled(campaign.pk) is True

    campaign.refresh_from_db()
    assert pending_contacts(campaign) == {still_failed.contact_id}
    assert campaign.resend_dropped["reasons"] == [{"reason": "no_longer_failed", "count": 1}]


def test_a_deleted_contact_leaves_the_audience_at_start(auth_client, source, fail):
    gone = fail("130429")
    stays = fail("130429")
    campaign = scheduled_resend(auth_client(), source)
    Contact.objects.filter(pk=gone.contact_id).delete()

    assert services.start_scheduled(campaign.pk) is True

    campaign.refresh_from_db()
    assert campaign.audience["contact_ids"] == [str(stays.contact_id)]
    assert campaign.resend_dropped is None


def test_deleting_a_number_with_a_resend_family(auth_client, source, fail, number):
    fail("130429")
    draft = auth_client().post(create_url(source), {}, format="json").json()
    Campaign.objects.filter(pk=draft["id"]).update(status=Campaign.Status.COMPLETED)

    number.delete()

    assert not Campaign.objects.filter(pk__in=[source.pk, draft["id"]]).exists()


def test_a_bad_id_in_a_resend_is_counted_at_launch(auth_client, source, fail, commit, fake_graph):
    stays = fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    Campaign.objects.filter(pk=draft["id"]).update(
        audience={"tag_ids": [], "match": "any", "contact_ids": [str(stays.contact_id), "bad-id"]}
    )

    with commit():
        response = client.post(
            f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json"
        )

    assert response.status_code == 200, response.content
    assert response.json()["resend_dropped"] == {
        "total": 1,
        "reasons": [{"reason": "contact_deleted", "count": 1}],
    }


def test_the_failure_reasons_link_to_the_draft_for_every_failed_contact(auth_client, source, fail):
    fail("130429")
    fail("131042")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()

    rows = client.get(f"{BASE}/{source.pk}/failure-reasons/").json()["reasons"]

    assert {row["resend_draft_id"] for row in rows} == {draft["id"]}
    assert all(row["can_resend"] for row in rows)


def test_a_resend_page_keeps_its_query_count_bounded(auth_client, source, fail, number, template):
    contacts = [fail("130429").contact for _ in range(6)]
    first = launched_resend(
        source,
        number,
        template,
        [(contact, FAILED, "131042", timezone.now() - timedelta(days=1)) for contact in contacts],
    )
    client = auth_client()

    for suffix in ("failure-reasons/", "resend-failed/preview/"):
        with CaptureQueriesContext(connection) as queries:
            response = client.get(f"{BASE}/{first.pk}/{suffix}")
        assert response.status_code == 200, response.content
        assert len(queries) <= 10, [query["sql"] for query in queries]


# --- Round 5: the dispatch check, batch skip reasons, draft links -------------------------------


def test_dispatch_skips_a_resend_message_whose_contact_got_it_meanwhile(
    auth_client, source, fail, commit, fake_graph
):
    late = fail("130429")
    fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    client.post(f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json")
    send_batch.apply(args=[draft["id"]])
    row = CampaignRecipient.objects.get(campaign_id=draft["id"], contact=late.contact)
    assert row.status == CampaignRecipient.Status.QUEUED
    # Meta reports the original message delivered after the batch queued the resend's message.
    CampaignRecipient.objects.filter(pk=late.pk).update(
        status=CampaignRecipient.Status.DELIVERED, error_code="", failed_at=None
    )

    with commit():
        dispatch_message.apply(args=[str(row.message_id)])

    assert fake_graph.calls_to("send_message") == []
    message = Message.objects.get(pk=row.message_id)
    assert message.status == Message.Status.FAILED
    assert message.error_code == "resend_not_needed"
    row.refresh_from_db()
    assert row.status == CampaignRecipient.Status.SKIPPED
    assert row.skip_reason == "no_longer_failed"


def test_dispatch_lets_a_plain_campaign_message_through(launched, commit, fake_graph):
    campaign, _ = launched(1)
    send_batch.apply(args=[str(campaign.pk)])
    row = CampaignRecipient.objects.get(campaign=campaign)

    with commit():
        dispatch_message.apply(args=[str(row.message_id)])

    assert len(fake_graph.calls_to("send_message")) == 1


def test_the_batch_records_the_real_skip_reason(auth_client, source, fail, number, template):
    opts_out = fail("130429")
    no_opt_in = fail("130429")
    reached = fail("130429")
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()
    client.post(f"{BASE}/{draft['id']}/launch/", {"consent_attested": True}, format="json")
    Contact.objects.filter(pk=opts_out.contact_id).update(
        marketing_opt_in_status=Contact.OptInStatus.OPTED_OUT
    )
    Contact.objects.filter(pk=no_opt_in.contact_id).update(
        marketing_opt_in_status=Contact.OptInStatus.UNKNOWN
    )
    launched_resend(
        source, number, template, [(reached.contact, CampaignRecipient.Status.READ, "", None)]
    )

    send_batch.apply(args=[draft["id"]])

    reasons = {
        row.contact_id: (row.status, row.skip_reason)
        for row in CampaignRecipient.objects.filter(campaign_id=draft["id"])
    }
    skipped = CampaignRecipient.Status.SKIPPED
    assert reasons == {
        opts_out.contact_id: (skipped, "opted_out"),
        no_opt_in.contact_id: (skipped, "not_opted_in"),
        reached.contact_id: (skipped, "already_resent"),
    }
    assert Campaign.objects.get(pk=draft["id"]).skipped_count == 3


def test_the_draft_for_every_failed_contact_is_linked_only_where_it_fits(auth_client, source, fail):
    fail("130429")
    fail("131026")
    fail("131049", failed_at=timezone.now() - timedelta(hours=2))
    client = auth_client()
    draft = client.post(create_url(source), {}, format="json").json()

    rows = {
        row["error_code"]: row
        for row in client.get(f"{BASE}/{source.pk}/failure-reasons/").json()["reasons"]
    }

    assert rows["130429"]["resend_draft_id"] == draft["id"]
    assert rows["131026"]["resend_draft_id"] is None
    assert rows["131026"]["can_resend"] is False
    assert rows["131049"]["resend_draft_id"] is None
    assert rows["131049"]["resend_available_at"] is not None


def test_unclear_send_codes(auth_client, source, fail):
    fail("meta_unconfirmed")
    fail("media_upload_failed")
    fail("graph_refused")

    data = auth_client().get(preview_url(source)).json()

    assert sorted((row["error_code"], row["fix"]) for row in data["include"]) == [
        ("graph_refused", ""),
        ("media_upload_failed", "file"),
    ]
    assert [(row["reason"], row["error_code"]) for row in data["leave_out"]] == [
        ("unconfirmed", "meta_unconfirmed")
    ]
