"""Partial index for the messaging limit estimate (template messages Meta accepted, by send
time). Built with CREATE INDEX CONCURRENTLY, so writes to the live table aren't blocked while
``migrate`` runs before the deploy; old code is unaffected (an index only)."""

from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("inbox", "0006_mediaasset_meta_uploads"),
    ]

    operations = [
        AddIndexConcurrently(
            model_name="message",
            index=models.Index(
                condition=models.Q(direction="outbound", type="template", wamid__isnull=False),
                fields=["workspace", "sent_at"],
                name="inbox_msg_tmpl_sent_idx",
            ),
        ),
    ]
