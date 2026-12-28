import common.fields
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("whatsapp", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="phonenumber",
            name="pending_pin",
            field=common.fields.EncryptedTextField(blank=True),
        ),
        migrations.AddField(
            model_name="phonenumber",
            name="registration_attempts",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="phonenumber",
            name="last_error_code",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
