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
  template links and that no app reports in use (``services.media_in_use``), oldest first, in
  batches of ``SWEEP_BATCH`` (at most ``SWEEP_MAX_BATCHES`` a run; files still in use don't block
  the ones after them). If any check fails, nothing of that workspace is deleted.
  Each file's row is locked and the link checked again before it is deleted, and the stored file is
  removed only after the deletion commits.
- Cap: a workspace keeps at most ``MAX_UNSAVED_SAMPLES`` recent unsaved copies; past that, uploads
  still reach Meta but keep no copy (``media_id`` null, so senders show no button).
- Limits: sample caps (5 MB pictures, 16 MB videos and PDFs) are within the sending caps (5, 16
  and 100 MB) and the types are header types, so every stored sample can be sent.
"""

import logging
from collections import defaultdict
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.inbox import services as inbox_services
from apps.inbox.models import MediaAsset

from . import services
from .models import MessageTemplate, SampleFile

logger = logging.getLogger(__name__)

KEEP_UNSAVED_FOR = timedelta(days=7)
# Recent copies never saved with a template, per workspace, before uploads stop keeping one.
MAX_UNSAVED_SAMPLES = 50
# Sample files looked at per batch (oldest first), and batches per clean-up run; the rest wait
# for the next run.
SWEEP_BATCH = 500
SWEEP_MAX_BATCHES = 20


def _linked_asset_ids():
    return MessageTemplate.objects.filter(sample_media__isnull=False).values("sample_media_id")


def unsaved_count(workspace, *, now=None) -> int:
    """Recent sample copies of the workspace that no template links."""
    now = now or timezone.now()
    return (
        SampleFile.objects.filter(workspace=workspace, created_at__gte=now - KEEP_UNSAVED_FOR)
        .exclude(asset_id__in=_linked_asset_ids())
        .count()
    )


def keep(*, workspace, upload, mime_type: str, uploaded_by=None):
    """Store a private copy of an accepted sample; returns the file, or None if it couldn't or
    the workspace already has ``MAX_UNSAVED_SAMPLES`` unsaved copies."""
    if unsaved_count(workspace) >= MAX_UNSAVED_SAMPLES:
        logger.info("Workspace %s has too many unsaved samples; this one isn't kept", workspace.pk)
        return None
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
    stale = (
        SampleFile.objects.filter(created_at__lt=now - keep_for)
        .exclude(asset_id__in=_linked_asset_ids())
        .order_by("created_at", "id")
    )
    deleted = 0
    after = None
    for _ in range(SWEEP_MAX_BATCHES):
        page = stale
        if after is not None:
            page = page.filter(
                Q(created_at__gt=after.created_at) | Q(created_at=after.created_at, id__gt=after.pk)
            )
        rows = list(page[:SWEEP_BATCH])
        if not rows:
            break
        deleted += _sweep_batch(rows)
        after = rows[-1]
    if deleted:
        logger.info("Deleted %s unused template sample files", deleted)
    return deleted


def _sweep_batch(rows) -> int:
    by_workspace: dict = defaultdict(list)
    for row in rows:
        by_workspace[row.workspace_id].append(row)
    deleted = 0
    for workspace_id, samples in by_workspace.items():
        in_use = services.media_ids_in_use(workspace_id, {str(row.asset_id) for row in samples})
        if in_use is None:
            continue
        for row in samples:
            if str(row.asset_id) in in_use:
                continue
            with transaction.atomic():
                # Lock the file (a template save locks it too), then check the link again.
                asset = MediaAsset.objects.select_for_update().filter(pk=row.asset_id).first()
                linked = MessageTemplate.objects.filter(sample_media_id=row.asset_id).exists()
                if asset is None or linked:
                    continue
                inbox_services.delete_media_file(asset)
            deleted += 1
    return deleted
