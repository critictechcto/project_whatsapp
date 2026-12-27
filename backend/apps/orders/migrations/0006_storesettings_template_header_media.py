"""Header files for order and booking update templates with a picture, video or document header.
Additive and nullable: safe while older code is still running."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0005_order_placed_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="storesettings",
            name="template_header_media",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
