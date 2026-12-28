"""Registration after a reconnect, the seller's two-step PIN, the attempt limit, and syncing a
number without undoing what happened meanwhile."""

import logging
from datetime import timedelta

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from apps.whatsapp import services
from apps.whatsapp.client import errors
from apps.whatsapp.factories import PhoneNumberFactory, WhatsAppBusinessAccountFactory
from apps.whatsapp.models import PhoneNumber, WhatsAppBusinessAccount
from apps.whatsapp.tasks import finish_onboarding, refresh_phone_number
from common.crypto import decrypt
from common.events import AccountUpdate, account_updated, emit
from common.roles import Role

from .conftest import PHONE_ID, SIGNUP_CODE, WABA_ID

pytestmark = pytest.mark.django_db

Status = WhatsAppBusinessAccount.Status
Registration = PhoneNumber.RegistrationStatus

PIN_ERROR = errors.PhoneRegistrationError("Two-step verification PIN incorrect.", code=133005)
SELLER_PIN = "246810"
OUR_PIN = "111111"


def signup(workspace, user, **kwargs):
    params = {"code": SIGNUP_CODE, "waba_id": WABA_ID, "phone_number_id": PHONE_ID, **kwargs}
    return services.complete_embedded_signup(workspace=workspace, user=user, **params)


def retry_url(phone):
    return reverse("whatsapp:phone-number-retry-registration", args=[phone.pk])


def refresh_url(phone):
    return reverse("whatsapp:phone-number-refresh", args=[phone.pk])


def attempts(count, *, hours_ago=1):
    at = timezone.now() - timedelta(hours=hours_ago)
    return [at.isoformat()] * count


def pins_sent(fake_graph):
    return [call.kwargs["pin"] for call in fake_graph.calls_to("register_phone")]


@pytest.fixture
def waba(workspace):
    return WhatsAppBusinessAccountFactory(workspace=workspace)


@pytest.fixture
def eager_retries():
    """Run ``self.retry`` inline, as a worker would (see test_onboarding)."""
    conf = finish_onboarding._get_app().conf
    previous = conf.task_eager_propagates
    conf.update(CELERY_TASK_EAGER_PROPAGATES=False)
    try:
        yield
    finally:
        conf.update(CELERY_TASK_EAGER_PROPAGATES=previous)


def test_new_columns_can_be_left_out_by_older_code():
    """During a rolling deploy the previous release inserts numbers without these columns."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_name, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name = 'whatsapp_phonenumber' AND column_name = ANY(%s)",
            [["pending_pin", "registration_attempts", "last_error_code"]],
        )
        columns = {name: (nullable, default) for name, nullable, default in cursor.fetchall()}

    assert set(columns) == {"pending_pin", "registration_attempts", "last_error_code"}
    for name, (nullable, default) in columns.items():
        assert nullable == "YES" or default is not None, name


def test_a_number_without_recorded_attempts_can_register(waba, fake_graph):
    phone = PhoneNumberFactory(waba=waba, registration_status=Registration.PENDING)
    PhoneNumber.objects.filter(pk=phone.pk).update(registration_attempts=None)
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)

    finish_onboarding.delay(str(waba.pk))

    phone.refresh_from_db()
    assert phone.registration_status == Registration.REGISTERED
    assert len(phone.registration_attempts) == 1


# --- Item 1: a reconnect registers the numbers again ---------------------------------------------


def test_disconnect_resets_registration_of_cloud_api_numbers(waba, fake_graph):
    registered = PhoneNumberFactory(waba=waba, is_default=True)
    failed = PhoneNumberFactory(
        waba=waba, registration_status=Registration.FAILED, last_error="Old", last_error_code=1
    )
    shared = PhoneNumberFactory(waba=waba, is_coexistence=True)
    deregistered = PhoneNumberFactory(waba=waba, registration_status=Registration.DEREGISTERED)

    services.disconnect_waba(waba)

    for phone in (registered, failed):
        phone.refresh_from_db()
        assert phone.registration_status == Registration.PENDING
        assert phone.last_error == ""
        assert phone.last_error_code is None
    shared.refresh_from_db()
    deregistered.refresh_from_db()
    assert shared.registration_status == Registration.REGISTERED  # never registered by us
    assert deregistered.registration_status == Registration.DEREGISTERED


def test_meta_disconnect_event_resets_registration(waba):
    phone = PhoneNumberFactory(waba=waba)
    shared = PhoneNumberFactory(waba=waba, is_coexistence=True)

    emit(
        account_updated,
        AccountUpdate(
            workspace_id=waba.workspace_id, waba_id=waba.waba_id, event="PARTNER_REMOVED"
        ),
    )

    phone.refresh_from_db()
    shared.refresh_from_db()
    assert phone.registration_status == Registration.PENDING
    assert shared.registration_status == Registration.REGISTERED


def test_reconnect_after_disconnect_registers_the_number_again(
    workspace, user, fake_graph, meta_signup, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        first = signup(workspace, user)
    services.disconnect_waba(first)
    fake_graph.add_signup("signup-code-2", waba_id=WABA_ID)

    with django_capture_on_commit_callbacks(execute=True):
        waba = signup(workspace, user, code="signup-code-2")

    phone = waba.phone_numbers.get()
    assert phone.registration_status == Registration.REGISTERED
    assert pins_sent(fake_graph) == [phone.pin, phone.pin]  # Same PIN both times.


def test_reconnect_registers_numbers_of_an_account_disconnected_earlier(
    workspace, user, fake_graph, meta_signup, django_capture_on_commit_callbacks
):
    """Rows disconnected before the fix (or by an expired token) still say "registered"."""
    with django_capture_on_commit_callbacks(execute=True):
        first = signup(workspace, user)
    WhatsAppBusinessAccount.objects.filter(pk=first.pk).update(
        status=Status.DISCONNECTED, access_token=""
    )
    assert first.phone_numbers.get().registration_status == Registration.REGISTERED
    fake_graph.add_signup("signup-code-2", waba_id=WABA_ID)

    with django_capture_on_commit_callbacks(execute=True):
        signup(workspace, user, code="signup-code-2")

    assert len(fake_graph.calls_to("register_phone")) == 2
    assert first.phone_numbers.get().registration_status == Registration.REGISTERED


def test_signing_up_again_on_a_connected_account_does_not_register_live_numbers(
    workspace, user, fake_graph, meta_signup, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        signup(workspace, user)
    fake_graph.add_signup("signup-code-2", waba_id=WABA_ID)

    with django_capture_on_commit_callbacks(execute=True):
        waba = signup(workspace, user, code="signup-code-2")

    assert len(fake_graph.calls_to("register_phone")) == 1
    assert waba.phone_numbers.get().registration_status == Registration.REGISTERED


def test_reconnect_after_meta_refused_only_the_token_keeps_numbers_registered(
    workspace, user, fake_graph, meta_signup, django_capture_on_commit_callbacks
):
    """``mark_reconnect_required`` leaves the numbers registered at Meta: no new attempt."""
    with django_capture_on_commit_callbacks(execute=True):
        first = signup(workspace, user)
    services.mark_reconnect_required(first)
    fake_graph.add_signup("signup-code-2", waba_id=WABA_ID)

    with django_capture_on_commit_callbacks(execute=True):
        waba = signup(workspace, user, code="signup-code-2")

    phone = waba.phone_numbers.get()
    assert phone.registration_status == Registration.REGISTERED
    assert len(fake_graph.calls_to("register_phone")) == 1
    assert len(phone.registration_attempts) == 1


def test_reconnect_after_metas_disconnect_event_registers_again(
    workspace, user, fake_graph, meta_signup, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        signup(workspace, user)
    emit(
        account_updated,
        AccountUpdate(workspace_id=workspace.pk, waba_id=WABA_ID, event="PARTNER_REMOVED"),
    )
    fake_graph.add_signup("signup-code-2", waba_id=WABA_ID)

    with django_capture_on_commit_callbacks(execute=True):
        waba = signup(workspace, user, code="signup-code-2")

    assert len(fake_graph.calls_to("register_phone")) == 2
    assert waba.phone_numbers.get().registration_status == Registration.REGISTERED


# --- Item 2: the seller's two-step PIN ---------------------------------------------------------


@pytest.fixture
def pin_refused(waba, fake_graph):
    """A number Meta refused because it has another two-step PIN than ours."""
    phone = PhoneNumberFactory(
        waba=waba,
        pin=OUR_PIN,
        registration_status=Registration.FAILED,
        last_error=PIN_ERROR.message,
        last_error_code=133005,
    )
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)
    return phone


def raw_pin(phone, column="pending_pin"):
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {column} FROM whatsapp_phonenumber WHERE id = %s",  # noqa: S608
            [phone.pk],
        )
        return cursor.fetchone()[0]


def test_pin_error_code_is_shown_on_the_number(auth_client, pin_refused):
    response = auth_client().get(reverse("whatsapp:phone-number-detail", args=[pin_refused.pk]))

    assert response.json()["last_error_code"] == 133005
    assert OUR_PIN not in response.content.decode()


def test_non_retryable_registration_error_stores_metas_code(waba, fake_graph):
    phone = PhoneNumberFactory(waba=waba, registration_status=Registration.PENDING)
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)
    fake_graph.fail("register_phone", PIN_ERROR)

    finish_onboarding.delay(str(waba.pk))

    phone.refresh_from_db()
    assert phone.registration_status == Registration.FAILED
    assert phone.last_error_code == 133005


def test_retry_with_the_sellers_pin_keeps_it_when_meta_accepts(
    auth_client, pin_refused, fake_graph, django_capture_on_commit_callbacks, caplog
):
    caplog.set_level(logging.DEBUG)

    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client(Role.ADMIN).post(
            retry_url(pin_refused), {"pin": SELLER_PIN}, format="json"
        )

    assert response.status_code == 202, response.content
    assert SELLER_PIN not in response.content.decode()
    assert '"pin"' not in response.content.decode()
    phone = PhoneNumber.objects.get(pk=pin_refused.pk)
    assert phone.registration_status == Registration.REGISTERED
    assert pins_sent(fake_graph) == [SELLER_PIN]
    assert phone.pin == SELLER_PIN
    assert phone.pending_pin == ""
    assert phone.last_error == ""
    assert phone.last_error_code is None
    assert decrypt(raw_pin(phone, "pin")) == SELLER_PIN  # stored encrypted
    assert SELLER_PIN not in caplog.text


def test_sellers_pin_is_stored_encrypted_until_tried(auth_client, pin_refused, caplog):
    caplog.set_level(logging.DEBUG)

    response = auth_client().post(retry_url(pin_refused), {"pin": SELLER_PIN}, format="json")

    assert response.status_code == 202, response.content
    pin_refused.refresh_from_db()
    assert pin_refused.pending_pin == SELLER_PIN
    assert pin_refused.pin == OUR_PIN
    assert raw_pin(pin_refused) != SELLER_PIN
    assert decrypt(raw_pin(pin_refused)) == SELLER_PIN
    assert SELLER_PIN not in caplog.text


def test_a_pin_entered_while_an_older_attempt_fails_is_kept(pin_refused, fake_graph):
    """A task loaded the number before the seller sent their PIN, and Meta refuses ours."""
    stale = PhoneNumber.objects.get(pk=pin_refused.pk)
    fresh = PhoneNumber.objects.get(pk=pin_refused.pk)
    fresh.pending_pin = SELLER_PIN
    fresh.save(update_fields=["pending_pin"])
    fake_graph.fail("register_phone", PIN_ERROR)

    with pytest.raises(errors.PhoneRegistrationError):
        services.register_phone_number(stale, fake_graph)

    assert pins_sent(fake_graph) == [OUR_PIN]
    phone = PhoneNumber.objects.get(pk=pin_refused.pk)
    assert phone.registration_status == Registration.FAILED
    assert phone.pending_pin == SELLER_PIN  # still waiting to be tried
    assert phone.pin == OUR_PIN


def test_a_refused_sellers_pin_is_dropped_and_ours_kept(
    auth_client, pin_refused, fake_graph, django_capture_on_commit_callbacks
):
    fake_graph.fail("register_phone", PIN_ERROR)

    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client().post(retry_url(pin_refused), {"pin": SELLER_PIN}, format="json")

    assert response.status_code == 202, response.content
    phone = PhoneNumber.objects.get(pk=pin_refused.pk)
    assert pins_sent(fake_graph) == [SELLER_PIN]
    assert phone.registration_status == Registration.FAILED
    assert phone.last_error_code == 133005
    assert phone.pin == OUR_PIN
    assert phone.pending_pin == ""


def test_retry_without_a_pin_uses_ours(
    auth_client, pin_refused, fake_graph, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client().post(retry_url(pin_refused))

    assert response.status_code == 202, response.content
    assert pins_sent(fake_graph) == [OUR_PIN]


@pytest.mark.parametrize("pin", ["12345", "1234567", "12a456", " 123 45"])
def test_retry_rejects_a_pin_that_is_not_six_digits(auth_client, pin_refused, fake_graph, pin):
    response = auth_client().post(retry_url(pin_refused), {"pin": pin}, format="json")

    assert response.status_code == 400
    assert "pin" in response.json()["error"]["details"]
    assert pin not in response.content.decode()
    pin_refused.refresh_from_db()
    assert pin_refused.pending_pin == ""
    assert fake_graph.calls == []


# --- Item 2: the registration attempt limit ----------------------------------------------------


def test_registration_attempts_are_counted(workspace, user, fake_graph, meta_signup):
    waba = signup(workspace, user)

    finish_onboarding.delay(str(waba.pk))

    assert len(waba.phone_numbers.get().registration_attempts) == 1


def test_retry_is_refused_at_the_attempt_limit(auth_client, pin_refused, fake_graph):
    PhoneNumber.objects.filter(pk=pin_refused.pk).update(
        registration_attempts=attempts(services.MAX_REGISTRATION_ATTEMPTS)
    )

    response = auth_client().post(retry_url(pin_refused), {"pin": SELLER_PIN}, format="json")

    assert response.status_code == 429
    error = response.json()["error"]
    assert error["code"] == "registration_attempts_exceeded"
    assert "72 hours" in error["message"]
    assert "about 71 hours" in error["message"]
    pin_refused.refresh_from_db()
    assert pin_refused.registration_status == Registration.FAILED
    assert pin_refused.pending_pin == ""
    assert fake_graph.calls == []


def test_attempts_older_than_the_window_do_not_count(
    auth_client, pin_refused, fake_graph, django_capture_on_commit_callbacks
):
    old = attempts(services.MAX_REGISTRATION_ATTEMPTS, hours_ago=73)
    PhoneNumber.objects.filter(pk=pin_refused.pk).update(registration_attempts=old)

    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client().post(retry_url(pin_refused))

    assert response.status_code == 202, response.content
    phone = PhoneNumber.objects.get(pk=pin_refused.pk)
    assert phone.registration_status == Registration.REGISTERED
    assert len(phone.registration_attempts) == 1


def test_onboarding_stops_calling_meta_at_the_limit(waba, fake_graph):
    phone = PhoneNumberFactory(
        waba=waba,
        registration_status=Registration.PENDING,
        registration_attempts=attempts(services.MAX_REGISTRATION_ATTEMPTS),
    )
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)

    finish_onboarding.delay(str(waba.pk))

    phone.refresh_from_db()
    assert fake_graph.calls_to("register_phone") == []
    assert phone.registration_status == Registration.FAILED
    assert "Try again in about" in phone.last_error
    assert phone.last_error_code is None


@pytest.mark.usefixtures("eager_retries")
def test_automatic_retries_stop_at_the_limit(waba, fake_graph):
    phone = PhoneNumberFactory(
        waba=waba, registration_status=Registration.PENDING, registration_attempts=attempts(5)
    )
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)
    fake_graph.fail("register_phone", errors.NetworkError("timeout"), times=10)

    finish_onboarding.delay(str(waba.pk))

    phone.refresh_from_db()
    assert len(fake_graph.calls_to("register_phone")) == services.MAX_REGISTRATION_ATTEMPTS - 5
    assert phone.registration_status == Registration.FAILED
    assert "Try again in about" in phone.last_error


# --- Item 3: good news written by earlier releases ---------------------------------------------


@pytest.mark.parametrize("note", services.OLD_GOOD_NEWS_NOTES)
def test_a_sync_clears_good_news_written_by_earlier_releases(waba, fake_graph, note):
    WhatsAppBusinessAccount.objects.filter(pk=waba.pk).update(last_error=note)
    phone = PhoneNumberFactory(waba=waba)
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)

    refresh_phone_number.delay(str(phone.pk))

    waba.refresh_from_db()
    assert waba.last_error == ""


@pytest.mark.parametrize(
    "error",
    [
        "Meta account update: ACCOUNT_VIOLATION (SCAM)",
        "Meta account update: DISABLED_UPDATE (SCHEDULE_FOR_DISABLE)",
        "Two-step verification PIN incorrect.",
    ],
)
def test_a_sync_keeps_a_real_account_error(waba, fake_graph, error):
    WhatsAppBusinessAccount.objects.filter(pk=waba.pk).update(last_error=error)
    phone = PhoneNumberFactory(waba=waba)
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)

    refresh_phone_number.delay(str(phone.pk))

    waba.refresh_from_db()
    assert waba.last_error == error


# --- Item 4: a good refresh clears a stale number error ----------------------------------------


def test_good_refresh_clears_a_stale_error_on_a_live_number(waba, fake_graph):
    phone = PhoneNumberFactory(waba=waba, last_error="Service temporarily unavailable")
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)

    refresh_phone_number.delay(str(phone.pk))

    phone.refresh_from_db()
    assert phone.last_error == ""
    assert phone.last_error_code is None


def test_good_refresh_through_the_api_clears_a_stale_error(auth_client, waba, fake_graph):
    phone = PhoneNumberFactory(waba=waba, last_error="timeout", last_error_code=2)
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)

    response = auth_client().post(refresh_url(phone))

    assert response.status_code == 200, response.content
    assert response.json()["last_error"] == ""
    assert response.json()["last_error_code"] is None


def test_good_refresh_keeps_the_registration_error_of_a_failed_number(waba, fake_graph):
    phone = PhoneNumberFactory(
        waba=waba,
        registration_status=Registration.FAILED,
        last_error=PIN_ERROR.message,
        last_error_code=133005,
    )
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)

    refresh_phone_number.delay(str(phone.pk))

    phone.refresh_from_db()
    assert phone.last_error == PIN_ERROR.message
    assert phone.last_error_code == 133005
    assert phone.last_synced_at is not None


def test_failed_refresh_keeps_the_registration_error_of_a_failed_number(waba, fake_graph):
    phone = PhoneNumberFactory(
        waba=waba,
        registration_status=Registration.FAILED,
        last_error=PIN_ERROR.message,
        last_error_code=133005,
    )
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)
    fake_graph.fail("get_phone_number", errors.InvalidParameterError("Bad request", code=100))

    refresh_phone_number.delay(str(phone.pk))

    phone.refresh_from_db()
    assert phone.last_error == PIN_ERROR.message
    assert phone.last_error_code == 133005


def test_failed_refresh_shows_on_a_live_number(waba, fake_graph):
    phone = PhoneNumberFactory(waba=waba)
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)
    fake_graph.fail("get_phone_number", errors.InvalidParameterError("Bad request", code=100))

    refresh_phone_number.delay(str(phone.pk))

    phone.refresh_from_db()
    assert phone.last_error == "Bad request"
    assert phone.last_error_code == 100


# --- Item 5: a sync doesn't undo a disconnect or a default change ------------------------------


def test_sync_of_a_copy_loaded_before_a_disconnect_keeps_the_disconnect(waba, fake_graph):
    phone = PhoneNumberFactory(waba=waba, is_default=True)
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id, quality_rating="YELLOW")
    stale = PhoneNumber.objects.get(pk=phone.pk)

    services.disconnect_waba(waba)
    services.sync_phone_number(stale, fake_graph)

    phone.refresh_from_db()
    assert phone.quality_rating == "YELLOW"
    assert phone.is_default is False
    assert phone.registration_status == Registration.PENDING


def test_sync_of_an_old_default_does_not_clash_with_the_new_one(waba, fake_graph):
    old = PhoneNumberFactory(waba=waba, is_default=True)
    new = PhoneNumberFactory(waba=waba)
    fake_graph.add_phone_number(waba.waba_id, old.phone_number_id)
    stale = PhoneNumber.objects.get(pk=old.pk)

    services.set_default_phone_number(new)
    services.sync_phone_number(stale, fake_graph)

    old.refresh_from_db()
    new.refresh_from_db()
    assert old.is_default is False
    assert new.is_default is True


def test_disconnect_during_a_refresh_task_is_kept(waba, fake_graph, monkeypatch):
    phone = PhoneNumberFactory(waba=waba, is_default=True)
    fake_graph.add_phone_number(waba.waba_id, phone.phone_number_id)
    get_phone_number = type(fake_graph).get_phone_number

    def disconnect_while_meta_answers(self, phone_number_id):
        services.disconnect_waba(WhatsAppBusinessAccount.objects.get(pk=waba.pk))
        return get_phone_number(self, phone_number_id)

    monkeypatch.setattr(type(fake_graph), "get_phone_number", disconnect_while_meta_answers)

    refresh_phone_number.delay(str(phone.pk))

    phone.refresh_from_db()
    assert phone.is_default is False
    assert phone.registration_status == Registration.PENDING
