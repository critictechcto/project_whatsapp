"""Links closed here that the buyer pays anyway, and links the gateway never settles."""

from datetime import timedelta

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from apps.payments import services
from apps.payments.exceptions import PaymentProviderError
from apps.payments.factories import PaymentAccountFactory
from apps.payments.models import PaymentLink
from common.events import PaymentLinkCancelled, PaymentLinkExpired, PaymentLinkPaid

pytestmark = pytest.mark.django_db

Status = PaymentLink.Status


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def closed_link(make_link):
    """A link closed here while the gateway still shows it open."""

    def make(status=Status.EXPIRED):
        link = make_link()
        PaymentLink.objects.filter(pk=link.pk).update(
            status=status,
            cancelled_at=timezone.now() if status == Status.CANCELLED else None,
            next_poll_at=None,
        )
        link.refresh_from_db()
        return link

    return make


def by_webhook(client, account, fake_payments, link, event_id="evt_1"):
    headers, body = fake_payments.webhook(link.provider_link_id, event_id=event_id)
    url = reverse("payments_webhooks:merchant-webhook", args=[account.webhook_token])
    return client.post(url, body, content_type="application/json", headers=headers)


def by_return_page(client, account, fake_payments, link):
    return client.get(reverse("payments_return:link-return", args=[link.pk]))


def poll_at(commit, now) -> int:
    with commit():
        return services.poll_due_links(now=now)


# --- A closed link that is paid -----------------------------------------------------------------


@pytest.mark.parametrize("status", [Status.EXPIRED, Status.CANCELLED])
@pytest.mark.parametrize(
    "reports", [(by_webhook, by_return_page), (by_return_page, by_webhook)], ids=["hook", "page"]
)
def test_a_closed_link_paid_later_is_recorded_once(
    client, closed_link, account, fake_payments, payment_events, commit, status, reports
):
    link = closed_link(status)
    fake_payments.mark_paid(link.provider_link_id, payment_id="pay_late")

    for report in (*reports, *reports):
        with commit():
            assert report(client, account, fake_payments, link).status_code == 200

    link.refresh_from_db()
    assert link.status == Status.PAID
    assert link.paid_at is not None
    assert link.provider_payment_id == "pay_late"
    assert link.cancelled_at is None
    assert link.next_poll_at is None
    [event] = payment_events
    assert isinstance(event, PaymentLinkPaid)
    assert event.amount_paise == link.amount_paise


@pytest.mark.parametrize("paid", [{"amount_paise": 100}, {"currency": "USD"}])
def test_a_closed_link_paid_with_a_mismatch_stays_closed(
    closed_link, fake_payments, payment_events, commit, paid
):
    link = closed_link()
    fake_payments.mark_paid(link.provider_link_id, **paid)

    with commit():
        result = services.refresh_payment_link(link)

    assert result.status == Status.EXPIRED
    assert "not confirmed" in result.last_error
    assert payment_events == []


@pytest.mark.parametrize("status", [Status.EXPIRED, Status.CANCELLED])
@pytest.mark.parametrize("reported", ["created", "partially_paid", "expired", "cancelled"])
def test_a_closed_link_becomes_nothing_but_paid(
    closed_link, fake_payments, payment_events, commit, status, reported
):
    link = closed_link(status)
    fake_payments.set_state(link.provider_link_id, status=reported, amount_paid_paise=100)

    with commit():
        services.refresh_payment_link(link)

    link.refresh_from_db()
    assert link.status == status
    assert link.next_poll_at is None
    assert payment_events == []


@pytest.mark.parametrize("final", [Status.PAID, Status.FAILED])
@pytest.mark.parametrize("reported", ["created", "paid", "expired", "cancelled"])
def test_paid_and_failed_are_final(
    closed_link, fake_payments, payment_events, commit, final, reported
):
    link = closed_link(final)
    fake_payments.mark_paid(link.provider_link_id)
    state = fake_payments.set_state(link.provider_link_id, status=reported)

    with commit():
        services.apply_link_state(link, state)

    link.refresh_from_db()
    assert link.status == final
    assert payment_events == []


# --- Later checks of links the gateway didn't confirm closed -------------------------------------


def test_a_link_expired_without_the_gateway_is_checked_again_and_found_paid(
    make_link, fake_payments, payment_events, commit, time_machine
):
    link = make_link()
    fake_payments.fail_next("cancel_link")
    time_machine.move_to(link.expires_at + timedelta(minutes=2))
    poll_at(commit, timezone.now())
    link.refresh_from_db()
    assert link.status == Status.EXPIRED
    assert link.next_poll_at == link.expires_at + timedelta(minutes=10)

    fake_payments.mark_paid(link.provider_link_id)
    time_machine.move_to(link.next_poll_at)
    assert poll_at(commit, timezone.now()) == 1

    link.refresh_from_db()
    assert link.status == Status.PAID
    assert link.next_poll_at is None
    assert [type(event) for event in payment_events] == [PaymentLinkExpired, PaymentLinkPaid]


def test_later_checks_stop_the_link_on_the_gateway_and_end(
    make_link, fake_payments, payment_events, commit, time_machine
):
    link = make_link()
    fake_payments.fail_next("cancel_link")
    time_machine.move_to(link.expires_at + timedelta(minutes=2))
    poll_at(commit, timezone.now())
    assert fake_payments.links[link.provider_link_id].status == "created"

    time_machine.move_to(link.expires_at + timedelta(minutes=11))
    poll_at(commit, timezone.now())

    link.refresh_from_db()
    assert fake_payments.links[link.provider_link_id].status == "cancelled"
    assert (link.status, link.next_poll_at) == (Status.EXPIRED, None)
    assert [type(event) for event in payment_events] == [PaymentLinkExpired]


def test_later_checks_are_bounded_when_the_gateway_stays_down(
    make_link, fake_payments, payment_events, commit, time_machine, monkeypatch
):
    link = make_link()
    attempts = []

    def unreachable(provider_link_id):
        attempts.append(provider_link_id)
        raise PaymentProviderError("Down.", provider="fake", status_code=503, retryable=True)

    monkeypatch.setattr(fake_payments, "fetch_link", unreachable)
    time_machine.move_to(link.expires_at)
    closed_at = None

    for _ in range(3 * 24 * 12):  # three days, every five minutes
        time_machine.shift(timedelta(minutes=5))
        poll_at(commit, timezone.now())
        link.refresh_from_db()
        if closed_at is None and link.status == Status.EXPIRED:
            closed_at, open_attempts = timezone.now(), len(attempts)

    assert closed_at is not None
    assert closed_at <= link.expires_at + timedelta(hours=1, minutes=30)
    assert len(attempts) - open_attempts <= len(services.RECHECK_OFFSETS)
    assert link.next_poll_at is None
    assert [type(event) for event in payment_events] == [PaymentLinkExpired]


def test_a_link_closed_by_the_gateway_is_not_checked_again(make_link, fake_payments, commit):
    link = make_link()

    with commit():
        result = services.cancel_payment_link(link)

    assert (result.status, result.next_poll_at) == (Status.CANCELLED, None)


def test_a_link_cancelled_without_an_account_is_checked_after_reconnecting(
    make_link, account, workspace, fake_payments, payment_events, commit, time_machine
):
    link = make_link()
    account.delete()
    with commit():
        link = services.cancel_payment_link(link)
    assert link.status == Status.CANCELLED
    assert link.next_poll_at == link.expires_at + timedelta(minutes=10)

    PaymentAccountFactory(workspace=workspace)
    fake_payments.mark_paid(link.provider_link_id)
    time_machine.move_to(link.next_poll_at)
    poll_at(commit, timezone.now())

    link.refresh_from_db()
    assert link.status == Status.PAID
    assert [type(event) for event in payment_events] == [PaymentLinkCancelled, PaymentLinkPaid]


# --- An open link always closes -----------------------------------------------------------------


def test_a_poll_that_keeps_crashing_closes_the_link(
    make_link, fake_payments, payment_events, commit, time_machine, monkeypatch
):
    link = make_link()

    def crash(provider_link_id):
        raise RuntimeError("unexpected response")

    monkeypatch.setattr(fake_payments, "fetch_link", crash)
    deadline = link.expires_at + timedelta(minutes=45)
    time_machine.move_to(link.created_at)
    while timezone.now() < deadline:
        time_machine.shift(timedelta(minutes=1))
        poll_at(commit, timezone.now())

    link.refresh_from_db()
    assert link.status == Status.EXPIRED
    assert [type(event) for event in payment_events] == [PaymentLinkExpired]


def test_a_link_paid_with_the_wrong_amount_closes_in_the_end(
    make_link, fake_payments, payment_events, commit, time_machine
):
    link = make_link()
    fake_payments.mark_paid(link.provider_link_id, amount_paise=100)
    deadline = link.expires_at + timedelta(minutes=45)
    time_machine.move_to(link.created_at)
    while timezone.now() < deadline:
        time_machine.shift(timedelta(minutes=1))
        poll_at(commit, timezone.now())

    link.refresh_from_db()
    assert link.status == Status.EXPIRED
    assert "not confirmed" in link.last_error
    assert [type(event) for event in payment_events] == [PaymentLinkExpired]


@pytest.mark.django_db(transaction=True)
def test_the_gateway_is_never_called_inside_a_transaction(
    client, make_link, account, fake_payments, time_machine, monkeypatch
):
    link = make_link()
    record, seen = fake_payments._record, []

    def checked(method, arg=""):
        seen.append((method, connection.in_atomic_block))
        return record(method, arg)

    monkeypatch.setattr(fake_payments, "_record", checked)
    time_machine.move_to(link.expires_at + timedelta(minutes=2))
    fake_payments.fail_next("cancel_link")
    services.poll_due_links()  # closes it here only
    time_machine.move_to(link.expires_at + timedelta(minutes=10))
    services.poll_due_links()  # checks again and cancels it there
    fake_payments.mark_paid(link.provider_link_id)
    by_return_page(client, account, fake_payments, link)

    link.refresh_from_db()
    assert link.status == Status.PAID
    assert [method for method, _ in seen] == [
        "fetch_link",
        "cancel_link",
        "fetch_link",
        "cancel_link",
        "fetch_link",
    ]
    assert not any(in_transaction for _, in_transaction in seen)
