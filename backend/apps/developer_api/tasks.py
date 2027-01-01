"""Developer API Celery tasks."""

from datetime import datetime
from zoneinfo import ZoneInfo

from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model

from apps.tenants.models import Membership
from common.mail import send_or_retry
from common.roles import Role

from . import services
from .models import ApiKey

MAX_NAME_IN_EMAIL = 150


def _one_line(text: str) -> str:
    """User-chosen text for an email: one line, so a name can't add lines of its own to the
    plain text version (the HTML version escapes it)."""
    return " ".join((text or "").split())[:MAX_NAME_IN_EMAIL]


def _local_time(moment: datetime, time_zone: str) -> str:
    try:
        zone = ZoneInfo(time_zone)
    except (KeyError, ValueError):
        zone = ZoneInfo(settings.TIME_ZONE)
    return f"{moment.astimezone(zone):%d %b %Y, %H:%M} ({zone.key})"


@shared_task(bind=True, name="developer_api.send_key_notice")
def send_key_notice(
    self, *, key_id: str, action: str, actor_id: str | None, recipient_id: str, at: str
) -> bool:
    """Tell one owner or admin that an API key was created or cancelled: the key's name and
    prefix, who and when. Never the key. Skipped when the person is no longer an owner or admin."""
    api_key = ApiKey.objects.select_related("workspace").filter(pk=key_id).first()
    users = get_user_model().objects
    recipient = users.filter(pk=recipient_id, is_active=True).first()
    if api_key is None or recipient is None:
        return False
    if not Membership.objects.filter(
        workspace_id=api_key.workspace_id,
        user=recipient,
        role__in=(Role.OWNER, Role.ADMIN),
    ).exists():
        return False
    actor = users.filter(pk=actor_id).first() if actor_id else None
    workspace = api_key.workspace
    send_or_retry(
        self,
        to=recipient.email,
        template="developer_api_key_changed",
        context={
            "workspace": _one_line(workspace.name),
            "action": "cancelled" if action == "cancelled" else "created",
            "key_name": _one_line(api_key.name),
            "key_prefix": api_key.prefix,
            "actor_name": _one_line(actor.full_name) if actor else "",
            "actor_email": actor.email if actor else "",
            "changed_at": _local_time(datetime.fromisoformat(at), workspace.time_zone),
            "email": recipient.email,
            "link": f"{settings.FRONTEND_URL.rstrip('/')}/app/w/{workspace.pk}/developer",
        },
        idempotency_key=f"api-key:{api_key.pk}:{action}:{recipient.pk}",
        retry_kwargs={
            "key_id": key_id,
            "action": action,
            "actor_id": actor_id,
            "recipient_id": recipient_id,
            "at": at,
        },
    )
    return True


@shared_task(name="developer_api.prune_requests")
def prune_requests() -> dict:
    """The daily clean-up of the request log (services.prune)."""
    return services.prune()
