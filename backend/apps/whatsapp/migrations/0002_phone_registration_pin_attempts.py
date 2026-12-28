from django.db import migrations, models

import common.fields


class Migration(migrations.Migration):
    """Additive, and every new column can be left out of an INSERT by code that predates it
    (a rolling deploy): ``pending_pin`` has a database default, the other two are nullable."""

    dependencies = [
        ("whatsapp", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="phonenumber",
            name="pending_pin",
            field=common.fields.EncryptedTextField(blank=True, db_default="", default=""),
        ),
        migrations.AddField(
            model_name="phonenumber",
            name="registration_attempts",
            field=models.JSONField(blank=True, default=list, null=True),
        ),
        migrations.AddField(
            model_name="phonenumber",
            name="last_error_code",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
