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
# ``last_used_at`` is written at most this often per key.
LAST_USED_RESOLUTION = timedelta(minutes=1)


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
    """A new active key. Raises :class:`ApiKeyLimit` at ``MAX_ACTIVE_KEYS`` active keys."""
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
    return NewKey(api_key=api_key, secret=secret)


def cancel_key(api_key: ApiKey, *, by) -> ApiKey:
    """Cancel ``api_key`` now; the next request with it is refused. Cancelling twice is a no-op."""
    now = timezone.now()
    updated = ApiKey.objects.filter(pk=api_key.pk, cancelled_at__isnull=True).update(
        cancelled_at=now, cancelled_by=by, updated_at=now
    )
    api_key.refresh_from_db()
    if updated:
        api_key.cancelled_by = by
    return api_key


def find_active_key(raw: str) -> ApiKey | None:
    """The active key for ``raw``, or None (unknown, malformed or cancelled)."""
    if not looks_like_key(raw):
        return None
    digest = hash_key(raw)
    api_key = (
        ApiKey.objects.select_related("workspace")
        .filter(key_hash=digest, cancelled_at__isnull=True, workspace__is_active=True)
        .first()
    )
    if api_key is None or not hmac.compare_digest(api_key.key_hash, digest):
        return None
    return api_key


def touch_last_used(api_key: ApiKey) -> None:
    now = timezone.now()
    ApiKey.objects.filter(
        Q(last_used_at__isnull=True) | Q(last_used_at__lt=now - LAST_USED_RESOLUTION),
        pk=api_key.pk,
    ).update(last_used_at=now)
