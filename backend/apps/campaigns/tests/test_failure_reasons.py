"""``GET /api/v1/campaigns/{id}/failure-reasons/`` and the recipients ``error_code`` filter."""

from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from apps.campaigns.factories import CampaignFactory, CampaignRecipientFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.contacts.factories import ContactFactory
from apps.contacts.models import Contact
from common.roles import Role

from .conftest import BASE

pytestmark = pytest.mark.django_db

FAILED = CampaignRecipient.Status.FAILED


def url(campaign, suffix="failure-reasons/") -> str:
    return f"{BASE}/{campaign.pk}/{suffix}"


def fail(campaign, code: str, count: int = 1, status=FAILED, **fields):
    """Failed recipients of opted-in contacts (the template is a marketing one)."""
    for _ in range(count):
        contact = ContactFactory(
            workspace=campaign.workspace, marketing_opt_in_status=Contact.OptInStatus.OPTED_IN
        )
        CampaignRecipientFactory(
            campaign=campaign, contact=contact, status=status, error_code=code, **fields
        )


def reason(code, count, *, resend_count=None, available_at=None, draft_id=None):
    resend_count = count if resend_count is None else resend_count
    return {
        "error_code": code,
        "count": count,
        "resend_count": resend_count,
        "can_resend": bool(resend_count or draft_id),
        "resend_available_at": available_at,
        "resend_draft_id": draft_id,
    }


@pytest.fixture
def campaign(number, template):
    return CampaignFactory(phone_number=number, template=template, status=Campaign.Status.COMPLETED)


def test_counts_every_failed_recipient_by_code_largest_first(auth_client, campaign):
    # More failures than one page of recipients (20), so the counts can't come from a page.
    fail(campaign, "130429", 30)
    fail(campaign, "131042", 3)
    fail(campaign, "131026", 3)
    fail(campaign, "", 1)
    fail(campaign, "130429", 2, status=CampaignRecipient.Status.DELIVERED)  # not failed now
    fail(campaign, "131049", 1, status=CampaignRecipient.Status.SKIPPED)

    response = auth_client(Role.VIEWER).get(url(campaign))

    assert response.status_code == 200, response.content
    assert response.json() == {
        "total_failed": 37,
        "reasons": [
            reason("130429", 30),
            reason("131026", 3, resend_count=0),  # ties: by code; sending again can't help
            reason("131042", 3),
            reason("", 1),
        ],
    }


def test_no_failures(auth_client, campaign):
    assert auth_client().get(url(campaign)).json() == {"total_failed": 0, "reasons": []}


def test_tenant_isolation(auth_client, campaign, other_workspace):
    fail(campaign, "130429", 2)
    theirs = CampaignFactory(
        phone_number__workspace=other_workspace,
        phone_number__waba__workspace=other_workspace,
        status=Campaign.Status.COMPLETED,
    )
    fail(theirs, "131042", 5)

    mine = auth_client().get(url(campaign)).json()
    assert mine == {"total_failed": 2, "reasons": [reason("130429", 2)]}
    # Their campaign is unknown here, and ours is unknown to them.
    assert auth_client().get(url(theirs)).status_code == 404
    assert auth_client(workspace=other_workspace).get(url(campaign)).status_code == 404


@pytest.mark.parametrize("failures", [1, 40])
def test_query_count_is_bounded(auth_client, campaign, django_assert_max_num_queries, failures):
    for index in range(failures):
        fail(campaign, f"13{index % 7:04d}")
    client = auth_client()

    # User, membership and workspace lookups, the campaign, the aggregate, then the family's resend
    # counts (one aggregate) and its open drafts.
    with django_assert_max_num_queries(8):
        response = client.get(url(campaign))

    assert response.json()["total_failed"] == failures


def test_recipients_filter_by_error_code(auth_client, campaign):
    fail(campaign, "130429", 3)
    fail(campaign, "131042", 2)
    client = auth_client(Role.VIEWER)

    body = client.get(url(campaign, "recipients/?status=failed&error_code=130429")).json()

    assert len(body["results"]) == 3
    assert {row["error_code"] for row in body["results"]} == {"130429"}
    assert len(client.get(url(campaign, "recipients/?error_code=999999")).json()["results"]) == 0
    too_long = client.get(url(campaign, f"recipients/?error_code={'9' * 65}"))
    assert too_long.status_code == 400


def test_which_reasons_a_resend_can_include(auth_client, campaign):
    now = timezone.now()
    fail(campaign, "network_unknown")
    fail(campaign, "graph_error")
    fail(campaign, "131051")
    fail(campaign, "131049", failed_at=now - timedelta(hours=2))
    fail(campaign, "131049", failed_at=now - timedelta(hours=5))
    fail(campaign, "131047")

    rows = {row["error_code"]: row for row in auth_client().get(url(campaign)).json()["reasons"]}

    assert {code: row["resend_count"] for code, row in rows.items()} == {
        "network_unknown": 0,
        "graph_error": 0,
        "131051": 0,
        "131049": 0,
        "131047": 1,
    }
    assert {code: row["can_resend"] for code, row in rows.items()} == {
        "network_unknown": False,
        "graph_error": False,
        "131051": False,
        "131049": False,
        "131047": True,
    }
    # 131049: from 24 hours after the latest of them.
    available = datetime.fromisoformat(rows["131049"]["resend_available_at"])
    assert abs(available - (now + timedelta(hours=22))) < timedelta(minutes=1)
    assert rows["131047"]["resend_available_at"] is None


def test_131049_can_be_resent_once_24_hours_passed(auth_client, campaign):
    fail(campaign, "131049", failed_at=timezone.now() - timedelta(hours=25))

    [row] = auth_client().get(url(campaign)).json()["reasons"]

    assert row == reason("131049", 1)


def test_the_resend_count_matches_the_preview(auth_client, campaign, number, template):
    fail(campaign, "130429", 4)
    fail(campaign, "131042", 2)
    fail(campaign, "130429", 1, skip_reason="")
    # One of the 130429 contacts got a later resend of the family.
    reached = CampaignRecipient.objects.filter(campaign=campaign, error_code="130429").first()
    later = CampaignFactory(
        phone_number=number,
        template=template,
        status=Campaign.Status.COMPLETED,
        resent_from=campaign,
    )
    CampaignRecipientFactory(
        campaign=later, contact=reached.contact, status=CampaignRecipient.Status.DELIVERED
    )
    client = auth_client()

    rows = {row["error_code"]: row for row in client.get(url(campaign)).json()["reasons"]}
    for code in ("130429", "131042"):
        preview = client.get(url(campaign, f"resend-failed/preview/?error_code={code}")).json()
        assert rows[code]["resend_count"] == preview["included"]
    assert rows["130429"]["count"] == 5
    assert rows["130429"]["resend_count"] == 4

    # With an open draft for the code, the row points at it.
    draft = client.post(url(campaign, "resend-failed/"), {"error_code": "131042"}, format="json")
    rows = {row["error_code"]: row for row in client.get(url(campaign)).json()["reasons"]}
    assert rows["131042"]["resend_draft_id"] == draft.json()["id"]
    assert rows["131042"]["can_resend"] is True
    assert rows["130429"]["resend_draft_id"] is None


def test_a_campaign_still_sending_offers_no_resend(auth_client, campaign):
    Campaign.objects.filter(pk=campaign.pk).update(status=Campaign.Status.PAUSED)
    fail(campaign, "130429", 2)

    [row] = auth_client().get(url(campaign)).json()["reasons"]

    assert row == reason("130429", 2, resend_count=0)


def test_131049_waiting_time_falls_back_to_the_last_change(auth_client, campaign):
    fail(campaign, "131049", failed_at=None)

    [row] = auth_client().get(url(campaign)).json()["reasons"]

    assert row["resend_count"] == 0
    available = datetime.fromisoformat(row["resend_available_at"])
    assert abs(available - (timezone.now() + timedelta(hours=24))) < timedelta(minutes=1)
