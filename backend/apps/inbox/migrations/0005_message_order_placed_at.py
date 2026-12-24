"""``Message.order_placed_at``: marks a buyer update about an order placed before the workspace's
access ended (docs/contracts/billing-paid-trial.md, "When access ends")."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("inbox", "0004_message_workspace_created_index"),
    ]

    operations = [
        migrations.AddField(
            model_name="message",
            name="order_placed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
