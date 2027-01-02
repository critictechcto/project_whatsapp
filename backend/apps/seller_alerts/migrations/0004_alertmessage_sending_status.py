# Adds the ``sending`` choice to AlertMessage.status: choices only, so no SQL runs.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('seller_alerts', '0003_new_booking_alert'),
    ]

    operations = [
        migrations.AlterField(
            model_name='alertmessage',
            name='status',
            field=models.CharField(choices=[('queued', 'Queued'), ('sending', 'Sending'), ('sent', 'Sent'), ('delivered', 'Delivered'), ('read', 'Read'), ('failed', 'Failed')], default='queued', max_length=16),
        ),
    ]
