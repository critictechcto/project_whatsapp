"""API keys: creation, hashing and lookup. The full key is returned once and never stored."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from common.exceptions import Conflict

from .models import ApiKey

KEY_PREFIX = "upc_live_"
# Characters of the secret shown after the prefix, so people can tell keys apart.
VISIBLE_CHARS = 8
MAX_ACTIVE_KEYS = 10
# ``last_used_at`` is written at most this often per key (sooner when the IP changes).
LAST_USED_RESOLUTION = timedelta(minutes=1)

# Why a key from the Authorization header can't be used (``lookup``).
OK = "ok"
MISSING = "missing_key"
MALFORMED = "malformed_key"
UNKNOWN = "unknown_key"
CANCELLED = "cancelled_key"
INACTIVE_WORKSPACE = "inactive_workspace"


class ApiKeyLimit(Conflict):
    default_code = "api_key_limit"
    default_detail = (
        f"A workspace can have {MAX_ACTIVE_KEYS} active API keys. Cancel one you no longer use "
        "first."
    )


@dataclass(frozen=True, slots=True)
class NewKey:
    api_key: ApiKey
    # The full key: give it to the person once, then forget it.
    secret: str


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def looks_like_key(raw: str) -> bool:
    return raw.startswith(KEY_PREFIX) and len(raw) > len(KEY_PREFIX) + VISIBLE_CHARS


def create_key(workspace, *, name: str, created_by) -> NewKey:
    """A new active key. Raises :class:`ApiKeyLimit` at ``MAX_ACTIVE_KEYS`` active keys. Every
    owner and admin is emailed after the commit (never the key)."""
    from apps.tenants.models import Workspace

    secret = KEY_PREFIX + secrets.token_urlsafe(32)
    with transaction.atomic():
        # Serialise creates per workspace so two at once can't pass the cap together.
        Workspace.objects.select_for_update().filter(pk=workspace.pk).first()
        active = ApiKey.objects.filter(workspace=workspace, cancelled_at__isnull=True).count()
        if active >= MAX_ACTIVE_KEYS:
            raise ApiKeyLimit()
        api_key = ApiKey.objects.create(
            workspace=workspace,
            name=name,
            prefix=secret[: len(KEY_PREFIX) + VISIBLE_CHARS],
            key_hash=hash_key(secret),
            created_by=created_by,
        )
        _notify(api_key, "created", created_by, api_key.created_at)
    return NewKey(api_key=api_key, secret=secret)


def cancel_key(api_key: ApiKey, *, by) -> ApiKey:
    """Cancel ``api_key`` now; the next request with it is refused, and its messages still
    queued are stopped at dispatch. Cancelling twice is a no-op (and sends no second email)."""
    now = timezone.now()
    with transaction.atomic():
        updated = ApiKey.objects.filter(pk=api_key.pk, cancelled_at__isnull=True).update(
            cancelled_at=now, cancelled_by=by, updated_at=now
        )
        if updated:
            _notify(api_key, "cancelled", by, now)
    api_key.refresh_from_db()
    return api_key


def _notify(api_key: ApiKey, action: str, actor, at) -> None:
    """Queue one email per owner and admin after the commit. A mail failure never undoes the key
    action: the task runs after the commit and its errors stay in the task."""
    from apps.tenants.models import Membership
    from common.roles import Role

    from .tasks import send_key_notice

    recipients = Membership.objects.filter(
        workspace_id=api_key.workspace_id, role__in=(Role.OWNER, Role.ADMIN)
    ).values_list("user_id", flat=True)
    actor_id = str(actor.pk) if actor is not None else None
    for user_id in recipients:
        # A plain function (not a partial): Django names a failing robust callback by its
        # __qualname__ when it logs the error.
        def queue_notice(recipient_id=str(user_id)):
            send_key_notice.delay(
                key_id=str(api_key.pk),
                action=action,
                actor_id=actor_id,
                recipient_id=recipient_id,
                at=at.isoformat(),
            )

        transaction.on_commit(queue_notice, robust=True)


def lookup(raw: str) -> tuple[ApiKey | None, str]:
    """The key for ``raw`` and why it can or can't be used: ``(key, OK)``, ``(key, CANCELLED)``
    (the workspace still logs it) or ``(None, reason)``."""
    if not raw:
        return None, MISSING
    if not looks_like_key(raw):
        return None, MALFORMED
    digest = hash_key(raw)
    api_key = ApiKey.objects.select_related("workspace").filter(key_hash=digest).first()
    if api_key is None or not hmac.compare_digest(api_key.key_hash, digest):
        return None, UNKNOWN
    if not api_key.workspace.is_active:
        return None, INACTIVE_WORKSPACE
    if api_key.cancelled_at is not None:
        return api_key, CANCELLED
    return api_key, OK


def find_active_key(raw: str) -> ApiKey | None:
    api_key, reason = lookup(raw)
    return api_key if reason == OK else None


def touch_last_used(api_key: ApiKey, ip: str) -> None:
    """At most one write a minute while the address stays the same (an unknown address is
    ``""``, so unknown traffic doesn't write on every request either)."""
    now = timezone.now()
    ApiKey.objects.filter(
        Q(last_used_at__isnull=True)
        | Q(last_used_at__lt=now - LAST_USED_RESOLUTION)
        | ~Q(last_used_ip=ip),
        pk=api_key.pk,
    ).update(last_used_at=now, last_used_ip=ip)
