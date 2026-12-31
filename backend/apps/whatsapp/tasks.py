import logging
import uuid
from datetime import datetime

from celery import shared_task
from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import services
from .client import GraphAPIError, get_client
from .client.errors import TokenInvalidError
from .models import PhoneNumber, WhatsAppBusinessAccount

logger = logging.getLogger(__name__)

MAX_RETRIES = 5
MAX_BACKOFF_SECONDS = 3600


def backoff_seconds(retries: int, exc: GraphAPIError) -> int:
    if exc.retry_after:
        return min(exc.retry_after, MAX_BACKOFF_SECONDS)
    return min(30 * 2**retries, MAX_BACKOFF_SECONDS)


def _update(instance, **fields) -> None:
    for name, value in fields.items():
        setattr(instance, name, value)
    instance.save(update_fields=[*fields, "updated_at"])


def _set_result(waba: WhatsAppBusinessAccount, **fields) -> bool:
    """Save the result unless the account was disconnected while the task was running."""
    updated = (
        WhatsAppBusinessAccount.objects.filter(pk=waba.pk)
        .exclude(status=WhatsAppBusinessAccount.Status.DISCONNECTED)
        .update(**fields, updated_at=timezone.now())
    )
    return updated == 1


def _bring_one_live(
    candidates: list[PhoneNumber], client
) -> tuple[PhoneNumber | None, list[PhoneNumber]]:
    """Register ``candidates`` in turn until one is live. Returns it (None for no candidates) and
    the numbers Meta refused on the way.

    When none is live, raises a retryable error if there was one, else the first refusal.
    """
    failures: list[GraphAPIError] = []
    refused: list[PhoneNumber] = []
    for phone in candidates:
        try:
            services.register_phone_number(phone, client)
        except GraphAPIError as exc:
            failures.append(exc)
            if not exc.retryable:
                refused.append(phone)
        else:
            return phone, refused
    if failures:
        raise next((exc for exc in failures if exc.retryable), failures[0])
    return None, refused


@shared_task(bind=True, name="whatsapp.finish_onboarding", max_retries=MAX_RETRIES)
def finish_onboarding(self, waba_pk: str, chosen_phone_pk: str | None = None) -> None:
    """Subscribe webhooks, register numbers and refresh details. Each step is skipped when done.

    One number decides the result: the one chosen in Embedded Signup. Without it (a resync, a
    registration retry, or a signup that named no number) one live number is enough. The
    account's other numbers are registered after that; their failures stay on the number.
    """
    waba = WhatsAppBusinessAccount.objects.filter(pk=waba_pk).first()
    if waba is None or waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED:
        return
    if not waba.access_token:
        return
    statuses = WhatsAppBusinessAccount.OnboardingStatus
    client = get_client(waba.access_token)
    # Whether an earlier attempt of this run got as far as registering numbers.
    is_retry = self.request.retries > 0 and waba.onboarding_status in (
        statuses.REGISTERING,
        statuses.COMPLETED,
    )
    can_retry = self.request.retries < self.max_retries

    phones = sorted(waba.phone_numbers.all(), key=lambda phone: not phone.is_default)
    # Meta limits registration attempts per number, so our own retries never repeat a refusal.
    # A new run (signup, resync, retry-registration) does try refused numbers again.
    to_register = [
        phone
        for phone in phones
        if not services.is_live(phone)
        and not (is_retry and phone.registration_status == PhoneNumber.RegistrationStatus.FAILED)
    ]
    chosen = [phone for phone in phones if str(phone.pk) == chosen_phone_pk]
    candidates = chosen or [phone for phone in phones if services.is_live(phone)] or to_register

    # A retry on a completed account is only about its other numbers.
    if not (is_retry and waba.onboarding_status == statuses.COMPLETED):
        try:
            if waba.subscribed_at is None:
                _update(waba, onboarding_status=statuses.SUBSCRIBING)
                client.subscribe_app(waba.waba_id)
                waba.subscribed_at = timezone.now()
                if not _set_result(waba, subscribed_at=waba.subscribed_at):
                    return
            if candidates and not services.is_live(candidates[0]):
                _update(waba, onboarding_status=statuses.REGISTERING)
            live, refused = _bring_one_live(candidates, client)
            if live is not None:
                _sync_live_number(live, client)
        except GraphAPIError as exc:
            if exc.retryable and can_retry:
                raise self.retry(
                    exc=exc, countdown=backoff_seconds(self.request.retries, exc)
                ) from None
            _fail_onboarding(waba, candidates, exc)
            return
        completed = _set_result(
            waba,
            status=WhatsAppBusinessAccount.Status.ACTIVE,
            onboarding_status=statuses.COMPLETED,
            last_error="",
        )
        if not completed:
            return
        for phone in phones:
            if phone != live and services.is_live(phone):
                refresh_phone_number.delay(str(phone.pk))
        to_register = [phone for phone in to_register if phone not in refused]

    _register_other_numbers(self, to_register, client, can_retry=can_retry)
    services.replace_failed_default(waba)


def _sync_live_number(phone: PhoneNumber, client) -> None:
    """Refresh the deciding number's details. It can already send, so only a dead token (which
    affects the whole account) fails the setup; anything else is retried for the number alone."""
    try:
        services.sync_phone_number(phone, client)
    except TokenInvalidError:
        raise
    except GraphAPIError:
        refresh_phone_number.delay(str(phone.pk))


def _fail_onboarding(
    waba: WhatsAppBusinessAccount, candidates: list[PhoneNumber], exc: GraphAPIError
) -> None:
    logger.warning("WhatsApp onboarding failed for WABA %s: %s", waba.waba_id, type(exc).__name__)
    result = {
        "onboarding_status": WhatsAppBusinessAccount.OnboardingStatus.FAILED,
        "last_error": exc.message or type(exc).__name__,
    }
    if waba.subscribed_at is not None:
        # Out of retries while registering: show it on the number too, where it can be retried.
        for phone in candidates:
            if phone.registration_status != PhoneNumber.RegistrationStatus.FAILED and (
                not services.is_live(phone)
            ):
                services.mark_registration_failed(phone, exc)
        # Reconnecting to add a number that Meta refuses must not stop the numbers that work.
        others = [phone for phone in waba.phone_numbers.all() if phone not in candidates]
        if not isinstance(exc, TokenInvalidError) and any(map(services.is_live, others)):
            result["status"] = WhatsAppBusinessAccount.Status.ACTIVE
    _set_result(waba, **result)


def _register_other_numbers(task, phones: list[PhoneNumber], client, *, can_retry: bool) -> None:
    """Register the numbers that don't decide the result, retrying only temporary errors."""
    waiting: list[tuple[PhoneNumber, GraphAPIError]] = []
    for phone in phones:
        try:
            services.register_phone_number(phone, client)
        except GraphAPIError as exc:
            if exc.retryable:
                waiting.append((phone, exc))
    if not waiting:
        return
    if can_retry:
        exc = waiting[0][1]
        raise task.retry(exc=exc, countdown=backoff_seconds(task.request.retries, exc))
    for phone, exc in waiting:
        services.mark_registration_failed(phone, exc)


@shared_task(bind=True, name="whatsapp.refresh_phone_number", max_retries=3)
def refresh_phone_number(self, phone_pk: str) -> None:
    phone = PhoneNumber.objects.select_related("waba").filter(pk=phone_pk).first()
    if phone is None:
        return
    waba = phone.waba
    if waba.status == WhatsAppBusinessAccount.Status.DISCONNECTED or not waba.access_token:
        return
    try:
        services.sync_phone_number(phone)
    except TokenInvalidError:
        services.mark_reconnect_required(waba)
    except GraphAPIError as exc:
        if exc.retryable and self.request.retries < self.max_retries:
            raise self.retry(
                exc=exc, countdown=backoff_seconds(self.request.retries, exc)
            ) from None
        services.record_refresh_error(phone, exc)


@shared_task(bind=True, name="whatsapp.refresh_all_phone_numbers")
def refresh_all_phone_numbers(self) -> int:
    phone_pks = PhoneNumber.objects.filter(
        waba__status__in=[
            WhatsAppBusinessAccount.Status.ACTIVE,
            WhatsAppBusinessAccount.Status.RESTRICTED,
        ]
    ).values_list("pk", flat=True)
    count = 0
    for phone_pk in phone_pks.iterator():
        refresh_phone_number.delay(str(phone_pk))
        count += 1
    return count


# One check with Meta per number at a time: a campaign batch can fail many messages at once.
CHECK_REGISTRATION_DEDUPE_SECONDS = 60


def check_registration_key(phone_pk) -> str:
    return f"whatsapp:check-registration:{phone_pk}"


def _aware_datetime(value) -> datetime | None:
    """An ISO time with its offset, or None for anything else (naive, impossible or not a time)."""
    try:
        when = parse_datetime(str(value))
    except ValueError:
        return None
    return when if when is not None and timezone.is_aware(when) else None


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


@shared_task(bind=True, name="whatsapp.check_number_registration", max_retries=3)
def check_number_registration(self, phone_pk: str, code: str, attempted_at: str) -> bool:
    """After a 133010/131045 failure, ask Meta whether the number is still on the Cloud API and
    mark it failed only if Meta says it isn't (``services.mark_unregistered_by_meta``). Fail safe:
    a bad input, an error from Meta or an answer without the platform leaves the number as it is.
    Returns whether the number was marked."""
    when = _aware_datetime(attempted_at)
    if when is None or code not in services.UNREGISTERED_ERROR_CODES or not _is_uuid(phone_pk):
        logger.warning("Ignoring a registration check for %s: bad input", phone_pk)
        return False
    phone = PhoneNumber.objects.select_related("waba").filter(pk=phone_pk).first()
    if phone is None or not services.may_mark_unregistered(phone, when):
        return False
    if self.request.retries == 0:
        try:
            taken = cache.add(
                check_registration_key(phone.pk), 1, timeout=CHECK_REGISTRATION_DEDUPE_SECONDS
            )
        except Exception:
            # Without the cache many failures could each call Meta: skip the check instead.
            logger.exception("Couldn't check the registration of number %s: no cache", phone.pk)
            return False
        if not taken:
            return False  # another check of this number is running or just ran
    try:
        unregistered = services.meta_shows_unregistered(phone)
    except GraphAPIError as exc:
        if exc.retryable and self.request.retries < self.max_retries:
            raise self.retry(
                exc=exc, countdown=backoff_seconds(self.request.retries, exc)
            ) from None
        logger.info("Couldn't check the registration of number %s: %s", phone.pk, exc)
        return False
    if not unregistered:
        return False
    marked = services.mark_unregistered_by_meta(phone, code, when)
    if marked:
        logger.info("Number %s marked failed: Meta says it isn't registered (%s)", phone.pk, code)
    return marked
