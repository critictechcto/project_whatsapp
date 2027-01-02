import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Additive, on the small campaigns table only. Code that predates these columns can still
    insert campaigns during a rolling deploy: ``resent_from`` and ``resend_dropped`` are nullable
    and ``resend_error_code`` has a database default."""

    dependencies = [
        ("campaigns", "0002_campaign_resumed_at_last_error_code"),
    ]

    operations = [
        migrations.AddField(
            model_name="campaign",
            name="resent_from",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="resends",
                to="campaigns.campaign",
            ),
        ),
        migrations.AddField(
            model_name="campaign",
            name="resend_error_code",
            field=models.CharField(blank=True, db_default="", default="", max_length=64),
        ),
        migrations.AddField(
            model_name="campaign",
            name="resend_dropped",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
