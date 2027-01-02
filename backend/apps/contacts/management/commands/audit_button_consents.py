"""``manage.py audit_button_consents``: a read-only report of past WhatsApp-button opt-ins that
don't answer an opt-in request UpChatz sent (see :mod:`apps.contacts.consent_audit`)."""

import uuid

from django.core.management.base import BaseCommand, CommandError

from apps.contacts.consent_audit import MATCHED, STATUSES, audit_button_consents


class Command(BaseCommand):
    help = (
        "Check every marketing opt-in recorded from a WhatsApp button against the opt-in request "
        "it answered, and print counts and consent event ids per workspace. Read-only: no "
        "consent or contact is changed. Prints ids only, no names or numbers."
    )

    def add_arguments(self, parser):
        parser.add_argument("--workspace", help="Only this workspace id.")

    def handle(self, *args, **options):
        workspace_id = options.get("workspace")
        if workspace_id:
            try:
                workspace_id = uuid.UUID(str(workspace_id))
            except ValueError as exc:
                raise CommandError("--workspace must be a workspace id.") from exc
        results = audit_button_consents(workspace_id)
        total = sum(audit.total for audit in results.values())
        unmatched = sum(audit.total - audit.counts[MATCHED] for audit in results.values())
        self.stdout.write(
            f"Button opt-ins checked: {total} in {len(results)} workspace(s); "
            f"{unmatched} without a matching opt-in request."
        )
        for workspace, audit in sorted(results.items()):
            counts = ", ".join(f"{status} {audit.counts[status]}" for status in STATUSES)
            style = (
                self.style.WARNING if audit.total - audit.counts[MATCHED] else self.style.SUCCESS
            )
            self.stdout.write(style(f"Workspace {workspace}: {audit.total} ({counts})"))
            for status in STATUSES:
                ids = audit.unmatched.get(status)
                if ids:
                    self.stdout.write(f"  {status}: {' '.join(ids)}")
