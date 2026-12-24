from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0017_backfill_payment_grace"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscription",
            name="ended_by_admin_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="subscription",
            name="razorpay_cancelled_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
