"""Give subscriptions already retrying a failed charge (``pending`` after Razorpay activated
them) the fixed payment grace that new retries get, so the hourly task can end them. Rows that
are only an open checkout (never activated) are left alone. Idempotent: only rows without a
grace are changed."""

from datetime import timedelta

from django.db import migrations
from django.utils import timezone

PAYMENT_GRACE = timedelta(days=4)


def backfill(apps, schema_editor):
    Subscription = apps.get_model("billing", "Subscription")
    now = timezone.now()
    Subscription.objects.filter(
        status="pending", payment_grace_ends_at__isnull=True, activated_at__isnull=False
    ).update(payment_grace_ends_at=now + PAYMENT_GRACE, updated_at=now)


class Migration(migrations.Migration):
    dependencies = [("billing", "0016_stray_payments_last_charge")]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
