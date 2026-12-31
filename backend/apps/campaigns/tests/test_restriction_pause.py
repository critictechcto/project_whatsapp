"""Campaigns pause by themselves when Meta restricts the sending number or account, or reports
another problem that stops every message from it."""

from datetime import timedelta

import pytest
from celery.exceptions import Retry
from django.core.cache import cache
from django.utils import timezone

from apps.campaigns import services, tasks
from apps.campaigns.factories import CampaignFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.inbox import sending
from apps.inbox.models import Message
from apps.inbox.tasks import MAX_SEND_RETRIES, dispatch_message
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.whatsapp import services as whatsapp_services
from apps.whatsapp.client.errors import (
    AccountRestrictedError,
    GraphAPIError,
    PaymentRequiredError,
    PhoneRegistrationError,
    TransientError,
)
from apps.whatsapp.factories import PhoneNumberFactory
from apps.whatsapp.models import PhoneNumber
from common import events

from .conftest import tag_audience

pytestmark = pytest.mark.django_db

Status = Campaign.Status
RecipientStatus = CampaignRecipient.Status
# Approved later than the first five: the number is unregistered (133010, 131045), a test
# number's display name isn't approved (131037) or the account is in maintenance (131057).
NEW_CODES = ["133010", "131045", "131037", "131057"]


def delivery(recipient, status, *, error_code="", at=None):
    message = recipient.message
    return events.MessageDeliveryUpdated(
        workspace_id=message.workspace_id,
        message_id=message.pk,
        conversation_id=message.conversation_id,
        source="campaign",
        source_ref=str(recipient.campaign_id),
        status=status,
        error_code=error_code,
        occurred_at=at or timezone.now(),
    )


def recipients(campaign, status=None):
    rows = CampaignRecipient.objects.filter(campaign=campaign).select_related("message")
    if status:
        rows = rows.filter(status=status)
    return list(rows.order_by("created_at", "pk"))


def reload(instance):
    instance.refresh_from_db()
    return instance


@pytest.fixture
def started(launched, settings):
    """``started(count)`` -> running campaign whose first batch (2) is queued, rest pending."""
    settings.CAMPAIGN_BATCH_SIZE = 2

    def make(count=4, **fields):
        campaign, _ = launched(count, **fields)
        tasks.send_batch.apply(args=[str(campaign.pk)])  # no commit: nothing dispatched yet
        return reload(campaign)

    return make


@pytest.fixture
def deliver(emit, commit, fake_graph):
    """Emits a delivery update and runs what it queues on commit (the restriction pause task, and
    the whatsapp registration check, which reads the number from the fake Graph API)."""

    def _deliver(event) -> None:
        with commit():
            emit(events.message_delivery_updated, event)

    return _deliver


@pytest.fixture
def pauses(monkeypatch):
    """Every call to ``services.set_paused``: one per pause, each sends one realtime notice."""
    calls = []
    original = services.set_paused

    def spy(campaign, reason=None, **kwargs):
        calls.append((campaign.pk, reason, kwargs.get("code", "")))
        return original(campaign, reason, **kwargs)

    monkeypatch.setattr(services, "set_paused", spy)
    return calls


# --- Pausing from a failed-status webhook ----------------------------------------------------


@pytest.mark.parametrize("code", ["131048", "131064", "131031", "368", "131042", *NEW_CODES])
def test_a_restriction_pauses_the_campaign_and_keeps_untried_customers(
    started, deliver, pauses, code
):
    campaign = started(4)
    first, second = recipients(campaign, RecipientStatus.QUEUED)

    deliver(delivery(first, "failed", error_code=code))

    campaign = reload(campaign)
    assert campaign.status == Status.PAUSED
    assert campaign.last_error_code == code
    assert f"error {code}" in campaign.last_error
    assert "paused" in campaign.last_error
    assert reload(first).status == RecipientStatus.FAILED
    assert reload(second).status == RecipientStatus.QUEUED  # in flight: may still finish
    assert len(recipients(campaign, RecipientStatus.PENDING)) == 2
    assert len(pauses) == 1


@pytest.mark.parametrize("code", ["131026", "130472", "131049", "131050", "131047", "130497"])
def test_per_person_failures_never_pause(started, deliver, pauses, code):
    campaign = started(4)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)

    deliver(delivery(first, "failed", error_code=code))

    campaign = reload(campaign)
    assert campaign.status == Status.RUNNING
    assert pauses == []


@pytest.mark.parametrize("code", ["131048", *NEW_CODES])
def test_many_failures_make_one_pause_and_one_notice(started, deliver, pauses, code):
    campaign = started(4)
    first, second = recipients(campaign, RecipientStatus.QUEUED)

    deliver(delivery(first, "failed", error_code=code))
    paused_at = reload(campaign).paused_at
    deliver(delivery(second, "failed", error_code=code))
    deliver(delivery(first, "failed", error_code=code))  # retry

    campaign = reload(campaign)
    assert campaign.status == Status.PAUSED
    assert campaign.paused_at == paused_at
    assert len(pauses) == 1
    assert reload(second).status == RecipientStatus.FAILED


def test_paused_batches_send_nothing_more(started, deliver, fake_graph):
    campaign = started(4)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    deliver(delivery(first, "failed", error_code="131048"))

    assert tasks.send_batch.apply(args=[str(campaign.pk)]).get() == 0
    assert len(recipients(campaign, RecipientStatus.PENDING)) == 2
    assert fake_graph.calls_to("send_message") == []


# --- Late and replayed failures --------------------------------------------------------------


@pytest.mark.parametrize("code", ["131048", *NEW_CODES])
def test_a_failure_from_before_the_resume_does_not_pause_again(started, deliver, pauses, code):
    campaign = started(6)
    first, second = recipients(campaign, RecipientStatus.QUEUED)
    sent_before = timezone.now()
    deliver(delivery(first, "failed", error_code=code))
    services.resume(reload(campaign))

    # Meta's failed status for a message sent before the resume arrives late (or is replayed).
    deliver(
        delivery(second, "failed", error_code=code, at=sent_before),
    )
    deliver(
        delivery(first, "failed", error_code=code, at=sent_before),
    )

    campaign = reload(campaign)
    assert campaign.status == Status.RUNNING
    assert campaign.resumed_at is not None
    assert (campaign.last_error, campaign.last_error_code) == ("", "")
    assert len(pauses) == 1


def test_a_failure_after_the_resume_pauses_again(started, deliver, pauses):
    campaign = started(6)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    deliver(delivery(first, "failed", error_code="131048"))
    services.resume(reload(campaign))
    tasks.send_batch.apply(args=[str(campaign.pk)])  # queues the next two
    third, _ = recipients(campaign, RecipientStatus.QUEUED)[-2:]

    deliver(
        delivery(third, "failed", error_code="131048", at=timezone.now() + timedelta(seconds=1)),
    )

    assert reload(campaign).status == Status.PAUSED
    assert len(pauses) == 2


def test_a_campaign_with_nothing_left_to_send_gets_a_note_not_a_pause(launched, deliver, pauses):
    campaign, _ = launched(2)
    tasks.send_batch.apply(args=[str(campaign.pk)])
    first, second = recipients(campaign)

    deliver(delivery(first, "failed", error_code="131048"))
    deliver(delivery(second, "delivered"))

    campaign = reload(campaign)
    assert campaign.status == Status.COMPLETED
    assert campaign.last_error_code == "131048"
    assert "error 131048" in campaign.last_error
    assert pauses == []


def test_a_finished_campaign_gets_the_note(launched, deliver, pauses):
    campaign, _ = launched(2)
    tasks.send_batch.apply(args=[str(campaign.pk)])
    first, second = recipients(campaign)
    deliver(delivery(first, "delivered"))
    deliver(delivery(second, "sent"))
    assert reload(campaign).status == Status.COMPLETED

    # Meta's failed status for a message it had accepted arrives after the campaign finished.
    deliver(delivery(second, "failed", error_code="131042"))

    campaign = reload(campaign)
    assert campaign.status == Status.COMPLETED
    assert campaign.last_error_code == "131042"
    assert "error 131042" in campaign.last_error
    assert pauses == []


# --- The immediate error at send -------------------------------------------------------------


def test_an_error_at_send_pauses_and_resume_sends_only_the_untried(
    started, commit, fake_graph, pauses
):
    campaign = started(4)
    queued = recipients(campaign, RecipientStatus.QUEUED)
    fake_graph.fail(
        "send_message", AccountRestrictedError("Restricted", code=131048), times=len(queued)
    )

    for recipient in queued:
        with commit():
            dispatch_message.apply(args=[str(recipient.message_id)])

    campaign = reload(campaign)
    assert campaign.status == Status.PAUSED
    assert campaign.last_error_code == "131048"
    assert [r.status for r in recipients(campaign)] == ["failed", "failed", "pending", "pending"]
    assert len(pauses) == 1

    with commit():
        services.resume(campaign)

    assert len(fake_graph.calls_to("send_message")) == 4  # two refused, then the two untried
    assert Message.objects.filter(source="campaign").count() == 4
    assert [r.status for r in recipients(campaign)] == ["failed", "failed", "sent", "sent"]
    assert reload(campaign).status == Status.COMPLETED


def test_a_payment_error_at_send_pauses(started, commit, fake_graph):
    campaign = started(4)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    fake_graph.fail("send_message", PaymentRequiredError("Payment", code=131042))

    with commit():
        dispatch_message.apply(args=[str(first.message_id)])

    campaign = reload(campaign)
    assert (campaign.status, campaign.last_error_code) == (Status.PAUSED, "131042")


@pytest.mark.parametrize(
    "error",
    [
        PhoneRegistrationError("Not registered", http_status=400, code=133010),
        GraphAPIError("Registration error", http_status=400, code=131045),
        GraphAPIError("Display name not approved", http_status=400, code=131037),
    ],
    ids=["133010", "131045", "131037"],
)
def test_a_number_error_at_send_pauses_and_resume_sends_only_the_untried(
    started, commit, fake_graph, pauses, error
):
    code = str(error.code)
    campaign = started(4)
    queued = recipients(campaign, RecipientStatus.QUEUED)
    fake_graph.fail("send_message", error, times=len(queued))

    for recipient in queued:
        with commit():
            dispatch_message.apply(args=[str(recipient.message_id)], throw=False)

    campaign = reload(campaign)
    assert campaign.status == Status.PAUSED
    assert campaign.last_error_code == code
    assert f"error {code}" in campaign.last_error
    assert campaign.last_error.endswith("Then resume the campaign.")
    assert len(fake_graph.calls_to("send_message")) == 2  # not retried
    assert [r.status for r in recipients(campaign)] == ["failed", "failed", "pending", "pending"]
    assert len(pauses) == 1

    with commit():
        services.resume(campaign)

    assert len(fake_graph.calls_to("send_message")) == 4  # two refused, then the two untried
    assert [r.status for r in recipients(campaign)] == ["failed", "failed", "sent", "sent"]
    assert reload(campaign).status == Status.COMPLETED


@pytest.fixture
def retry_later(monkeypatch):
    """A retry of ``inbox.dispatch_message`` only ends the attempt (the message goes back to the
    queue) instead of running the next one inside it, as eager Celery would; the test runs each
    attempt itself with ``retries=n``."""
    monkeypatch.setattr(dispatch_message, "retry", lambda *args, **kwargs: Retry())

    def attempt(message_id, number: int) -> None:
        dispatch_message.apply(args=[str(message_id)], retries=number, throw=False)

    return attempt


def test_maintenance_on_a_server_error_is_retried_and_pauses_on_the_last_failure(
    started, commit, fake_graph, pauses, retry_later
):
    """Meta's 131057 with HTTP 5xx is a TransientError (the 5xx rule): retried, then final."""
    campaign = started(4)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    attempts = MAX_SEND_RETRIES + 1
    fake_graph.fail(
        "send_message", TransientError("Maintenance", http_status=500, code=131057), times=attempts
    )

    for number in range(attempts):
        with commit():
            retry_later(first.message_id, number)
        assert len(fake_graph.calls_to("send_message")) == number + 1
        if number < MAX_SEND_RETRIES:  # retried: nothing failed or paused yet
            assert reload(first).status == RecipientStatus.QUEUED
            assert reload(campaign).status == Status.RUNNING
            assert pauses == []

    assert reload(first).status == RecipientStatus.FAILED
    assert reload(first).error_code == "131057"
    campaign = reload(campaign)
    assert (campaign.status, campaign.last_error_code) == (Status.PAUSED, "131057")
    assert "maintenance" in campaign.last_error
    assert len(recipients(campaign, RecipientStatus.PENDING)) == 2
    assert len(pauses) == 1


def test_maintenance_at_send_pauses_before_the_next_batches_are_queued(
    started, commit, fake_graph, pauses
):
    """131057 with HTTP 4xx is final at once: the first failure pauses, so later batches stay
    pending instead of being queued (and failing) while a retry waits."""
    campaign = started(6)
    queued = recipients(campaign, RecipientStatus.QUEUED)
    fake_graph.fail(
        "send_message", GraphAPIError("Maintenance", http_status=400, code=131057), times=6
    )

    with commit():
        dispatch_message.apply(args=[str(queued[0].message_id)])

    campaign = reload(campaign)
    assert (campaign.status, campaign.last_error_code) == (Status.PAUSED, "131057")
    assert len(fake_graph.calls_to("send_message")) == 1  # not retried
    # The next batches send nothing while the campaign is paused.
    assert tasks.send_batch.apply(args=[str(campaign.pk)]).get() == 0
    assert tasks.send_batch.apply(args=[str(campaign.pk)]).get() == 0
    assert len(recipients(campaign, RecipientStatus.PENDING)) == 4
    with commit():
        dispatch_message.apply(args=[str(queued[1].message_id)])  # already in flight
    assert len(recipients(campaign, RecipientStatus.PENDING)) == 4
    assert len(pauses) == 1


def test_maintenance_that_ends_during_the_retries_does_not_pause(
    started, commit, fake_graph, pauses, retry_later
):
    campaign = started(4)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    fake_graph.fail("send_message", TransientError("Maintenance", code=131057), times=2)

    for number in range(3):
        with commit():
            retry_later(first.message_id, number)

    assert len(fake_graph.calls_to("send_message")) == 3
    assert reload(first).status == RecipientStatus.SENT
    assert reload(campaign).status == Status.RUNNING
    assert pauses == []


# --- Other campaigns -------------------------------------------------------------------------


@pytest.fixture
def second_campaign(number, template, tag, make_contact):
    """``second_campaign(phone_number, template)`` -> another running campaign with pending."""

    def make(phone_number=number, campaign_template=template, **launch):
        make_contact()
        campaign = CampaignFactory(
            phone_number=phone_number, template=campaign_template, audience=tag_audience(tag)
        )
        services.launch(campaign, actor=None, **launch)
        return reload(campaign)

    return make


def test_other_running_campaigns_on_the_number_stop_too(started, second_campaign, deliver, number):
    campaign = started(4)
    other = second_campaign()
    sibling_number = PhoneNumberFactory(waba=number.waba)
    sibling = second_campaign(
        sibling_number,
        MessageTemplateFactory(waba=number.waba, status=MessageTemplate.Status.APPROVED),
    )
    scheduled = second_campaign(scheduled_at=timezone.now() + timedelta(days=1))
    first, _ = recipients(campaign, RecipientStatus.QUEUED)

    deliver(delivery(first, "failed", error_code="131048"))

    assert reload(campaign).status == Status.PAUSED
    assert reload(other).status == Status.PAUSED
    assert reload(other).last_error_code == "131048"
    assert reload(sibling).status == Status.RUNNING  # another number: 131048 is per number
    assert reload(scheduled).status == Status.SCHEDULED  # stops at its own first failure


def test_an_account_restriction_stops_every_number_of_the_account(
    started, second_campaign, deliver, number, other_workspace
):
    campaign = started(4)
    sibling_number = PhoneNumberFactory(waba=number.waba)
    sibling = second_campaign(
        sibling_number,
        MessageTemplateFactory(waba=number.waba, status=MessageTemplate.Status.APPROVED),
    )
    elsewhere = CampaignFactory(
        phone_number=PhoneNumberFactory(waba__workspace=other_workspace), status=Status.RUNNING
    )
    first, _ = recipients(campaign, RecipientStatus.QUEUED)

    deliver(delivery(first, "failed", error_code="131031"))

    assert reload(campaign).status == Status.PAUSED
    assert reload(sibling).status == Status.PAUSED
    assert reload(elsewhere).status == Status.RUNNING


@pytest.mark.parametrize(
    ("code", "sibling_pauses"),
    [("133010", False), ("131045", False), ("131037", False), ("131057", True)],
)
def test_new_codes_stop_their_number_or_account_only(
    started, second_campaign, deliver, number, other_workspace, code, sibling_pauses
):
    campaign = started(4)
    other = second_campaign()
    sibling = second_campaign(
        PhoneNumberFactory(waba=number.waba),
        MessageTemplateFactory(waba=number.waba, status=MessageTemplate.Status.APPROVED),
    )
    elsewhere = CampaignFactory(
        phone_number=PhoneNumberFactory(waba__workspace=other_workspace), status=Status.RUNNING
    )
    first, _ = recipients(campaign, RecipientStatus.QUEUED)

    deliver(delivery(first, "failed", error_code=code))

    assert reload(campaign).status == Status.PAUSED
    assert reload(other).status == Status.PAUSED  # same number
    assert reload(other).last_error_code == code
    expected = Status.PAUSED if sibling_pauses else Status.RUNNING
    assert reload(sibling).status == expected  # another number of the same account
    assert reload(elsewhere).status == Status.RUNNING
    assert reload(elsewhere).last_error_code == ""


def test_a_failure_from_before_another_campaign_started_does_not_stop_it(
    started, second_campaign, deliver
):
    campaign = started(4)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    Campaign.objects.filter(pk=campaign.pk).update(
        started_at=timezone.now() - timedelta(minutes=10)
    )
    sent_at = timezone.now() - timedelta(minutes=5)
    other = second_campaign()

    deliver(
        delivery(first, "failed", error_code="131048", at=sent_at),
    )

    assert reload(campaign).status == Status.PAUSED
    assert reload(other).status == Status.RUNNING


# --- API -------------------------------------------------------------------------------------


def test_the_api_shows_the_code(started, deliver, auth_client):
    campaign = started(4)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    deliver(delivery(first, "failed", error_code="131064"))

    body = auth_client().get(f"/api/v1/campaigns/{campaign.pk}/").json()

    assert body["status"] == "paused"
    assert body["last_error_code"] == "131064"
    assert "error 131064" in body["last_error"]


def test_a_whole_second_webhook_time_just_before_the_resume_still_pauses(started, deliver, pauses):
    campaign = started(6)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    deliver(delivery(first, "failed", error_code="131048"))
    services.resume(reload(campaign))
    resumed_at = reload(campaign).resumed_at
    tasks.send_batch.apply(args=[str(campaign.pk)])
    third, _ = recipients(campaign, RecipientStatus.QUEUED)[-2:]
    deliver(delivery(third, "sent"))  # sent after the resume

    # Meta's failed status carries whole seconds, so it can read just before the resume.
    deliver(delivery(third, "failed", error_code="131048", at=resumed_at - timedelta(seconds=0.5)))

    assert reload(campaign).status == Status.PAUSED
    assert len(pauses) == 2


# --- The pause task --------------------------------------------------------------------------


def test_the_pause_task_retries_on_a_database_error(started, monkeypatch):
    from django.db import OperationalError

    campaign = started(4)
    original = services.pause_for_restriction
    calls = []

    def flaky(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise OperationalError("could not serialize access")
        return original(*args, **kwargs)

    monkeypatch.setattr(services, "pause_for_restriction", flaky)

    tasks.pause_for_restriction.apply(
        args=[str(campaign.pk), "131048", timezone.now().isoformat()], throw=False
    )

    assert len(calls) == 2
    assert reload(campaign).status == Status.PAUSED


def test_the_pause_task_ignores_bad_input(started):
    campaign = started(4)

    assert tasks.pause_for_restriction.apply(args=[str(campaign.pk), "131026", "now"]).get() == 0
    assert reload(campaign).status == Status.RUNNING


def test_only_the_failed_campaign_gets_the_nothing_left_note(launched, second_campaign, deliver):
    campaign, _ = launched(2)
    tasks.send_batch.apply(args=[str(campaign.pk)])
    other = second_campaign()
    tasks.send_batch.apply(args=[str(other.pk)])  # everything queued, nothing pending
    first, _ = recipients(campaign)

    deliver(delivery(first, "failed", error_code="131048"))

    assert reload(campaign).last_error_code == "131048"
    assert (reload(other).last_error, reload(other).last_error_code) == ("", "")
    assert reload(other).status == Status.RUNNING


# --- A number Meta no longer has as registered ------------------------------------------------


def test_an_unregistered_number_pauses_shows_retry_and_resume_waits_for_registration(
    started, commit, deliver, fake_graph, pauses, number
):
    """133010 at send: the campaign pauses once, the whatsapp app checks the number with Meta and
    marks it failed (so the WhatsApp page offers Retry registration), and resume is refused with
    the existing not-registered error until the seller's Retry registration succeeds. Then the
    campaign resumes and sends only the customers not tried yet."""
    # Last read from Meta on the Cloud API; Meta's data now says otherwise.
    PhoneNumber.objects.filter(pk=number.pk).update(platform_type="CLOUD_API")
    fake_graph.add_phone_number(
        number.waba.waba_id, number.phone_number_id, platform_type="NOT_APPLICABLE"
    )
    campaign = started(4)
    queued = recipients(campaign, RecipientStatus.QUEUED)
    fake_graph.fail("send_message", PhoneRegistrationError("Not registered", code=133010))

    for recipient in queued:
        with commit():
            dispatch_message.apply(args=[str(recipient.message_id)], throw=False)

    campaign = reload(campaign)
    assert (campaign.status, campaign.last_error_code) == (Status.PAUSED, "133010")
    assert "Retry registration" in campaign.last_error
    assert len(pauses) == 1
    # The second message stopped at UpChatz's own check, before Meta: no second pause or notice.
    assert len(fake_graph.calls_to("send_message")) == 1
    codes = [r.error_code for r in recipients(campaign)][:2]
    assert codes == ["133010", "phone_number_not_registered"]
    number.refresh_from_db()
    assert number.registration_status == PhoneNumber.RegistrationStatus.FAILED
    assert number.last_error_code == 133010
    assert fake_graph.calls_to("register_phone") == []
    assert len(fake_graph.calls_to("get_phone_number")) == 1
    assert [r.status for r in recipients(campaign)] == ["failed", "failed", "pending", "pending"]

    with pytest.raises(sending.PhoneNumberNotRegistered) as refused:
        services.resume(campaign)
    assert "An admin can register it again on the WhatsApp page" in str(refused.value.detail)
    assert reload(campaign).status == Status.PAUSED
    before_retry = timezone.now()

    # The seller presses Retry registration: one register call, and Meta accepts it.
    with commit():
        whatsapp_services.retry_registration(PhoneNumber.objects.get(pk=number.pk))
    number.refresh_from_db()
    assert number.registration_status == PhoneNumber.RegistrationStatus.REGISTERED
    assert len(fake_graph.calls_to("register_phone")) == 1
    assert len(number.registration_attempts) == 1

    # A late failed status for a message sent before the registration changes nothing, even with
    # no recent check of the number and Meta's data not updated yet.
    cache.clear()
    reads = len(fake_graph.calls_to("get_phone_number"))
    deliver(delivery(queued[0], "failed", error_code="133010", at=before_retry))
    number.refresh_from_db()
    assert number.registration_status == PhoneNumber.RegistrationStatus.REGISTERED
    assert len(fake_graph.calls_to("get_phone_number")) == reads
    fake_graph.phone_numbers[number.phone_number_id]["platform_type"] = "CLOUD_API"

    with commit():
        services.resume(reload(campaign))

    assert [r.status for r in recipients(campaign)] == ["failed", "failed", "sent", "sent"]
    assert len(fake_graph.calls_to("send_message")) == 3  # only the two untried
    assert reload(campaign).status == Status.COMPLETED


def test_a_campaign_that_cannot_be_resumed_gets_a_note_without_resume(launched, deliver):
    campaign, _ = launched(2)
    tasks.send_batch.apply(args=[str(campaign.pk)])
    first, second = recipients(campaign)
    deliver(delivery(second, "delivered"))

    deliver(delivery(first, "failed", error_code="131057"))

    campaign = reload(campaign)
    assert campaign.status == Status.COMPLETED
    assert campaign.last_error_code == "131057"
    assert "resume" not in campaign.last_error.lower()
    assert "Wait a while before you send to these customers again." in campaign.last_error


@pytest.mark.parametrize("code", sorted(services.RESTRICTION_PAUSES))
def test_no_note_asks_to_resume(code):
    """Notes go on campaigns with nothing left to send, which can't be resumed."""
    rule = services.RESTRICTION_PAUSES[code]
    assert "resume" not in rule.note.lower()
    assert rule.pause_reason.endswith("Then resume the campaign.")


@pytest.mark.parametrize("where", ["in_flight", "next_batch"])
def test_a_number_already_marked_failed_keeps_the_retry_registration_advice(
    started, commit, fake_graph, pauses, number, where
):
    """The check may mark the number before the 133010 pause runs: then a message in flight fails
    at UpChatz's own check, or the next batch stops there, with the same advice."""
    campaign = started(4)
    first, _ = recipients(campaign, RecipientStatus.QUEUED)
    PhoneNumber.objects.filter(pk=number.pk).update(
        registration_status=PhoneNumber.RegistrationStatus.FAILED, last_error_code=133010
    )

    if where == "in_flight":
        with commit():
            dispatch_message.apply(args=[str(first.message_id)])
        assert reload(first).error_code == "phone_number_not_registered"
    else:
        tasks.send_batch.apply(args=[str(campaign.pk)])

    campaign = reload(campaign)
    assert campaign.status == Status.PAUSED
    assert campaign.last_error == services.NOT_REGISTERED_PAUSED
    assert "Retry registration" in campaign.last_error
    assert "contact UpChatz support" in campaign.last_error
    assert fake_graph.calls_to("send_message") == []
    assert len(pauses) == 1
