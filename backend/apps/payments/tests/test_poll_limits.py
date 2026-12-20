"""The poll task ends in time: the soft time limit gets through and a run is bounded."""

from datetime import timedelta

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from apps.payments import services, tasks
from apps.payments.models import PaymentLink
from apps.payments.schedules import BEAT_SCHEDULE
from common.events import payment_link_paid

pytestmark = pytest.mark.django_db


@pytest.fixture
def due_links(make_link):
    """Three due links, the oldest first, and a moment at which all are due."""
    links = [make_link(reference_id=f"SS-{n}-1") for n in range(3)]
    for n, link in enumerate(links):
        PaymentLink.objects.filter(pk=link.pk).update(
            next_poll_at=link.created_at + timedelta(seconds=n)
        )
    return links, links[0].created_at + timedelta(seconds=10)


def still_due(links, now) -> list[bool]:
    return [
        PaymentLink.objects.filter(pk=link.pk, poll_count=0, next_poll_at__lte=now).exists()
        for link in links
    ]


def test_the_soft_time_limit_ends_the_run_and_leaves_the_rest_due(due_links, fake_payments):
    links, now = due_links
    fake_payments.fail_next("fetch_link", SoftTimeLimitExceeded())

    with pytest.raises(SoftTimeLimitExceeded):
        services.poll_due_links(now=now)

    assert fake_payments.calls_to("fetch_link") == [links[0].provider_link_id]
    assert still_due(links, now) == [False, True, True]


def test_the_soft_time_limit_in_a_final_close_ends_the_run(due_links, fake_payments, monkeypatch):
    links, now = due_links
    last = len(services.POLL_OFFSETS_MINUTES) + services.MAX_FINAL_POLL_RETRIES
    PaymentLink.objects.filter(pk=links[0].pk).update(poll_count=last)
    fake_payments.fail_next("fetch_link")

    def out_of_time(*args, **kwargs):
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(services, "_close_locally", out_of_time)

    with pytest.raises(SoftTimeLimitExceeded):
        services.poll_due_links(now=now)


def test_the_soft_time_limit_in_a_receiver_ends_the_run(
    due_links, fake_payments, django_capture_on_commit_callbacks
):
    links, _now = due_links
    fake_payments.mark_paid(links[0].provider_link_id)

    def receiver(sender, event, **kwargs):
        raise SoftTimeLimitExceeded()

    payment_link_paid.connect(receiver, weak=False)
    try:
        # send_robust() catches what receivers raise, so it must be raised again.
        with (
            pytest.raises(SoftTimeLimitExceeded),
            django_capture_on_commit_callbacks(execute=True),
        ):
            services.refresh_payment_link(links[0])
    finally:
        payment_link_paid.disconnect(receiver)

    links[0].refresh_from_db()
    assert links[0].status == PaymentLink.Status.PAID
    assert links[0].next_poll_at is not None  # sent again later


def test_a_run_stops_after_a_minute_and_the_next_one_goes_on(due_links, fake_payments, monkeypatch):
    links, now = due_links
    clock = [1000.0]
    fetch_link = fake_payments.fetch_link

    def slow(provider_link_id):
        clock[0] += 35
        return fetch_link(provider_link_id)

    monkeypatch.setattr(services, "monotonic", lambda: clock[0])
    monkeypatch.setattr(fake_payments, "fetch_link", slow)

    assert services.poll_due_links(now=now) == 2
    assert still_due(links, now) == [False, False, True]

    assert services.poll_due_links(now=now) == 1
    assert fake_payments.calls_to("fetch_link") == [link.provider_link_id for link in links]


def test_a_link_is_polled_once_per_run(make_link, fake_payments):
    """A late run schedules the next poll in the past; that one is for the next run."""
    link = make_link()

    assert services.poll_due_links(now=link.created_at + timedelta(minutes=5)) == 1

    assert len(fake_payments.calls_to("fetch_link")) == 1


def test_a_waiting_run_expires_before_the_next_one():
    from django_celery_beat.schedulers import ModelEntry

    from config.celery import app

    entry = BEAT_SCHEDULE["payments.poll_open_links"]
    assert entry["task"] == tasks.poll_open_links.name
    stored = ModelEntry.from_entry("payments.poll_open_links", app=app, **entry)
    assert 0 < stored.options["expires"] < 60
