from django.db import migrations, models


class Migration(migrations.Migration):
    """Additive and nullable: code that predates the column still inserts and updates numbers
    during a rolling deploy."""

    dependencies = [
        ("whatsapp", "0002_phone_registration_pin_attempts"),
    ]

    operations = [
        migrations.AddField(
            model_name="phonenumber",
            name="messaging_limit_updated_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
