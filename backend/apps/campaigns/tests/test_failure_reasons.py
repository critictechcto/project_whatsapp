"""``GET /api/v1/campaigns/{id}/failure-reasons/`` and the recipients ``error_code`` filter."""

import pytest

from apps.campaigns.factories import CampaignFactory, CampaignRecipientFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from common.roles import Role

from .conftest import BASE

pytestmark = pytest.mark.django_db

FAILED = CampaignRecipient.Status.FAILED


def url(campaign, suffix="failure-reasons/") -> str:
    return f"{BASE}/{campaign.pk}/{suffix}"


def fail(campaign, code: str, count: int = 1, status=FAILED):
    for _ in range(count):
        CampaignRecipientFactory(campaign=campaign, status=status, error_code=code)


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
        "total_unconfirmed": 0,
        "reasons": [
            {"error_code": "130429", "count": 30},
            {"error_code": "131026", "count": 3},  # ties: by code
            {"error_code": "131042", "count": 3},
            {"error_code": "", "count": 1},
        ],
    }


def test_no_failures(auth_client, campaign):
    assert auth_client().get(url(campaign)).json() == {
        "total_failed": 0,
        "total_unconfirmed": 0,
        "reasons": [],
    }


def test_tenant_isolation(auth_client, campaign, other_workspace):
    fail(campaign, "130429", 2)
    theirs = CampaignFactory(
        phone_number__workspace=other_workspace,
        phone_number__waba__workspace=other_workspace,
        status=Campaign.Status.COMPLETED,
    )
    fail(theirs, "131042", 5)

    mine = auth_client().get(url(campaign)).json()
    assert mine == {
        "total_failed": 2,
        "total_unconfirmed": 0,
        "reasons": [{"error_code": "130429", "count": 2}],
    }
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


def test_not_confirmed_recipients_are_counted_on_their_own(auth_client, campaign):
    fail(campaign, "network_unknown", 3)
    fail(campaign, "invalid_response", 1)
    fail(campaign, "meta_unconfirmed", 2)  # Meta's code 1 on the send
    fail(campaign, "graph_error", 1)
    fail(campaign, "131026", 4)
    fail(campaign, "not_sent_connection", 2)  # never left UpChatz: not "Not confirmed"
    fail(campaign, "1", 1)  # code 1 from a status webhook: Meta accepted it, then it failed
    fail(campaign, "media_upload_failed", 1)
    fail(campaign, "graph_refused", 1)
    fail(campaign, "network_unknown", 5, status=CampaignRecipient.Status.DELIVERED)  # not failed

    body = auth_client(Role.VIEWER).get(url(campaign)).json()

    assert body["total_failed"] == 16
    assert body["total_unconfirmed"] == 7
    assert {"error_code": "network_unknown", "count": 3} in body["reasons"]
    assert {"error_code": "not_sent_connection", "count": 2} in body["reasons"]
