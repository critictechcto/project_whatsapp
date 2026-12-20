import logging
from datetime import UTC, datetime, timedelta

import pytest

from apps.accounts.models import User
from common import email_verification
from common.email_verification import must_verify_email, require_verified_email, required_from
from common.exceptions import EmailNotVerified

# 15 January 2027, 00:00 in India.
INDIA_MIDNIGHT = datetime(2027, 1, 14, 18, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def fresh_cache():
    email_verification._parse.cache_clear()
    yield
    email_verification._parse.cache_clear()


def account(joined=INDIA_MIDNIGHT, verified_at=None) -> User:
    return User(email="asha@example.com", date_joined=joined, email_verified_at=verified_at)


@pytest.mark.parametrize("raw", ["", "   "])
def test_off_by_default_and_silent(settings, caplog, raw):
    assert settings.EMAIL_VERIFICATION_REQUIRED_FROM == ""
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = raw

    with caplog.at_level(logging.INFO):
        assert required_from() is None
        assert must_verify_email(account()) is False
        require_verified_email(account())
    assert not caplog.records


@pytest.mark.parametrize(
    "raw",
    [
        "2027-01-15",
        " 2027-01-15 ",
        "2027-01-15 00:00",
        "2027-01-15T00:00:00",
        "2027-01-15T00:00:00+05:30",
        "2027-01-14T18:30:00Z",
    ],
)
def test_value_without_a_timezone_is_india_time(settings, caplog, raw):
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = raw

    with caplog.at_level(logging.INFO):
        assert required_from() == required_from() == INDIA_MIDNIGHT
    (record,) = caplog.records  # once per process, not per request
    assert record.levelno == logging.INFO
    assert "Email verification is required for accounts created from 2027-01-1" in record.message


@pytest.mark.parametrize(
    "raw",
    ["planted", "true", "15/01/2027", "2027-13-01", "2027-01-15 planted", "0", "'2027-01-15'"],
)
def test_invalid_value_stays_off_and_warns(settings, caplog, raw):
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = raw

    assert must_verify_email(account()) is False
    assert must_verify_email(account()) is False
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert "EMAIL_VERIFICATION_REQUIRED_FROM is not an ISO date" in record.message
    assert "planted" not in record.message


@pytest.mark.parametrize("raw", ["0001-01-01", "9999-12-31T23:59:59-12:00"])
def test_extreme_dates_do_not_crash(settings, raw):
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = raw

    assert must_verify_email(account()) is raw.startswith("0001")


def test_applies_to_unverified_accounts_created_from_that_moment(settings):
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = "2027-01-15"
    just_before = INDIA_MIDNIGHT - timedelta(microseconds=1)

    assert must_verify_email(account(just_before)) is False
    assert must_verify_email(account()) is True
    assert must_verify_email(account(verified_at=INDIA_MIDNIGHT)) is False
    with pytest.raises(EmailNotVerified):
        require_verified_email(account())
