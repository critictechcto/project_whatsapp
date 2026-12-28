"""Review samples kept as workspace files ("Use the template's picture" in senders).

Covers keeping the copy at upload, linking it to a template (draft, edit, replace, remove,
duplicate, delete, sync), tenant isolation, sendability and the clean-up of unused copies.
"""

import uuid
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.automations.factories import AutomationRuleFactory, FlowFactory, FlowVersionFactory
from apps.campaigns.factories import CampaignFactory
from apps.inbox import sending
from apps.inbox.factories import ConversationFactory, MediaAssetFactory, MessageFactory
from apps.inbox.models import MediaAsset
from apps.message_templates import sample_files, services, tasks
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate, SampleFile
from apps.message_templates.schedules import BEAT_SCHEDULE
from apps.orders.factories import StoreSettingsFactory
from common.roles import Role

pytestmark = pytest.mark.django_db

UPLOAD_URL = reverse("message_templates:template-media-sample-list")
LIST_URL = reverse("message_templates:template-list")

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"\x00" * 64
LATER = timedelta(days=8)


@pytest.fixture(autouse=True)
def _clear_throttles():
    cache.clear()
    yield
    cache.clear()


def detail_url(template) -> str:
    return reverse("message_templates:template-detail", args=[template.pk])


def image_components(handle="4::aW1h"):
    return [
        {"type": "HEADER", "format": "IMAGE", "example": {"header_handle": [handle]}},
        {"type": "BODY", "text": "Our Diwali hampers are here."},
    ]


TEXT_COMPONENTS = [
    {"type": "HEADER", "format": "TEXT", "text": "Diwali offer"},
    {"type": "BODY", "text": "Our Diwali hampers are here."},
]


def stored(workspace, content=PNG, *, mime_type="image/png", name="hamper.png", sample=True):
    """A stored file, marked as a review sample unless ``sample=False``."""
    asset = MediaAssetFactory(
        workspace=workspace,
        file=ContentFile(content, name="stored.bin"),
        mime_type=mime_type,
        file_name=name,
        size=len(content),
    )
    if sample:
        SampleFile.objects.create(workspace=workspace, asset=asset)
    return asset


def upload_sample(client, waba, content=PNG, name="hamper.png", content_type="image/png"):
    file = SimpleUploadedFile(name, content, content_type=content_type)
    return client.post(
        UPLOAD_URL,
        {"waba": str(waba.pk), "header_format": "IMAGE", "file": file},
        format="multipart",
    )


def create_template(client, waba, *, sample_id=None, components=None, name="diwali_hampers"):
    body = {
        "waba": str(waba.pk),
        "name": name,
        "language": "en",
        "category": "MARKETING",
        "components": components or image_components(),
    }
    if sample_id is not None:
        body["sample_media_id"] = str(sample_id)
    return client.post(LIST_URL, body, format="json")


# --- Keeping the copy -----------------------------------------------------------------------------


def test_upload_keeps_a_private_copy(auth_client, waba, fake_graph, workspace):
    response = upload_sample(auth_client(Role.ADMIN), waba)

    assert response.status_code == 201, response.content
    body = response.json()
    asset = MediaAsset.objects.get(pk=body["media_id"])
    assert asset.workspace == workspace
    assert (asset.mime_type, asset.file_name, asset.size) == ("image/png", "hamper.png", len(PNG))
    assert "hamper" not in asset.file.name  # stored under a random name
    with asset.file.open("rb") as handle:
        assert handle.read() == PNG
    sample = SampleFile.objects.get(asset=asset)
    assert sample.workspace == workspace
    assert sample.uploaded_by is not None
    assert body["file_name"] == "hamper.png"


def test_upload_succeeds_when_the_copy_cannot_be_kept(auth_client, waba, fake_graph, monkeypatch):
    def broken(**kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(sample_files.inbox_services, "store_media_file", broken)

    response = upload_sample(auth_client(Role.ADMIN), waba)

    assert response.status_code == 201, response.content
    assert response.json()["media_id"] is None
    assert response.json()["header_handle"]
    assert not SampleFile.objects.exists()


# --- Linking --------------------------------------------------------------------------------------


def test_a_draft_links_its_sample_and_shows_it(auth_client, waba, workspace):
    asset = stored(workspace)

    response = create_template(auth_client(Role.ADMIN), waba, sample_id=asset.pk)

    assert response.status_code == 201, response.content
    assert response.json()["sample_media"] == {
        "id": str(asset.pk),
        "file_name": "hamper.png",
        "mime_type": "image/png",
        "size": len(PNG),
    }
    assert "sample_media_id" not in response.json()
    assert MessageTemplate.objects.get(pk=response.json()["id"]).sample_media == asset


def test_templates_without_a_kept_sample_show_null(auth_client, waba):
    template = MessageTemplateFactory(waba=waba, components=image_components())

    response = auth_client(Role.VIEWER).get(detail_url(template))

    assert response.status_code == 200
    assert response.json()["sample_media"] is None


def test_another_workspaces_file_never_links(auth_client, waba, other_workspace):
    foreign = stored(other_workspace)

    response = create_template(auth_client(Role.ADMIN), waba, sample_id=foreign.pk)

    # The id resolves to no file of this workspace, which is the same as no sample.
    assert response.status_code == 201, response.content
    assert response.json()["sample_media"] is None
    assert MessageTemplate.objects.get(pk=response.json()["id"]).sample_media is None


def test_a_file_deleted_meanwhile_unlinks_instead_of_failing(auth_client, waba, workspace):
    client = auth_client(Role.ADMIN)
    asset = stored(workspace)
    template_id = create_template(client, waba, sample_id=asset.pk).json()["id"]
    gone_id = stored(workspace).pk
    MediaAsset.objects.filter(pk=gone_id).delete()

    response = client.patch(
        reverse("message_templates:template-detail", args=[template_id]),
        {"sample_media_id": str(gone_id)},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["sample_media"] is None


def test_save_unlinks_a_file_deleted_after_it_was_checked(waba, workspace):
    asset = stored(workspace)
    template = MessageTemplateFactory(waba=waba, components=image_components())
    MediaAsset.objects.filter(pk=asset.pk).delete()  # the clean-up won the race

    services.update_template(template, sample_media=asset)

    template.refresh_from_db()
    assert template.sample_media is None


def test_only_the_name_constraint_becomes_already_exists(waba, monkeypatch):
    from django.db import IntegrityError
    from rest_framework.exceptions import ValidationError

    template = MessageTemplateFactory(waba=waba)

    def clash(*args, **kwargs):
        raise IntegrityError(f'duplicate key violates "{services.NAME_LANGUAGE_CONSTRAINT}"')

    monkeypatch.setattr(MessageTemplate, "save", clash)
    with pytest.raises(ValidationError):
        services._save(template)

    def other(*args, **kwargs):
        raise IntegrityError('violates foreign key constraint "some_other_fk"')

    monkeypatch.setattr(MessageTemplate, "save", other)
    with pytest.raises(IntegrityError):
        services._save(template)


def test_a_file_of_the_wrong_kind_is_refused(auth_client, waba, workspace):
    pdf = stored(workspace, PDF, mime_type="application/pdf", name="price-list.pdf")

    response = create_template(auth_client(Role.ADMIN), waba, sample_id=pdf.pk)

    assert response.status_code == 400, response.content
    assert response.json()["error"]["details"]["sample_media_id"] == [
        "This file doesn't fit the header's type."
    ]


def test_service_refuses_a_foreign_file_even_without_the_serializer(waba, other_workspace):
    from rest_framework.exceptions import ValidationError

    foreign = stored(other_workspace)

    with pytest.raises(ValidationError):
        services.create_draft(
            workspace=waba.workspace,
            waba=waba,
            name="diwali_hampers",
            language="en",
            category="MARKETING",
            components=image_components(),
            sample_media=foreign,
        )


def test_a_text_header_keeps_no_sample(auth_client, waba, workspace):
    asset = stored(workspace)

    response = create_template(
        auth_client(Role.ADMIN), waba, sample_id=asset.pk, components=TEXT_COMPONENTS
    )

    assert response.status_code == 201, response.content
    assert response.json()["sample_media"] is None


def test_edit_replace_and_remove_only_unlink(auth_client, waba, workspace):
    client = auth_client(Role.ADMIN)
    first, second = stored(workspace), stored(workspace, name="hamper-2.png")
    template_id = create_template(client, waba, sample_id=first.pk).json()["id"]
    template = MessageTemplate.objects.get(pk=template_id)

    # An edit that doesn't mention the sample keeps it.
    response = client.patch(detail_url(template), {"category": "UTILITY"}, format="json")
    assert response.json()["sample_media"]["id"] == str(first.pk)

    # Replacing links the new file; the old one is kept.
    response = client.patch(
        detail_url(template),
        {"components": image_components("4::bmV3"), "sample_media_id": str(second.pk)},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["sample_media"]["id"] == str(second.pk)
    assert MediaAsset.objects.filter(pk=first.pk).exists()

    # Removing unlinks it; the file is kept.
    response = client.patch(detail_url(template), {"sample_media_id": None}, format="json")
    assert response.json()["sample_media"] is None
    assert MediaAsset.objects.filter(pk=second.pk).exists()


def test_changing_the_header_to_text_unlinks_the_sample(auth_client, waba, workspace):
    client = auth_client(Role.ADMIN)
    asset = stored(workspace)
    template_id = create_template(client, waba, sample_id=asset.pk).json()["id"]

    response = client.patch(
        reverse("message_templates:template-detail", args=[template_id]),
        {"components": TEXT_COMPONENTS},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["sample_media"] is None
    assert MediaAsset.objects.filter(pk=asset.pk).exists()


def test_duplicates_share_the_file_and_deleting_one_keeps_it(auth_client, waba, workspace):
    client = auth_client(Role.ADMIN)
    asset = stored(workspace)
    first = create_template(client, waba, sample_id=asset.pk).json()["id"]
    copy = create_template(client, waba, sample_id=asset.pk, name="diwali_hampers_copy").json()

    assert copy["sample_media"]["id"] == str(asset.pk)
    response = client.delete(reverse("message_templates:template-detail", args=[first]))

    assert response.status_code == 204
    assert MediaAsset.objects.filter(pk=asset.pk).exists()
    assert MessageTemplate.objects.get(pk=copy["id"]).sample_media == asset


def test_deleting_a_template_never_deletes_its_file(auth_client, waba, workspace):
    asset = stored(workspace)
    template = MessageTemplateFactory(waba=waba, components=image_components(), sample_media=asset)

    response = auth_client(Role.ADMIN).delete(detail_url(template))

    assert response.status_code == 204
    assert MediaAsset.objects.filter(pk=asset.pk).exists()


def test_sync_keeps_a_fitting_sample_and_unlinks_one_that_no_longer_fits(waba, workspace):
    asset = stored(workspace)
    template = MessageTemplateFactory(
        waba=waba, components=image_components(), sample_media=asset, meta_template_id="111"
    )
    now = timezone.now()
    item = {"id": "111", "name": template.name, "language": "en", "status": "APPROVED"}

    services._upsert_from_meta(waba, "111", {**item, "components": image_components()}, now)
    template.refresh_from_db()
    assert template.sample_media == asset

    services._upsert_from_meta(waba, "111", {**item, "components": TEXT_COMPONENTS}, now)
    template.refresh_from_db()
    assert template.sample_media is None
    assert MediaAsset.objects.filter(pk=asset.pk).exists()


def test_templates_new_from_meta_have_no_sample(waba):
    item = {"name": "from_meta", "language": "en", "status": "APPROVED"}

    services._upsert_from_meta(
        waba, "222", {**item, "components": image_components()}, timezone.now()
    )

    assert MessageTemplate.objects.get(meta_template_id="222").sample_media is None


@pytest.mark.parametrize(
    ("header_format", "content", "mime_type", "kind"),
    [
        ("IMAGE", PNG, "image/png", "image"),
        ("IMAGE", b"\xff\xd8\xff" + b"\x00" * 8, "image/jpeg", "image"),
        ("VIDEO", b"\x00" * 16, "video/mp4", "video"),
        ("DOCUMENT", PDF, "application/pdf", "document"),
    ],
)
def test_every_kept_sample_type_can_be_sent(
    waba, workspace, header_format, content, mime_type, kind
):
    # Sample caps (5 MB pictures, 16 MB videos and PDFs) are within the sending caps too.
    asset = stored(workspace, content, mime_type=mime_type, name="sample")
    template = MessageTemplateFactory(
        waba=waba,
        status=MessageTemplate.Status.APPROVED,
        components=[
            {"type": "HEADER", "format": header_format},
            {"type": "BODY", "text": "Hello"},
        ],
    )

    assert sending.check_header_media(workspace, template, asset) == kind


# --- Clean-up -------------------------------------------------------------------------------------


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """``with commit():`` runs on_commit callbacks (the storage deletes) when the block exits."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


def sweep():
    return sample_files.sweep_unused(now=timezone.now() + LATER)


def gone(asset) -> bool:
    return not MediaAsset.objects.filter(pk=asset.pk).exists()


def test_sweep_deletes_old_unsaved_samples_only(workspace, commit):
    unsaved = stored(workspace)
    linked = stored(workspace)
    MessageTemplateFactory(
        waba__workspace=workspace, components=image_components(), sample_media=linked
    )
    plain_upload = stored(workspace, sample=False)  # an inbox upload, not a sample
    name = unsaved.file.name

    with commit():
        assert sweep() == 1

    assert gone(unsaved)
    assert not SampleFile.objects.filter(asset_id=unsaved.pk).exists()
    assert not unsaved.file.storage.exists(name)
    assert not gone(linked)
    assert not gone(plain_upload)


def test_sweep_keeps_recent_samples(workspace):
    recent = stored(workspace)

    assert sample_files.sweep_unused() == 0
    assert not gone(recent)


def test_sweep_keeps_files_any_app_still_uses(workspace):
    in_campaign, in_rule, in_draft, in_version, in_store, in_message = (
        stored(workspace) for _ in range(6)
    )
    CampaignFactory(
        phone_number__workspace=workspace,
        phone_number__waba__workspace=workspace,
        variable_mapping={"header": {"source": "media", "value": str(in_campaign.pk)}},
    )
    AutomationRuleFactory(
        workspace=workspace,
        actions=[{"type": "send_template", "config": {"header_media_id": str(in_rule.pk)}}],
    )
    graph = {
        "nodes": [{"id": "send", "type": "send_message", "config": {"media_id": str(in_draft.pk)}}],
        "edges": [],
    }
    old_graph = {
        "nodes": [
            {"id": "t", "type": "send_template", "config": {"header_media_id": str(in_version.pk)}}
        ],
        "edges": [],
    }
    flow = FlowFactory(workspace=workspace, draft_graph=graph)
    FlowVersionFactory(flow=flow, graph=old_graph)
    StoreSettingsFactory(workspace=workspace, template_header_media={"shipped": str(in_store.pk)})
    MessageFactory(conversation=ConversationFactory(workspace=workspace), media_asset=in_message)
    unused = stored(workspace)

    assert sweep() == 1

    assert gone(unused)
    for asset in (in_campaign, in_rule, in_draft, in_version, in_store, in_message):
        assert not gone(asset)


def test_a_failing_check_keeps_that_workspaces_files(workspace, other_workspace):
    mine, theirs = stored(workspace), stored(other_workspace)

    def broken(sender, workspace_id, asset_ids, **kwargs):
        if workspace_id == workspace.pk:
            raise RuntimeError("check failed")
        return set()

    services.media_in_use.connect(broken, dispatch_uid="test.broken")
    try:
        assert sweep() == 1
    finally:
        services.media_in_use.disconnect(dispatch_uid="test.broken")

    assert not gone(mine)
    assert gone(theirs)


def test_sweep_checks_are_workspace_scoped(workspace, other_workspace):
    # Another workspace's campaign mentioning the id doesn't keep this workspace's file.
    asset = stored(workspace)
    CampaignFactory(
        phone_number__workspace=other_workspace,
        phone_number__waba__workspace=other_workspace,
        variable_mapping={"header": {"source": "media", "value": str(asset.pk)}},
    )

    assert sweep() == 1
    assert gone(asset)


def test_sweep_task_and_daily_schedule(workspace):
    stored(workspace)

    assert tasks.sweep_unused_samples.delay().get() == 0  # nothing is a week old yet
    entry = BEAT_SCHEDULE["message_templates.sweep_unused_samples"]
    assert entry["task"] == tasks.sweep_unused_samples.name


def test_stored_files_are_deleted_only_after_commit(workspace, django_capture_on_commit_callbacks):
    asset = stored(workspace)
    name = asset.file.name

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        assert sweep() == 1
        assert asset.file.storage.exists(name)  # the row is gone, the file waits for the commit

    assert len(callbacks) == 1
    callbacks[0]()
    assert not asset.file.storage.exists(name)


@pytest.mark.parametrize("form", ["upper", "hex", "braces", "urn"])
def test_ids_in_any_form_a_sender_accepts_count_as_used(form):
    asset_id = "9c4f2a10-6b3d-4e8a-9f21-5d7e0c1b2a01"
    written = {
        "upper": asset_id.upper(),
        "hex": uuid.UUID(asset_id).hex,
        "braces": "{" + asset_id + "}",
        "urn": f"urn:uuid:{asset_id}",
    }[form]

    assert services.ids_mentioned([{"config": {"media_id": written}}], {asset_id}) == {asset_id}
    assert services.ids_mentioned([{"config": {"media_id": "not-a-file"}}], {asset_id}) == set()


def test_sweep_keeps_files_written_in_another_form(workspace):
    in_flow, in_campaign = stored(workspace), stored(workspace)
    graph = {
        "nodes": [
            {
                "id": "t",
                "type": "send_template",
                "config": {"header_media_id": str(in_flow.pk).upper()},
            }
        ],
        "edges": [],
    }
    FlowFactory(workspace=workspace, draft_graph=graph)
    CampaignFactory(
        phone_number__waba__workspace=workspace,
        variable_mapping={"header": {"source": "media", "value": in_campaign.pk.hex}},
    )

    assert sweep() == 0
    assert not gone(in_flow)
    assert not gone(in_campaign)


def test_sweep_works_in_batches_and_files_in_use_do_not_block(workspace, monkeypatch):
    monkeypatch.setattr(sample_files, "SWEEP_BATCH", 1)
    monkeypatch.setattr(sample_files, "SWEEP_MAX_BATCHES", 2)
    in_use = stored(workspace)
    AutomationRuleFactory(
        workspace=workspace,
        actions=[{"type": "send_template", "config": {"header_media_id": str(in_use.pk)}}],
    )
    first, second = stored(workspace), stored(workspace)
    SampleFile.objects.filter(asset=in_use).update(created_at=timezone.now() - timedelta(hours=3))
    SampleFile.objects.filter(asset=first).update(created_at=timezone.now() - timedelta(hours=2))
    SampleFile.objects.filter(asset=second).update(created_at=timezone.now() - timedelta(hours=1))

    assert sweep() == 1  # two batches: the file in use, then the first unused one
    assert not gone(in_use)
    assert gone(first)
    assert not gone(second)

    assert sweep() == 1
    assert gone(second)


def test_a_workspace_keeps_a_limited_number_of_unsaved_copies(
    auth_client, waba, workspace, fake_graph, monkeypatch
):
    monkeypatch.setattr(sample_files, "MAX_UNSAVED_SAMPLES", 2)
    client = auth_client(Role.ADMIN)
    old = stored(workspace)
    SampleFile.objects.filter(asset=old).update(created_at=timezone.now() - LATER)
    linked = stored(workspace)
    MessageTemplateFactory(waba=waba, components=image_components(), sample_media=linked)

    # Old and linked copies don't count: two more may be kept.
    kept = [upload_sample(client, waba).json()["media_id"] for _ in range(2)]
    over = upload_sample(client, waba)

    assert all(kept)
    assert over.status_code == 201, over.content
    assert over.json()["media_id"] is None  # Meta still got the sample; senders show no button
    assert over.json()["header_handle"]
    assert sample_files.unsaved_count(workspace) == 2
