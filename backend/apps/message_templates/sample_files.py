"""Review samples kept as workspace files, so senders can choose "Use the template's picture".

Choices (``docs/contracts/template-media.md``, "Stored samples"):

- Keeping: after Meta accepts a sample, a private copy is stored as an inbox ``MediaAsset`` of the
  workspace and marked with a ``SampleFile``. The upload answers its id; a template links it when
  it is saved with ``sample_media_id``. Failing to keep the copy never fails the upload.
- Linking: only a file of the template's own workspace, of the kind its header needs (the sample
  types: JPG/PNG, MP4, PDF). A header that is no longer a picture, video or document unlinks it.
- Replacing or removing a sample, editing, duplicating (the copy links the same file), deleting a
  template and Meta's sync only ever unlink: no template action deletes a file, because
  campaigns, rules, flows, store settings and sent messages may use it.
- Clean-up: ``sweep_unused`` (daily) deletes sample files older than ``KEEP_UNSAVED_FOR`` that no
  template links and that no app reports in use (``services.media_in_use``). If any check fails,
  nothing of that workspace is deleted.
- Limits: sample caps (5 MB pictures, 16 MB videos and PDFs) are within the sending caps (5, 16
  and 100 MB) and the types are header types, so every stored sample can be sent.
"""

import logging
from collections import defaultdict
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.inbox import services as inbox_services

from . import services
from .models import MessageTemplate, SampleFile

logger = logging.getLogger(__name__)

KEEP_UNSAVED_FOR = timedelta(days=7)


def keep(*, workspace, upload, mime_type: str, uploaded_by=None):
    """Store a private copy of an accepted sample; returns the file, or None if it couldn't."""
    upload.seek(0)
    asset = None
    try:
        asset = inbox_services.store_media_file(
            workspace=workspace,
            upload=upload,
            mime_type=mime_type,
            file_name=upload.name,
            uploaded_by=uploaded_by,
        )
        SampleFile.objects.create(workspace=workspace, asset=asset, uploaded_by=uploaded_by)
    except Exception:
        # Meta already has the sample, so the template can still be reviewed; only the button
        # to reuse the file in senders is missing.
        logger.exception("Could not keep a template sample for workspace %s", workspace.pk)
        if asset is not None and asset.pk:
            inbox_services.delete_media_file(asset)
        return None
    return asset


def sweep_unused(*, now=None, keep_for: timedelta = KEEP_UNSAVED_FOR) -> int:
    """Delete sample files never saved with a template (or unlinked since) and used nowhere."""
    now = now or timezone.now()
    linked = MessageTemplate.objects.filter(sample_media__isnull=False).values("sample_media_id")
    stale = (
        SampleFile.objects.filter(created_at__lt=now - keep_for)
        .exclude(asset_id__in=linked)
        .select_related("asset")
    )
    by_workspace: dict = defaultdict(list)
    for sample in stale.iterator():
        by_workspace[sample.workspace_id].append(sample)

    deleted = 0
    for workspace_id, rows in by_workspace.items():
        in_use = services.media_ids_in_use(workspace_id, {str(row.asset_id) for row in rows})
        if in_use is None:
            continue
        for row in rows:
            if str(row.asset_id) in in_use:
                continue
            with transaction.atomic():
                # Linked since the list was read: keep it.
                if MessageTemplate.objects.filter(sample_media_id=row.asset_id).exists():
                    continue
                inbox_services.delete_media_file(row.asset)
            deleted += 1
    if deleted:
        logger.info("Deleted %s unused template sample files", deleted)
    return deleted
