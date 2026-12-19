"""The admin site, with its login locked after repeated failures.

Failures are counted per account, not per IP: daphne runs with ``--proxy-headers``, so the client
address comes from ``X-Forwarded-For``, which a client can fake. A counter per account alone would
let anyone keep a real admin locked out, so a browser that logged in before carries a signed
*device cookie* bound to that account and has a counter of its own (OWASP: "device cookies").
Failures from unknown browsers then don't block it.

The counters live in the cache and are raised *before* the password is checked, so parallel
attempts can't slip past the limit. If the cache is down, nobody can log in here.
"""

import logging
import secrets
import unicodedata

from django.conf import settings
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.decorators import login_not_required
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.crypto import salted_hmac
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables

logger = logging.getLogger(__name__)

MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60  # also the window in which failures add up

DEVICE_COOKIE = "upchatz_admin_device"
DEVICE_COOKIE_AGE = 180 * 24 * 60 * 60
_SALT = "common.admin_site"


def _digest(value: str) -> str:
    return salted_hmac(_SALT, value, algorithm="sha256").hexdigest()


def _account_id(username: str) -> str:
    """One id for every spelling that finds the same user.

    The lookup is ``email__iexact``, which Postgres compares in upper case. Lower case would give
    look-alikes such as a dotless i, which also upper-cases to I, a counter of their own.
    """
    return _digest(unicodedata.normalize("NFKC", username).strip().upper())


class LoginGuard:
    """Counts one login attempt. ``admit`` first, then ``failed`` or ``succeeded``."""

    def __init__(self, request, username: str):
        self._account = _account_id(username)
        device = self._known_device(request)
        scope = _digest(f"{self._account}:{device}") if device else self._account
        self._count_key = f"admin-login:count:{scope}"
        self._lock_key = f"admin-login:lock:{scope}"
        self._attempt = 0

    def _known_device(self, request) -> str | None:
        try:
            account, device = signing.loads(
                request.COOKIES.get(DEVICE_COOKIE, ""), salt=_SALT, max_age=DEVICE_COOKIE_AGE
            )
        except (signing.BadSignature, TypeError, ValueError):
            return None
        return device if account == self._account else None

    def admit(self) -> bool:
        """Whether the password may be checked. Attempts during a lock change nothing."""
        if cache.get(self._lock_key):
            return False
        for _ in range(3):
            cache.add(self._count_key, 0, LOCK_SECONDS)
            try:
                self._attempt = cache.incr(self._count_key)
            except ValueError:  # expired between the two calls
                continue
            break
        else:
            return False
        if self._attempt == 1:
            # Redis INCR creates a key that expired just before it, without an expiry.
            cache.touch(self._count_key, LOCK_SECONDS)
        if self._attempt > MAX_FAILURES:
            self._lock()
            return False
        return True

    def failed(self) -> None:
        if self._attempt >= MAX_FAILURES:
            self._lock()

    def succeeded(self) -> str:
        """Forget the failures of this scope. Returns the browser's new device cookie."""
        cache.delete(self._count_key)
        return signing.dumps([self._account, secrets.token_urlsafe(16)], salt=_SALT)

    def _lock(self) -> None:
        # add() keeps the end of a lock that is already there. The counter was created earlier
        # with the same lifetime, so it is gone by the time the lock ends.
        if cache.add(self._lock_key, 1, LOCK_SECONDS):
            logger.warning("Admin login locked for one account after repeated failures.")


class LockingAuthenticationForm(AdminAuthenticationForm):
    error_messages = {
        **AdminAuthenticationForm.error_messages,
        "locked": "Too many failed attempts. Try again in %(minutes)d minutes.",
    }

    @sensitive_variables()
    def clean(self):
        username = self.cleaned_data.get("username")
        if username is None or not self.cleaned_data.get("password"):
            return super().clean()  # the password isn't checked

        guard = LoginGuard(self.request, username)
        if not guard.admit():
            # The same for accounts that don't exist.
            raise ValidationError(
                self.error_messages["locked"],
                code="locked",
                params={"minutes": LOCK_SECONDS // 60},
            )
        try:
            cleaned = super().clean()
        except ValidationError:  # wrong password, unknown, inactive or not staff
            guard.failed()
            raise
        self.request.admin_device_cookie = guard.succeeded()
        return cleaned


class LockingAdminSite(AdminSite):
    """``admin.site`` (see ``config.apps.AdminConfig``). ``login`` is the only way to a session."""

    login_form = LockingAuthenticationForm

    @method_decorator(never_cache)
    @login_not_required
    def login(self, request, extra_context=None):
        response = super().login(request, extra_context)
        device_cookie = getattr(request, "admin_device_cookie", None)
        if device_cookie:
            response.set_cookie(
                DEVICE_COOKIE,
                device_cookie,
                max_age=DEVICE_COOKIE_AGE,
                path=reverse("admin:index", current_app=self.name),
                secure=settings.SESSION_COOKIE_SECURE,
                httponly=True,
                samesite="Strict",
            )
        return response
