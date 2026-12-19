"""Payments Celery tasks: on-demand link creation, status polling (no webhook needed) and the
email owners get when the gateway account changes."""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.dateparse import parse_datetime

from apps.tenants.models import Workspace
from common.mail import send_or_retry

from . import services
from .exceptions import PaymentAccountInvalid, PaymentAccountMissing, PaymentProviderError
from .models import PaymentAccount

logger = logging.getLogger(__name__)

CREATE_MAX_RETRIES = 5


@shared_task(bind=True, name="payments.create_link", max_retries=CREATE_MAX_RETRIES)
def create_link(
    self,
    workspace_id: str,
    order_id: str,
    reference_id: str,
    amount_paise: int,
    description: str,
    customer_name: str,
    customer_phone_e164: str,
    expire_by: str | datetime,
) -> str | None:
    """Create a payment link (idempotent on ``reference_id``); returns its id, or None."""
    workspace = Workspace.objects.filter(pk=workspace_id).first()
    if workspace is None:
        return None
    if isinstance(expire_by, str):
        expire_by = parse_datetime(expire_by)
    try:
        link = services.create_payment_link(
            workspace=workspace,
            order_id=order_id,
            reference_id=reference_id,
            amount_paise=amount_paise,
            description=description,
            customer_name=customer_name,
            customer_phone_e164=customer_phone_e164,
            expire_by=expire_by,
        )
    except PaymentProviderError as exc:
        if exc.retryable:
            raise self.retry(countdown=min(300, 15 * 2**self.request.retries)) from None
        logger.warning("Payment link %s not created: %s", reference_id, exc)
        return None
    except (PaymentAccountMissing, PaymentAccountInvalid) as exc:
        logger.info("Payment link %s not created: %s", reference_id, exc.detail)
        return None
    return str(link.pk)


ACCOUNT_FIELD_LABELS = {
    "provider": "Payment gateway",
    "mode": "Mode (test or live)",
    "key_id": "Key id (App ID)",
    "key_secret": "Key secret",
    "webhook_secret": "Webhook secret",
}
MAX_NAME_IN_EMAIL = 150


def _one_line(text: str) -> str:
    """User-chosen text for an email: no line breaks, so a name can't add lines of its own to the
    plain text version. The HTML version escapes it."""
    return " ".join((text or "").split())[:MAX_NAME_IN_EMAIL]


def _local_time(moment: datetime, time_zone: str) -> str:
    try:
        zone = ZoneInfo(time_zone)
    except (KeyError, ValueError):
        zone = ZoneInfo(settings.TIME_ZONE)
    return f"{moment.astimezone(zone):%d %b %Y, %H:%M} ({zone.key})"


@shared_task(bind=True, name="payments.send_account_changed_email")
def send_account_changed_email(
    self,
    *,
    workspace_id: str,
    owner_id: str,
    actor_id: str | None,
    action: str,
    fields: list[str],
    provider: str,
    mode: str,
    changed_at: str,
    change_id: str,
) -> bool:
    """Tell one owner that the gateway account was created, updated or deleted: who, when and
    which fields, never a value other than the provider and mode."""
    users = get_user_model().objects
    workspace = Workspace.objects.filter(pk=workspace_id).first()
    owner = users.filter(pk=owner_id).first()
    if workspace is None or owner is None or not owner.is_active:
        return False
    actor = users.filter(pk=actor_id).first() if actor_id else None
    send_or_retry(
        self,
        to=owner.email,
        template="payment_account_changed",
        context={
            "workspace": _one_line(workspace.name),
            "actor_name": _one_line(actor.full_name) if actor else "",
            "actor_email": actor.email if actor else "",
            "action": action,
            "fields": [ACCOUNT_FIELD_LABELS[name] for name in fields],
            "provider": PaymentAccount.Provider(provider).label,
            "mode": PaymentAccount.Mode(mode).label if mode else "Not set",
            "changed_at": _local_time(datetime.fromisoformat(changed_at), workspace.time_zone),
            "email": owner.email,
            "link": f"{settings.FRONTEND_URL.rstrip('/')}/app/w/{workspace.pk}/store/payments",
        },
        idempotency_key=f"payment-account:{change_id}:{owner.pk}",
    )
    return True


@shared_task(name="payments.poll_open_links")
def poll_open_links() -> int:
    return services.poll_due_links()
