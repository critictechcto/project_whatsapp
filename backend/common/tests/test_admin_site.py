"""The admin login locks after repeated failures (common/admin_site.py)."""

from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import pytest
from django.contrib import admin
from django.contrib.auth.hashers import check_password
from django.core import signing
from django.core.cache import cache
from django.test import Client, RequestFactory, override_settings
from django.urls import path, reverse

from apps.accounts.factories import DEFAULT_PASSWORD, UserFactory
from apps.accounts.models import User
from common import admin_site
from common.admin_site import DEVICE_COOKIE, LOCK_SECONDS, MAX_FAILURES, LoginGuard

LOGIN = "/admin/login/"
WRONG = "wrong-password"
INVALID = "Please enter the correct"
LOCKED = "Too many failed attempts"
PRIVATE = "admin/x7Kq-private_9/"

urlpatterns = [path(PRIVATE, admin.site.urls)]  # used as ROOT_URLCONF below


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def staff(db):
    return UserFactory(email="asia.kiss@example.com", is_staff=True, is_superuser=True)


def _login(client, email, password=WRONG, **extra):
    data = {"username": email, "password": password, "next": "/admin/"}
    return client.post(LOGIN, data, **extra)


def _fail(client, email, times=MAX_FAILURES):
    for _ in range(times):
        response = _login(client, email)
        assert INVALID in response.content.decode()


def _is_locked(response):
    return response.status_code == 200 and LOCKED in response.content.decode()


def test_the_default_admin_site_is_the_locking_one():
    assert isinstance(admin.site, admin_site.LockingAdminSite)
    assert User in admin.site._registry


def test_login_works_and_sets_a_device_cookie(staff):
    client = Client()
    response = _login(client, staff.email, DEFAULT_PASSWORD)

    assert response.status_code == 302
    assert response["Location"] == "/admin/"
    cookie = response.cookies[DEVICE_COOKIE]
    assert cookie["httponly"] is True
    assert cookie["samesite"] == "Strict"
    assert cookie["path"] == "/admin/"
    assert not cookie["secure"]  # http in development
    assert "asia" not in cookie.value.lower()
    assert client.get("/admin/").status_code == 200


@override_settings(SESSION_COOKIE_SECURE=True)
def test_device_cookie_is_secure_where_the_session_is(staff):
    response = _login(Client(), staff.email, DEFAULT_PASSWORD)

    assert response.cookies[DEVICE_COOKIE]["secure"] is True


def test_failed_login_sets_no_device_cookie(staff):
    assert DEVICE_COOKIE not in _login(Client(), staff.email).cookies


def test_lock_after_repeated_failures_ignores_the_client_address(staff):
    for attempt in range(MAX_FAILURES):
        response = _login(
            Client(),
            staff.email,
            REMOTE_ADDR=f"203.0.113.{attempt}",
        )
        assert INVALID in response.content.decode()

    with mock.patch("django.contrib.admin.forms.AuthenticationForm.clean") as check:
        response = _login(Client(), staff.email, DEFAULT_PASSWORD, REMOTE_ADDR="198.51.100.7")
    assert _is_locked(response)
    assert not check.called  # the password isn't looked at
    assert DEVICE_COOKIE not in response.cookies


@pytest.mark.parametrize(
    "spelling",
    [
        "ASIA.KISS@example.com",
        "  asia.kiss@example.com ",
        "as\u0131a.k\u0131ss@example.com",  # dotless i
        "a\u017fia.kis\u017f@example.com",  # long s
        "asia.\u212aiss@example.com",  # Kelvin sign
    ],
)
def test_other_spellings_of_the_account_share_the_counter(staff, spelling):
    _fail(Client(), spelling)

    assert _is_locked(_login(Client(), staff.email, DEFAULT_PASSWORD))


def test_lock_looks_the_same_for_an_unknown_account(staff):
    def transcript(email):
        client = Client()
        return [_login(client, email) for _ in range(MAX_FAILURES + 2)]

    for known, unknown in zip(
        transcript(staff.email), transcript("nobody.here@example.com"), strict=True
    ):
        assert known.status_code == unknown.status_code
        errors = known.context["form"].non_field_errors()
        assert errors == unknown.context["form"].non_field_errors()
        assert known.cookies.keys() == unknown.cookies.keys()


def test_lock_is_per_account(staff):
    other = UserFactory(email="ravi@example.com", is_staff=True)
    _fail(Client(), staff.email)

    assert _login(Client(), other.email, DEFAULT_PASSWORD).status_code == 302


def test_right_password_of_a_non_staff_user_counts_as_a_failure(db):
    user = UserFactory(email="buyer@example.com")
    for _ in range(MAX_FAILURES):
        assert INVALID in _login(Client(), user.email, DEFAULT_PASSWORD).content.decode()

    assert _is_locked(_login(Client(), user.email, DEFAULT_PASSWORD))


def test_known_browser_is_not_blocked_by_failures_elsewhere(staff):
    known = Client()
    _login(known, staff.email, DEFAULT_PASSWORD)
    known.post("/admin/logout/")
    assert known.get("/admin/").status_code == 302
    _fail(Client(), staff.email)
    assert _is_locked(_login(Client(), staff.email, DEFAULT_PASSWORD))

    assert _login(known, staff.email, DEFAULT_PASSWORD).status_code == 302


def test_known_browser_has_a_limit_of_its_own(staff):
    known = Client()
    _login(known, staff.email, DEFAULT_PASSWORD)
    _fail(known, staff.email)

    assert _is_locked(_login(known, staff.email, DEFAULT_PASSWORD))
    # It doesn't lock the others.
    assert _login(Client(), staff.email, DEFAULT_PASSWORD).status_code == 302


def test_device_cookie_is_bound_to_the_account_and_signed(staff):
    other = UserFactory(email="ravi@example.com", is_staff=True)
    _fail(Client(), staff.email)
    foreign = Client()
    _login(foreign, other.email, DEFAULT_PASSWORD)
    assert _is_locked(_login(foreign, staff.email, DEFAULT_PASSWORD))

    for value in ("", "garbage", signing.dumps([1, 2]), signing.dumps("x", salt=admin_site._SALT)):
        client = Client()
        client.cookies[DEVICE_COOKIE] = value
        assert _is_locked(_login(client, staff.email, DEFAULT_PASSWORD))


def test_success_clears_the_failures(staff):
    for _ in range(3):
        _fail(Client(), staff.email, MAX_FAILURES - 1)
        assert _login(Client(), staff.email, DEFAULT_PASSWORD).status_code == 302


def test_lock_ends_by_itself_and_attempts_do_not_extend_it(staff, monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr("django.core.cache.backends.locmem.time.time", lambda: now[0])
    monkeypatch.setattr("django.core.cache.backends.base.time.time", lambda: now[0])

    _fail(Client(), staff.email, MAX_FAILURES - 1)
    now[0] += LOCK_SECONDS - 60
    _fail(Client(), staff.email, 1)
    locked_at = now[0]
    for _ in range(MAX_FAILURES * 2):
        now[0] += 60
        assert _is_locked(_login(Client(), staff.email, DEFAULT_PASSWORD))
    now[0] = locked_at + LOCK_SECONDS - 1
    assert _is_locked(_login(Client(), staff.email, DEFAULT_PASSWORD))

    now[0] = locked_at + LOCK_SECONDS + 1
    _fail(Client(), staff.email, MAX_FAILURES - 1)  # a full set of attempts again
    assert _login(Client(), staff.email, DEFAULT_PASSWORD).status_code == 302


def test_parallel_attempts_cannot_pass_the_limit():
    request = RequestFactory().post(LOGIN)

    def attempt(_):
        return LoginGuard(request, "asia@example.com").admit()

    with ThreadPoolExecutor(8) as pool:
        admitted = list(pool.map(attempt, range(60)))

    assert admitted.count(True) == MAX_FAILURES


def test_cache_keys_and_logs_do_not_name_the_account(staff, caplog):
    _fail(Client(), staff.email)

    assert cache._cache
    assert not [key for key in cache._cache if "asia" in key.lower() or "@" in key]
    messages = [r.getMessage() for r in caplog.records if r.name == "common.admin_site"]
    assert messages == ["Admin login locked for one account after repeated failures."]


def test_api_login_is_unaffected(staff, api_client):
    _fail(Client(), staff.email)

    response = api_client.post(
        reverse("accounts:token"), {"email": staff.email, "password": DEFAULT_PASSWORD}
    )
    assert response.status_code == 200
    assert DEVICE_COOKIE not in response.cookies


def test_password_is_still_checked_by_django(staff):
    assert check_password(DEFAULT_PASSWORD, staff.password)
    assert INVALID in _login(Client(), staff.email, DEFAULT_PASSWORD + "x").content.decode()


@override_settings(ROOT_URLCONF="common.tests.test_admin_site")
def test_private_path_works_and_the_default_path_reveals_nothing(staff):
    client = Client()
    start = client.get(f"/{PRIVATE}")
    assert start["Location"] == f"/{PRIVATE}login/?next=/{PRIVATE}"
    assert client.get(start["Location"]).status_code == 200
    data = {"username": staff.email, "password": DEFAULT_PASSWORD, "next": f"/{PRIVATE}"}
    response = client.post(f"/{PRIVATE}login/", data)
    assert response["Location"] == f"/{PRIVATE}"
    assert response.cookies[DEVICE_COOKIE]["path"] == f"/{PRIVATE}"
    assert client.get(f"/{PRIVATE}accounts/user/").status_code == 200

    for guess in ("/admin/", "/admin", "/admin/login/", "/admin/x7Kq-private/"):
        response = client.get(guess)  # even with a logged-in session
        assert response.status_code == 404
        assert "x7Kq" not in response.content.decode() + str(response.headers)
