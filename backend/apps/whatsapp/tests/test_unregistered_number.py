"""A failed message with 133010 or 131045 marks its number failed, but only after Meta confirms."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.contacts.factories import ContactFactory
from apps.contacts.models import Contact
from apps.inbox import sending
from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.inbox.models import Message
from apps.inbox.tasks import dispatch_message
from apps.whatsapp import services, tasks
from apps.whatsapp.client.errors import (
    InvalidParameterError,
    PhoneRegistrationError,
    TransientError,
)
from apps.whatsapp.factories import PhoneNumberFactory
from apps.whatsapp.models import PhoneNumber, WhatsAppBusinessAccount
from common import events

pytestmark = pytest.mark.django_db

Registration = PhoneNumber.RegistrationStatus


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def phone(workspace, fake_graph):
    """A registered number that Meta no longer has on the Cloud API."""
    number = PhoneNumberFactory(workspace=workspace, waba__workspace=workspace)
    fake_graph.add_phone_number(
        number.waba.waba_id, number.phone_number_id, platform_type="NOT_APPLICABLE"
    )
    return number


def failed_message(phone, *, sent_at=None):
    conversation = ConversationFactory(workspace=phone.workspace, phone_number=phone)
    return MessageFactory(
        conversation=conversation, status=Message.Status.FAILED, sent_at=sent_at, wamid=None
    )


def failure(message, code, *, status="failed", workspace_id=None, at=None):
    return events.MessageDeliveryUpdated(
        workspace_id=workspace_id or message.workspace_id,
        message_id=message.pk,
        conversation_id=message.conversation_id,
        source="inbox",
        source_ref="",
        status=status,
        error_code=code,
        occurred_at=at or timezone.now(),
    )


@pytest.fixture
def report(django_capture_on_commit_callbacks):
    """Emits the event and runs what it queues on commit (the registration check)."""

    def _report(event) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            assert not events.emit(events.message_delivery_updated, event)

    return _report


def reload(phone):
    phone.refresh_from_db()
    return phone


@pytest.mark.parametrize("code", ["133010", "131045"])
def test_meta_confirms_and_the_number_is_marked_failed(phone, report, fake_graph, code):
    attempts = list(phone.registration_attempts or [])

    report(failure(failed_message(phone), code))

    phone = reload(phone)
    assert phone.registration_status == Registration.FAILED
    assert phone.last_error_code == int(code)
    assert "Retry registration" in phone.last_error
    assert len(fake_graph.calls_to("get_phone_number")) == 1
    # Nothing is registered by itself, and no registration attempt is used.
    assert fake_graph.calls_to("register_phone") == []
    assert list(phone.registration_attempts or []) == attempts


def test_a_late_webhook_marks_the_number_from_our_send_time(phone, report):
    message = failed_message(phone, sent_at=timezone.now() - timedelta(minutes=5))

    report(failure(message, "133010", at=timezone.now()))

    assert reload(phone).registration_status == Registration.FAILED


@pytest.mark.parametrize("platform", ["NOT_APPLICABLE", "not_applicable", "ON_PREMISE"])
def test_each_documented_platform_other_than_the_cloud_api_confirms(
    phone, report, fake_graph, platform
):
    fake_graph.phone_numbers[phone.phone_number_id]["platform_type"] = platform

    report(failure(failed_message(phone), "133010"))

    assert reload(phone).registration_status == Registration.FAILED


@pytest.mark.parametrize("platform", ["CLOUD_API", "cloud_api", "", None, "SOMETHING_NEW", 7])
def test_nothing_changes_unless_meta_names_another_platform(phone, report, fake_graph, platform):
    fake_graph.phone_numbers[phone.phone_number_id]["platform_type"] = platform

    report(failure(failed_message(phone), "133010"))

    phone = reload(phone)
    assert phone.registration_status == Registration.REGISTERED
    assert phone.last_error_code is None


def test_nothing_changes_when_meta_leaves_out_the_platform(phone, report, fake_graph):
    del fake_graph.phone_numbers[phone.phone_number_id]["platform_type"]

    report(failure(failed_message(phone), "133010"))

    assert reload(phone).registration_status == Registration.REGISTERED


def test_an_error_from_meta_leaves_the_number_as_it_is(phone, report, fake_graph):
    fake_graph.fail("get_phone_number", InvalidParameterError("No such number", code=100))

    report(failure(failed_message(phone), "133010"))

    assert reload(phone).registration_status == Registration.REGISTERED


def test_a_temporary_error_from_meta_is_retried(phone, fake_graph):
    fake_graph.fail("get_phone_number", TransientError("Try later", code=2))

    tasks.check_number_registration.apply(
        args=[str(phone.pk), "133010", timezone.now().isoformat()], throw=False
    )

    assert len(fake_graph.calls_to("get_phone_number")) == 2
    assert reload(phone).registration_status == Registration.FAILED


def test_many_failures_make_one_change_and_one_check(phone, report, fake_graph):
    for _ in range(3):
        report(failure(failed_message(phone), "133010"))
    report(failure(failed_message(phone), "131045"))

    phone = reload(phone)
    assert phone.registration_status == Registration.FAILED
    assert phone.last_error_code == 133010
    assert len(fake_graph.calls_to("get_phone_number")) == 1


def test_a_failure_from_before_the_last_registration_changes_nothing(phone, report, fake_graph):
    sent_at = timezone.now() - timedelta(minutes=10)
    registered_at = timezone.now() - timedelta(minutes=2)
    PhoneNumber.objects.filter(pk=phone.pk).update(
        registration_attempts=[registered_at.isoformat()]
    )

    # Meta's failed status for a message sent before the number was registered again.
    report(failure(failed_message(phone, sent_at=sent_at), "133010"))

    assert reload(phone).registration_status == Registration.REGISTERED
    assert fake_graph.calls_to("get_phone_number") == []


def test_a_failure_after_the_last_registration_still_counts(phone, report):
    registered_at = timezone.now() - timedelta(minutes=10)
    PhoneNumber.objects.filter(pk=phone.pk).update(
        registration_attempts=["not a date", registered_at.isoformat()]
    )

    report(failure(failed_message(phone, sent_at=timezone.now()), "133010"))

    assert reload(phone).registration_status == Registration.FAILED


@pytest.mark.parametrize(
    "fields",
    [
        {"registration_status": Registration.FAILED, "last_error_code": 133005},
        {"registration_status": Registration.PENDING},
        {"registration_status": Registration.DEREGISTERED},
        {"is_coexistence": True},
    ],
    ids=["failed", "pending", "deregistered", "coexistence"],
)
def test_numbers_not_registered_with_us_are_left_alone(phone, report, fake_graph, fields):
    PhoneNumber.objects.filter(pk=phone.pk).update(**fields)

    report(failure(failed_message(phone), "133010"))

    phone = reload(phone)
    for name, value in fields.items():
        assert getattr(phone, name) == value
    assert fake_graph.calls_to("get_phone_number") == []


def test_a_disconnected_account_is_left_alone(phone, report, fake_graph):
    WhatsAppBusinessAccount.objects.filter(pk=phone.waba_id).update(
        status=WhatsAppBusinessAccount.Status.DISCONNECTED
    )

    report(failure(failed_message(phone), "133010"))

    assert reload(phone).registration_status == Registration.REGISTERED
    assert fake_graph.calls_to("get_phone_number") == []


@pytest.mark.parametrize(
    "code",
    ["131048", "131026", "131057", "131037", "133005", "phone_number_not_registered", ""],
)
def test_other_codes_never_touch_a_healthy_number(phone, report, fake_graph, code):
    report(failure(failed_message(phone), code))

    assert reload(phone).registration_status == Registration.REGISTERED
    assert fake_graph.calls_to("get_phone_number") == []


def test_a_delivered_status_with_the_code_changes_nothing(phone, report, fake_graph):
    report(failure(failed_message(phone), "133010", status="delivered"))

    assert reload(phone).registration_status == Registration.REGISTERED
    assert fake_graph.calls_to("get_phone_number") == []


def test_only_the_number_that_sent_it_in_its_own_workspace(
    phone, report, fake_graph, other_workspace
):
    sibling = PhoneNumberFactory(waba=phone.waba)
    elsewhere = PhoneNumberFactory(workspace=other_workspace, waba__workspace=other_workspace)
    message = failed_message(phone)

    # An event naming another workspace for this message is ignored.
    report(failure(message, "133010", workspace_id=other_workspace.pk))
    assert reload(phone).registration_status == Registration.REGISTERED

    report(failure(message, "133010"))

    assert reload(phone).registration_status == Registration.FAILED
    assert reload(sibling).registration_status == Registration.REGISTERED
    assert reload(elsewhere).registration_status == Registration.REGISTERED


@pytest.mark.parametrize(
    ("phone_pk", "code", "attempted_at"),
    [
        (None, "133010", "x"),
        (None, "131048", None),
        (None, "133010", "2026-12-31T10:00:00"),  # no offset
        (None, "133010", "2026-02-30T10:00:00+05:30"),  # no such day
        (None, "133010", ""),
        ("not-a-uuid", "133010", None),
        ("", "133010", None),
    ],
    ids=["text", "other-code", "naive", "impossible", "empty", "not-uuid", "empty-pk"],
)
def test_the_task_ignores_bad_input(phone, fake_graph, phone_pk, code, attempted_at):
    phone_pk = str(phone.pk) if phone_pk is None else phone_pk
    attempted_at = timezone.now().isoformat() if attempted_at is None else attempted_at

    result = tasks.check_number_registration.apply(args=[phone_pk, code, attempted_at]).get()

    assert result is False
    assert reload(phone).registration_status == Registration.REGISTERED
    assert fake_graph.calls_to("get_phone_number") == []


def test_a_number_the_daily_refresh_already_read_as_not_applicable_is_marked(phone, report):
    """Deregistered at Meta, stored as NOT_APPLICABLE by the nightly refresh, and a 133010 days
    later: the number is marked."""
    tasks.refresh_all_phone_numbers.apply()
    assert reload(phone).platform_type == "NOT_APPLICABLE"

    report(failure(failed_message(phone), "133010"))

    phone = reload(phone)
    assert phone.registration_status == Registration.FAILED
    assert phone.last_error_code == 133010


def test_a_refresh_between_the_check_and_the_lock_still_marks(
    phone, report, fake_graph, monkeypatch
):
    def refreshed():
        PhoneNumber.objects.filter(pk=phone.pk).update(
            platform_type="NOT_APPLICABLE", last_synced_at=timezone.now()
        )

    _during_the_check(fake_graph, monkeypatch, refreshed)

    report(failure(failed_message(phone), "131045"))

    assert reload(phone).registration_status == Registration.FAILED


# --- Proof that the number still works -----------------------------------------------------------


def accepted_message(phone, *, sent_at, status=Message.Status.SENT, other_number=False):
    """An outbound message Meta accepted (it has a wamid) from ``phone`` (or a sibling number)."""
    number = PhoneNumberFactory(waba=phone.waba) if other_number else phone
    conversation = ConversationFactory(workspace=phone.workspace, phone_number=number)
    return MessageFactory(conversation=conversation, status=status, sent_at=sent_at)


@pytest.mark.parametrize(
    "status", [Message.Status.SENT, Message.Status.DELIVERED, Message.Status.READ]
)
def test_a_later_message_meta_accepted_means_the_number_works(phone, report, fake_graph, status):
    failed_at = timezone.now() - timedelta(minutes=10)
    accepted_message(phone, sent_at=failed_at + timedelta(minutes=1), status=status)

    report(failure(failed_message(phone, sent_at=failed_at), "133010"))

    assert reload(phone).registration_status == Registration.REGISTERED
    assert fake_graph.calls_to("get_phone_number") == []  # no need to ask Meta


def test_a_message_meta_accepts_during_the_check_means_the_number_works(
    phone, report, fake_graph, monkeypatch
):
    failed_at = timezone.now() - timedelta(minutes=10)
    _during_the_check(
        fake_graph, monkeypatch, lambda: accepted_message(phone, sent_at=timezone.now())
    )

    report(failure(failed_message(phone, sent_at=failed_at), "133010"))

    assert len(fake_graph.calls_to("get_phone_number")) == 1
    assert reload(phone).registration_status == Registration.REGISTERED  # re-checked under lock


@pytest.mark.parametrize("which", ["failed_later", "accepted_before", "other_number", "no_wamid"])
def test_messages_that_prove_nothing_dont_stop_the_mark(phone, report, which):
    failed_at = timezone.now() - timedelta(minutes=10)
    later = failed_at + timedelta(minutes=1)
    if which == "failed_later":  # Meta accepted it, then reported it failed
        accepted_message(phone, sent_at=later, status=Message.Status.FAILED)
    elif which == "accepted_before":
        accepted_message(phone, sent_at=failed_at - timedelta(minutes=1))
    elif which == "other_number":
        accepted_message(phone, sent_at=later, other_number=True)
    else:
        message = accepted_message(phone, sent_at=later)
        Message.objects.filter(pk=message.pk).update(wamid=None)

    report(failure(failed_message(phone, sent_at=failed_at), "133010"))

    assert reload(phone).registration_status == Registration.FAILED


def test_an_active_account_without_a_token_is_left_alone(phone, report, fake_graph):
    WhatsAppBusinessAccount.objects.filter(pk=phone.waba_id).update(access_token="")

    report(failure(failed_message(phone), "133010"))

    assert reload(phone).registration_status == Registration.REGISTERED
    assert fake_graph.calls_to("get_phone_number") == []


def test_no_cache_means_no_check(phone, fake_graph, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise ConnectionError("cache down")

    monkeypatch.setattr(tasks.cache, "add", broken)

    result = tasks.check_number_registration.apply(
        args=[str(phone.pk), "133010", timezone.now().isoformat()]
    ).get()

    assert result is False
    assert reload(phone).registration_status == Registration.REGISTERED
    assert fake_graph.calls_to("get_phone_number") == []
    assert "no cache" in caplog.text


def test_the_mark_is_conditional(phone):
    PhoneNumber.objects.filter(pk=phone.pk).update(registration_status=Registration.PENDING)

    assert not services.mark_unregistered_by_meta(phone, "133010", timezone.now())
    assert reload(phone).registration_status == Registration.PENDING


# --- Both ways a failure arrives ----------------------------------------------------------------


def test_an_error_at_send_marks_the_number(phone, fake_graph, django_capture_on_commit_callbacks):
    contact = ContactFactory(
        workspace=phone.workspace, marketing_opt_in_status=Contact.OptInStatus.OPTED_IN
    )
    conversation = ConversationFactory(
        workspace=phone.workspace, contact=contact, phone_number=phone, window_open=True
    )
    message = sending.send_message(
        workspace=phone.workspace,
        contact=contact,
        content=sending.TextContent("Hello"),
        conversation=conversation,
        source=Message.Source.INBOX,
        dispatch=False,
    )
    fake_graph.fail("send_message", PhoneRegistrationError("Not registered", code=133010))

    with django_capture_on_commit_callbacks(execute=True):
        dispatch_message.apply(args=[str(message.pk)])

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, "133010")
    phone = reload(phone)
    assert phone.registration_status == Registration.FAILED
    assert phone.last_error_code == 133010
    assert fake_graph.calls_to("register_phone") == []


# --- Few calls to Meta ------------------------------------------------------------------------


def test_many_failures_while_meta_still_shows_the_cloud_api_make_one_check(
    phone, report, fake_graph
):
    fake_graph.phone_numbers[phone.phone_number_id]["platform_type"] = "CLOUD_API"

    for _ in range(3):  # errors at send
        report(failure(failed_message(phone), "133010"))
    for _ in range(3):  # failed-status webhooks
        report(failure(failed_message(phone, sent_at=timezone.now()), "131045"))

    assert reload(phone).registration_status == Registration.REGISTERED
    assert len(fake_graph.calls_to("get_phone_number")) == 1


def test_the_dedupe_key_is_taken_before_asking_meta(phone, fake_graph, monkeypatch):
    """A second check that starts while the first is waiting for Meta doesn't call Meta."""
    inner = []
    original = fake_graph.get_phone_number

    def slow_meta(phone_number_id):
        if not inner:
            inner.append(
                tasks.check_number_registration.apply(
                    args=[str(phone.pk), "133010", timezone.now().isoformat()]
                ).result
            )
        return original(phone_number_id)

    monkeypatch.setattr(fake_graph, "get_phone_number", slow_meta)

    assert tasks.check_number_registration.apply(
        args=[str(phone.pk), "133010", timezone.now().isoformat()]
    ).get()
    assert inner == [False]
    assert len(fake_graph.calls_to("get_phone_number")) == 1


def test_a_new_check_runs_after_the_dedupe_window(phone, report, fake_graph):
    fake_graph.phone_numbers[phone.phone_number_id]["platform_type"] = "CLOUD_API"
    report(failure(failed_message(phone), "133010"))

    cache.delete(tasks.check_registration_key(phone.pk))  # the window has passed
    fake_graph.phone_numbers[phone.phone_number_id]["platform_type"] = "NOT_APPLICABLE"
    report(failure(failed_message(phone), "133010"))

    assert len(fake_graph.calls_to("get_phone_number")) == 2
    assert reload(phone).registration_status == Registration.FAILED


# --- A seller registering at the same time ------------------------------------------------------


def _during_the_check(fake_graph, monkeypatch, change):
    """Run ``change`` while the check waits for Meta's answer."""
    original = fake_graph.get_phone_number

    def meta(phone_number_id):
        change()
        return original(phone_number_id)

    monkeypatch.setattr(fake_graph, "get_phone_number", meta)


def test_a_registration_during_the_check_is_never_overwritten(
    phone, report, fake_graph, monkeypatch
):
    def registered_again():
        # Retry registration: an attempt is recorded, then Meta accepts it.
        PhoneNumber.objects.filter(pk=phone.pk).update(
            registration_status=Registration.REGISTERED,
            registration_attempts=[timezone.now().isoformat()],
        )

    message = failed_message(phone, sent_at=timezone.now() - timedelta(seconds=5))
    _during_the_check(fake_graph, monkeypatch, registered_again)

    report(failure(message, "133010"))

    phone = reload(phone)
    assert phone.registration_status == Registration.REGISTERED
    assert phone.last_error_code is None


@pytest.mark.parametrize("status", [Registration.PENDING, Registration.FAILED])
def test_a_registration_started_during_the_check_is_kept(
    phone, report, fake_graph, monkeypatch, status
):
    def retrying():
        PhoneNumber.objects.filter(pk=phone.pk).update(
            registration_status=status, last_error_code=133005
        )

    _during_the_check(fake_graph, monkeypatch, retrying)

    report(failure(failed_message(phone), "133010"))

    phone = reload(phone)
    assert (phone.registration_status, phone.last_error_code) == (status, 133005)


# --- Only the check marks numbers ----------------------------------------------------------------


def test_sync_and_the_daily_refresh_keep_a_failed_number_failed(phone, report, fake_graph):
    report(failure(failed_message(phone), "133010"))
    assert reload(phone).registration_status == Registration.FAILED
    # Meta's data says the Cloud API again, but nothing registered the number in UpChatz.
    fake_graph.phone_numbers[phone.phone_number_id]["platform_type"] = "CLOUD_API"

    services.sync_phone_number(reload(phone))
    tasks.refresh_all_phone_numbers.apply()

    phone = reload(phone)
    assert phone.registration_status == Registration.FAILED
    assert phone.last_error_code == 133010
    assert phone.last_error == services.UNREGISTERED_BY_META
    assert fake_graph.calls_to("register_phone") == []


def test_sync_and_the_daily_refresh_never_mark_a_number_failed(phone, fake_graph):
    # Meta's data names another platform, but no message failed: only the check marks numbers.
    services.sync_phone_number(phone)
    tasks.refresh_all_phone_numbers.apply()

    phone = reload(phone)
    assert phone.registration_status == Registration.REGISTERED
    assert phone.platform_type == "NOT_APPLICABLE"


def test_resync_only_registers_a_failed_number_when_meta_accepts(
    phone, report, fake_graph, django_capture_on_commit_callbacks
):
    """Resync re-runs onboarding, which asks Meta to register numbers that can't send (one
    attempt, the seller's action): a refusal leaves the number failed."""
    report(failure(failed_message(phone), "133010"))
    fake_graph.fail(
        "register_phone",
        PhoneRegistrationError("Two-step verification PIN incorrect.", code=133005),
    )

    with django_capture_on_commit_callbacks(execute=True):
        services.resync_waba(phone.waba)

    phone = reload(phone)
    assert phone.registration_status == Registration.FAILED
    assert phone.last_error_code == 133005
    assert len(fake_graph.calls_to("register_phone")) == 1
