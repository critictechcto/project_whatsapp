"""``PaymentLinkPaid`` is sent again until every receiver has handled it."""

import logging
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.payments import services
from apps.payments.models import PaymentLink
from common.events import payment_link_paid

pytestmark = pytest.mark.django_db


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def broken_receiver():
    """A receiver that fails ``times`` times; counts its calls."""
    state = {"fail": 0, "calls": 0}

    def receiver(sender, event, **kwargs):
        state["calls"] += 1
        if state["fail"] > 0:
            state["fail"] -= 1
            raise RuntimeError("lost database connection")

    payment_link_paid.connect(receiver, weak=False)
    yield state
    payment_link_paid.disconnect(receiver)


@pytest.fixture
def paid(make_link, fake_payments):
    link = make_link()
    fake_payments.mark_paid(link.provider_link_id, payment_id="pay_1")
    return link


def test_a_handled_event_is_not_sent_again(paid, fake_payments, payment_events, commit):
    with commit():
        services.refresh_payment_link(paid)

    paid.refresh_from_db()
    assert (paid.status, paid.next_poll_at) == (PaymentLink.Status.PAID, None)
    assert services.poll_due_links(now=timezone.now() + timedelta(days=3)) == 0
    assert len(payment_events) == 1


def test_a_failed_event_is_sent_again_without_asking_the_gateway(
    paid, fake_payments, payment_events, broken_receiver, commit
):
    broken_receiver["fail"] = 1
    with commit():
        services.refresh_payment_link(paid)
    fetched = len(fake_payments.calls_to("fetch_link"))
    now = timezone.now()

    with commit():
        assert services.poll_due_links(now=now) == 0  # not due yet
        assert services.poll_due_links(now=now + timedelta(minutes=2)) == 1
        assert services.poll_due_links(now=now + timedelta(days=3)) == 0

    first, second = payment_events
    assert first == second
    assert second.provider_payment_id == "pay_1"
    paid.refresh_from_db()
    assert (paid.status, paid.next_poll_at) == (PaymentLink.Status.PAID, None)
    assert len(fake_payments.calls_to("fetch_link")) == fetched


def test_an_event_lost_with_its_process_is_sent(paid, payment_events):
    # The commit hooks never run: the process died right after the commit.
    services.refresh_payment_link(paid)
    assert payment_events == []

    assert services.poll_due_links(now=timezone.now() + timedelta(minutes=3)) == 1

    assert [event.payment_link_id for event in payment_events] == [paid.pk]


def test_the_retries_end(paid, broken_receiver, commit, caplog):
    broken_receiver["fail"] = 1000
    with commit():
        services.refresh_payment_link(paid)
    now = timezone.now()

    with caplog.at_level(logging.ERROR, logger="apps.payments.services"):
        for hour in range(1, 24 * 7):
            services.poll_due_links(now=now + timedelta(hours=hour))

    assert broken_receiver["calls"] == 1 + len(services.PAID_EVENT_RETRIES)
    paid.refresh_from_db()
    assert (paid.status, paid.next_poll_at) == (PaymentLink.Status.PAID, None)
    assert "giving up" in caplog.text
