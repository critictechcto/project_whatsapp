"""Meta media ids per sending number for an uploaded file. Additive and nullable."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("inbox", "0005_message_order_placed_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="mediaasset",
            name="meta_uploads",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
