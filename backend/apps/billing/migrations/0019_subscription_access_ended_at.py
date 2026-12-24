"""``Subscription.access_ended_at``: when access last ended (docs/contracts/billing-paid-trial.md,
"When access ends"). Rows that have already ended get their last update time, the closest
moment recorded (never earlier than the real end)."""

from django.db import migrations, models
from django.db.models import F

ENDED = ("halted", "cancelled", "expired")


def backfill(apps, schema_editor):
    Subscription = apps.get_model("billing", "Subscription")
    Subscription.objects.filter(status__in=ENDED, access_ended_at__isnull=True).update(
        access_ended_at=F("updated_at")
    )


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0018_admin_end_access"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscription",
            name="access_ended_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
