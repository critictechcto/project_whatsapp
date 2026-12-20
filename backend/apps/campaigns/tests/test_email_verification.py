"""Sending a campaign needs a confirmed email while EMAIL_VERIFICATION_REQUIRED_FROM applies."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.factories import UserFactory
from apps.campaigns import tasks
from apps.campaigns.factories import CampaignFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from common.roles import Role
from common.testing import assert_email_not_verified

from .conftest import tag_audience
from .test_api import body, url

pytestmark = pytest.mark.django_db

Status = Campaign.Status
ATTESTED = {"consent_attested": True}


@pytest.fixture
def draft(number, template, tag, make_contact):
    make_contact()
    return CampaignFactory(phone_number=number, template=template, audience=tag_audience(tag))


def row(campaign) -> dict:
    return Campaign.objects.filter(pk=campaign.pk).values().get()


def in_hours(hours: int) -> str:
    return (timezone.now() + timedelta(hours=hours)).isoformat()


@pytest.mark.parametrize("extra", [{}, {"scheduled_at": 24}, {"consent_attested": False}])
def test_launch_and_schedule_are_blocked(auth_client, draft, email_verification_on, commit, extra):
    data = {**ATTESTED, **extra}
    if "scheduled_at" in data:
        data["scheduled_at"] = in_hours(data["scheduled_at"])
    before = row(draft)

    with commit() as callbacks:
        response = auth_client().post(url(draft, "launch/"), data, format="json")

    assert_email_not_verified(response)
    assert callbacks == []
    assert row(draft) == before
    assert not CampaignRecipient.objects.exists()


@pytest.mark.parametrize("scheduled", [True, False])
def test_resume_is_blocked_but_pause_and_cancel_are_not(
    auth_client, launched, email_verification_on, scheduled
):
    when = {"scheduled_at": timezone.now() + timedelta(hours=2)} if scheduled else {}
    campaign, _ = launched(1, **when)
    client = auth_client()

    paused = client.post(url(campaign, "pause/"))
    assert paused.status_code == 200 and paused.json()["status"] == "paused"
    before = row(campaign)
    assert_email_not_verified(client.post(url(campaign, "resume/")))
    assert row(campaign) == before
    cancelled = client.post(url(campaign, "cancel/"))
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"


@pytest.mark.parametrize("field", ["scheduled_at", "audience", "name"])
def test_editing_a_scheduled_campaign_is_blocked(
    auth_client, launched, tag, email_verification_on, field
):
    campaign, _ = launched(1, scheduled_at=timezone.now() + timedelta(hours=2))
    change = {"scheduled_at": in_hours(5), "audience": tag_audience(tag), "name": "New"}[field]
    before = row(campaign)

    response = auth_client().patch(url(campaign), {field: change}, format="json")

    assert_email_not_verified(response)
    assert row(campaign) == before


def test_drafts_stay_open_and_never_send(
    auth_client, number, template, tag, make_contact, email_verification_on, commit
):
    make_contact()
    client = auth_client()
    with commit():
        created = client.post(url(), body(template, tag, scheduled_at=in_hours(1)), format="json")
        assert created.status_code == 201, created.content
        draft = Campaign.objects.get()
        edited = client.patch(url(draft), {"scheduled_at": in_hours(3)}, format="json")
        assert edited.status_code == 200, edited.content
        assert client.post(url(draft, "audience-preview/")).status_code == 200

    Campaign.objects.update(scheduled_at=timezone.now() - timedelta(minutes=1))
    with commit():
        assert tasks.start_due.apply().get() == 0
    assert Campaign.objects.get().status == Status.DRAFT
    assert client.delete(url(draft)).status_code == 204


def test_role_is_checked_first(auth_client, draft, email_verification_on):
    agent = auth_client(Role.AGENT)
    for response in (
        agent.post(url(draft, "launch/"), ATTESTED, format="json"),
        agent.post(url(draft, "resume/")),
        agent.patch(url(draft), {"name": "x"}, format="json"),
    ):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "insufficient_role"


@pytest.mark.parametrize(
    "fields",
    [
        {"email_verified_at": timezone.now()},
        {"date_joined": timezone.now() - timedelta(days=2)},
    ],
)
def test_verified_and_older_accounts_send(auth_client, draft, email_verification_on, fields):
    client = auth_client(Role.ADMIN, user=UserFactory(**fields))

    scheduled = client.post(
        url(draft, "launch/"), {**ATTESTED, "scheduled_at": in_hours(2)}, format="json"
    )
    assert scheduled.status_code == 200, scheduled.content
    moved = client.patch(url(draft), {"scheduled_at": in_hours(4)}, format="json")
    assert moved.status_code == 200, moved.content
    assert client.post(url(draft, "pause/")).status_code == 200
    assert client.post(url(draft, "resume/")).status_code == 200


@pytest.mark.parametrize("value", ["", "soon"])
def test_rule_off(auth_client, draft, settings, value):
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = value

    response = auth_client().post(url(draft, "launch/"), ATTESTED, format="json")

    assert response.status_code == 200, response.content


def test_scheduled_campaign_of_an_unverified_creator_still_sends(
    launched, user, commit, fake_graph, email_verification_on
):
    campaign, _ = launched(2, scheduled_at=timezone.now() + timedelta(hours=1), created_by=user)
    Campaign.objects.update(scheduled_at=timezone.now() - timedelta(seconds=5), attested_by=user)

    with commit():
        assert tasks.start_due.apply().get() == 1
    with commit():
        tasks.send_batch.apply(args=[str(campaign.pk)])

    campaign.refresh_from_db()
    assert campaign.status in (Status.RUNNING, Status.COMPLETED)
    assert len(fake_graph.calls_to("send_message")) == 2


def test_running_campaign_of_an_unverified_creator_keeps_sending(
    launched, user, commit, fake_graph, email_verification_on
):
    campaign, _ = launched(2, created_by=user)

    with commit():
        assert tasks.send_batch.apply(args=[str(campaign.pk)]).get() == 2

    assert len(fake_graph.calls_to("send_message")) == 2
