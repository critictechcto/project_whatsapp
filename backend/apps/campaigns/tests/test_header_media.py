"""Campaigns with a picture, video or document header: one uploaded file for every recipient."""

import pytest
from rest_framework.exceptions import ValidationError

from apps.campaigns import services
from apps.campaigns.models import CampaignRecipient
from apps.campaigns.tasks import send_batch
from apps.inbox.factories import MediaAssetFactory
from apps.inbox.models import MediaAsset
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate

from .conftest import BASE, tag_audience

pytestmark = pytest.mark.django_db


@pytest.fixture
def image_template(number):
    return MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        category=MessageTemplate.Category.MARKETING,
        components=[
            {"type": "HEADER", "format": "IMAGE", "example": {"header_handle": ["4::a"]}},
            {
                "type": "BODY",
                "text": "Hi {{1}}, our Diwali hampers are here.",
                "example": {"body_text": [["Asha"]]},
            },
        ],
    )


def mapping(asset_id, kind="media"):
    return {
        "body": [{"source": "contact_field", "value": "name", "fallback": "there"}],
        "header": {"source": kind, "value": str(asset_id), "fallback": ""},
        "buttons": {},
    }


def body(template, tag, header_mapping):
    return {
        "name": "Diwali hampers",
        "template_id": str(template.pk),
        "audience": tag_audience(tag),
        "variable_mapping": header_mapping,
    }


def test_campaign_saves_an_uploaded_header_file(auth_client, workspace, image_template, tag):
    asset = MediaAssetFactory(workspace=workspace)

    response = auth_client().post(
        f"{BASE}/", body(image_template, tag, mapping(asset.pk)), format="json"
    )

    assert response.status_code == 201, response.content
    assert response.json()["variable_mapping"]["header"] == {
        "source": "media",
        "value": str(asset.pk),
        "fallback": "",
    }


def test_another_workspaces_file_is_refused(auth_client, other_workspace, image_template, tag):
    foreign = MediaAssetFactory(workspace=other_workspace)

    response = auth_client().post(
        f"{BASE}/", body(image_template, tag, mapping(foreign.pk)), format="json"
    )

    assert response.status_code == 400
    details = response.json()["error"]["details"]
    assert details["variable_mapping"]["header"] == [
        "The header file wasn't found. Upload it again."
    ]


def test_a_video_is_refused_for_an_image_header(auth_client, workspace, image_template, tag):
    video = MediaAssetFactory(workspace=workspace, mime_type="video/mp4", file_name="a.mp4")

    response = auth_client().post(
        f"{BASE}/", body(image_template, tag, mapping(video.pk)), format="json"
    )

    assert response.status_code == 400
    assert "needs a picture, but this file is a video" in str(
        response.json()["error"]["details"]["variable_mapping"]["header"]
    )


def test_one_upload_for_the_whole_campaign(
    workspace, number, image_template, tag, make_contact, fake_graph, commit
):
    from apps.campaigns.factories import CampaignFactory

    asset = MediaAssetFactory(workspace=workspace)
    for _ in range(3):
        make_contact()
    campaign = CampaignFactory(
        phone_number=number,
        template=image_template,
        audience=tag_audience(tag),
        variable_mapping=mapping(asset.pk),
    )

    with commit():
        services.launch(campaign, actor=None, scheduled_at=services.UNSET)

    assert len(fake_graph.sent_messages) == 3
    assert len(fake_graph.calls_to("upload_media")) == 1
    asset.refresh_from_db()
    for sent in fake_graph.sent_messages:
        header = next(c for c in sent["template"]["components"] if c["type"] == "header")
        assert header["parameters"][0]["image"]["id"] == asset.meta_media_id


def test_stored_link_mapping_still_sends(
    workspace, number, image_template, tag, make_contact, fake_graph, commit
):
    from apps.campaigns.factories import CampaignFactory

    make_contact()
    campaign = CampaignFactory(
        phone_number=number,
        template=image_template,
        audience=tag_audience(tag),
        variable_mapping=mapping("https://cdn.example.in/diwali.jpg", kind="static"),
    )

    with commit():
        services.launch(campaign, actor=None, scheduled_at=services.UNSET)

    [sent] = fake_graph.sent_messages
    header = next(c for c in sent["template"]["components"] if c["type"] == "header")
    assert header["parameters"][0]["image"] == {"link": "https://cdn.example.in/diwali.jpg"}
    assert fake_graph.calls_to("upload_media") == []


def test_launch_refuses_a_deleted_file(workspace, number, image_template, tag, make_contact):
    from apps.campaigns.factories import CampaignFactory

    asset = MediaAssetFactory(workspace=workspace)
    make_contact()
    campaign = CampaignFactory(
        phone_number=number,
        template=image_template,
        audience=tag_audience(tag),
        variable_mapping=mapping(asset.pk),
    )
    MediaAsset.objects.filter(pk=asset.pk).delete()

    with pytest.raises(ValidationError) as caught:
        services.launch(campaign, actor=None, scheduled_at=services.UNSET)
    assert "Upload it again" in str(caught.value.detail)


def test_file_deleted_after_launch_pauses_the_campaign(
    workspace, number, image_template, tag, make_contact, fake_graph
):
    from apps.campaigns.factories import CampaignFactory
    from apps.campaigns.models import Campaign

    asset = MediaAssetFactory(workspace=workspace)
    make_contact()
    campaign = CampaignFactory(
        phone_number=number,
        template=image_template,
        audience=tag_audience(tag),
        variable_mapping=mapping(asset.pk),
    )
    services.launch(campaign, actor=None, scheduled_at=services.UNSET)
    MediaAsset.objects.filter(pk=asset.pk).delete()

    send_batch.apply(args=[str(campaign.pk)])

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.PAUSED
    assert campaign.last_error == services.HEADER_FILE_MISSING_PAUSED
    recipient = CampaignRecipient.objects.get(campaign=campaign)
    assert recipient.status == CampaignRecipient.Status.PENDING  # not failed: resumable
    assert fake_graph.sent_messages == []


def test_scheduled_campaign_without_its_file_is_paused_at_start(
    workspace, number, image_template, tag, make_contact
):
    from datetime import timedelta

    from django.utils import timezone

    from apps.campaigns.factories import CampaignFactory
    from apps.campaigns.models import Campaign

    asset = MediaAssetFactory(workspace=workspace)
    make_contact()
    campaign = CampaignFactory(
        phone_number=number,
        template=image_template,
        audience=tag_audience(tag),
        variable_mapping=mapping(asset.pk),
    )
    services.launch(campaign, actor=None, scheduled_at=timezone.now() + timedelta(hours=1))
    MediaAsset.objects.filter(pk=asset.pk).delete()
    Campaign.objects.filter(pk=campaign.pk).update(
        scheduled_at=timezone.now() - timedelta(minutes=1)
    )

    assert services.start_scheduled(campaign.pk) is False

    campaign.refresh_from_db()
    assert campaign.status == Campaign.Status.PAUSED
    assert campaign.last_error == services.HEADER_FILE_MISSING_PAUSED
