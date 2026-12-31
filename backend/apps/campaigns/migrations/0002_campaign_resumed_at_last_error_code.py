from django.db import migrations, models


class Migration(migrations.Migration):
    """Additive. Code that predates these columns can still insert and update campaigns during
    a rolling deploy: ``last_error_code`` has a database default and ``resumed_at`` is
    nullable."""

    dependencies = [
        ("campaigns", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="campaign",
            name="resumed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="campaign",
            name="last_error_code",
            field=models.CharField(blank=True, db_default="", default="", max_length=16),
        ),
    ]
