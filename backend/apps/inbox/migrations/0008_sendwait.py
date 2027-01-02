"""A new small table for messages waiting after Meta's 130429 (throughput reached). CreateModel
only: the messages table is not changed, and old code never reads the new table.

- ``lock_timeout``: adding a foreign key takes a short lock on the referenced tables
  (``inbox_message``, ``tenants_workspace``), which waits behind long transactions and blocks
  writes while it waits. ``SET LOCAL`` lasts until this migration's transaction ends (the
  migration is atomic), so if the lock isn't free within 5 seconds the migration fails and the
  deploy stops instead of holding up sending; run it again.
- The two foreign keys are added here with ON DELETE CASCADE (the model has
  ``db_constraint=False``, so Django adds none of its own): code that doesn't know this table,
  such as the previous release during a deploy or after a rollback, can still delete a message
  or a workspace. DEFERRABLE INITIALLY DEFERRED, like Django's own foreign keys.
"""

import uuid

import django.db.models.deletion
from django.db import migrations, models

FOREIGN_KEYS = """
ALTER TABLE inbox_sendwait
    ADD CONSTRAINT inbox_sendwait_message_id_fk_cascade
    FOREIGN KEY (message_id) REFERENCES inbox_message (id)
    ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE inbox_sendwait
    ADD CONSTRAINT inbox_sendwait_workspace_id_fk_cascade
    FOREIGN KEY (workspace_id) REFERENCES tenants_workspace (id)
    ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("inbox", "0007_message_template_sent_index"),
        ("tenants", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '5s';", reverse_sql=migrations.RunSQL.noop),
        migrations.CreateModel(
            name="SendWait",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("first_limited_at", models.DateTimeField()),
                ("deadline", models.DateTimeField()),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("next_attempt_at", models.DateTimeField()),
                ("lease_until", models.DateTimeField(blank=True, null=True)),
                ("held_since", models.DateTimeField(blank=True, null=True)),
                (
                    "message",
                    models.OneToOneField(
                        db_constraint=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="send_wait",
                        to="inbox.message",
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        db_constraint=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="%(app_label)s_%(class)s_set",
                        to="tenants.workspace",
                    ),
                ),
            ],
            options={
                "ordering": ("-created_at",),
                "get_latest_by": "created_at",
                "abstract": False,
                "indexes": [
                    models.Index(fields=["next_attempt_at"], name="inbox_sendwait_next_idx")
                ],
            },
        ),
        migrations.RunSQL(FOREIGN_KEYS, reverse_sql=migrations.RunSQL.noop),
    ]
