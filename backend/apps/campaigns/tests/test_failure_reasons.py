"""``GET /api/v1/campaigns/{id}/failure-reasons/`` and the recipients ``error_code`` filter."""

from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from apps.campaigns.factories import CampaignFactory, CampaignRecipientFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from common.roles import Role

from .conftest import BASE

pytestmark = pytest.mark.django_db

FAILED = CampaignRecipient.Status.FAILED


def url(campaign, suffix="failure-reasons/") -> str:
    return f"{BASE}/{campaign.pk}/{suffix}"


def fail(campaign, code: str, count: int = 1, status=FAILED, **fields):
    for _ in range(count):
        CampaignRecipientFactory(campaign=campaign, status=status, error_code=code, **fields)


def reason(code, count, *, can_resend=True, resend_available_at=None):
    return {
        "error_code": code,
        "count": count,
        "can_resend": can_resend,
        "resend_available_at": resend_available_at,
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
            reason("131026", 3, can_resend=False),  # ties: by code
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

    # User, membership and workspace lookups, the campaign, then one aggregate.
    with django_assert_max_num_queries(6):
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

    assert {code: row["can_resend"] for code, row in rows.items()} == {
        "network_unknown": False,
        "graph_error": False,
        "131051": False,
        "131049": True,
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
