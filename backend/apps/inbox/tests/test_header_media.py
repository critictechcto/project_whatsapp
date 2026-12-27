"""Template header files (IMAGE, VIDEO, DOCUMENT headers) sent through the one sending path."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.inbox import sending, tasks
from apps.inbox.factories import MediaAssetFactory
from apps.inbox.models import MediaAsset, Message
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.whatsapp.client.errors import GraphAPIError, TransientError
from apps.whatsapp.factories import PhoneNumberFactory
from common.roles import Role

pytestmark = pytest.mark.django_db


def media_template(number, header_format="IMAGE", **kwargs):
    return MessageTemplateFactory(
        waba=number.waba,
        status=MessageTemplate.Status.APPROVED,
        category="UTILITY",
        components=[
            {"type": "HEADER", "format": header_format, "example": {"header_handle": ["4::a"]}},
            {
                "type": "BODY",
                "text": "Hi {{1}}, our Diwali hampers are here.",
                "example": {"body_text": [["Asha"]]},
            },
        ],
        **kwargs,
    )


def send(workspace, contact, content, **kwargs):
    kwargs.setdefault("source", Message.Source.INBOX)
    return sending.send_message(workspace=workspace, contact=contact, content=content, **kwargs)


def header_of(payload):
    return next(c for c in payload["template"]["components"] if c["type"] == "header")


def test_header_file_is_uploaded_to_the_number_and_sent_by_id(
    workspace, contact, number, fake_graph, commit
):
    template = media_template(number)
    asset = MediaAssetFactory(workspace=workspace)

    with commit():
        message = send(
            workspace, contact, sending.TemplateContent(template, ["Asha"], header_media=asset)
        )

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert message.media_asset_id == asset.pk
    [upload] = fake_graph.calls_to("upload_media")
    assert upload.kwargs["phone_number_id"] == number.phone_number_id
    [sent] = fake_graph.sent_messages
    asset.refresh_from_db()
    assert header_of(sent) == {
        "type": "header",
        "parameters": [{"type": "image", "image": {"id": asset.meta_media_id}}],
    }
    # The stored payload keeps the placeholder; Meta's id is only added when sending.
    assert (
        header_of(message.payload)["parameters"][0]["image"]["id"] == sending.HEADER_MEDIA_PENDING
    )


def test_one_upload_per_number_for_many_messages(workspace, number, fake_graph, commit):
    from apps.contacts.factories import ContactFactory

    template = media_template(number)
    asset = MediaAssetFactory(workspace=workspace)
    contacts = [ContactFactory(workspace=workspace) for _ in range(3)]

    with commit():
        for contact in contacts:
            send(workspace, contact, sending.TemplateContent(template, ["A"], header_media=asset))

    assert len(fake_graph.calls_to("upload_media")) == 1
    assert len(fake_graph.sent_messages) == 3


def test_another_number_gets_its_own_upload(workspace, contact, number, fake_graph, commit):
    template = media_template(number)
    asset = MediaAssetFactory(workspace=workspace)
    second = PhoneNumberFactory(workspace=workspace, waba=number.waba)

    with commit():
        send(workspace, contact, sending.TemplateContent(template, ["A"], header_media=asset))
        send(
            workspace,
            contact,
            sending.TemplateContent(template, ["A"], header_media=asset),
            phone_number=second,
        )

    numbers = [call.kwargs["phone_number_id"] for call in fake_graph.calls_to("upload_media")]
    assert numbers == [number.phone_number_id, second.phone_number_id]


def test_expired_media_id_is_uploaded_again(workspace, contact, number, fake_graph, commit):
    template = media_template(number)
    asset = MediaAssetFactory(
        workspace=workspace,
        meta_media_id="old-id",
        meta_phone_number_id=number.phone_number_id,
        meta_uploaded_at=timezone.now() - tasks.MEDIA_REUSE_MAX_AGE,
    )

    with commit():
        send(workspace, contact, sending.TemplateContent(template, ["A"], header_media=asset))

    assert len(fake_graph.calls_to("upload_media")) == 1
    asset.refresh_from_db()
    assert asset.meta_media_id != "old-id"
    assert (
        header_of(fake_graph.sent_messages[0])["parameters"][0]["image"]["id"]
        == asset.meta_media_id
    )


def test_meta_refusing_a_cached_id_forgets_it_and_retries(
    workspace, contact, number, fake_graph, commit
):
    template = media_template(number)
    asset = MediaAssetFactory(
        workspace=workspace,
        meta_media_id="stale-id",
        meta_phone_number_id=number.phone_number_id,
        meta_uploaded_at=timezone.now(),
    )
    fake_graph.fail("send_message", GraphAPIError("Media upload error", code=131053))
    message = send(
        workspace,
        contact,
        sending.TemplateContent(template, ["A"], header_media=asset),
        dispatch=False,
    )

    tasks.dispatch_message.apply(args=[str(message.pk)], throw=False)

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.calls_to("upload_media")) == 1  # the retry uploaded it again
    asset.refresh_from_db()
    assert asset.meta_media_id not in ("", "stale-id")


def test_deleted_file_fails_clearly(workspace, contact, number, fake_graph, commit):
    template = media_template(number)
    asset = MediaAssetFactory(workspace=workspace)

    with commit():
        message = send(
            workspace,
            contact,
            sending.TemplateContent(template, ["A"], header_media=asset),
            dispatch=False,
        )
    MediaAsset.objects.filter(pk=asset.pk).delete()  # Message.media_asset is SET_NULL
    tasks.dispatch_message.apply(args=[str(message.pk)], throw=False)

    message.refresh_from_db()
    assert message.status == Message.Status.FAILED
    assert message.error_code == tasks.MEDIA_UNAVAILABLE
    assert "header file" in message.error_message
    assert fake_graph.sent_messages == []


def test_upload_network_error_is_retried(workspace, contact, number, fake_graph, commit):
    template = media_template(number)
    asset = MediaAssetFactory(workspace=workspace)
    fake_graph.fail("upload_media", TransientError("Service unavailable", code=2))
    message = send(
        workspace,
        contact,
        sending.TemplateContent(template, ["A"], header_media=asset),
        dispatch=False,
    )

    tasks.dispatch_message.apply(args=[str(message.pk)], throw=False)

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.calls_to("upload_media")) == 2


def test_file_from_another_workspace_is_refused(workspace, other_workspace, contact, number):
    template = media_template(number)
    foreign = MediaAssetFactory(workspace=other_workspace)

    with pytest.raises(ValidationError) as caught:
        send(workspace, contact, sending.TemplateContent(template, ["A"], header_media=foreign))
    assert "header_media_id" in caught.value.detail


@pytest.mark.parametrize(
    ("header_format", "mime_type", "message"),
    [
        ("IMAGE", "video/mp4", "needs a picture, but this file is a video"),
        ("VIDEO", "image/jpeg", "needs a video, but this file is a picture"),
        ("DOCUMENT", "image/png", "needs a document, but this file is a picture"),
    ],
)
def test_file_kind_must_match_the_header(
    workspace, contact, number, header_format, mime_type, message
):
    template = media_template(number, header_format)
    asset = MediaAssetFactory(workspace=workspace, mime_type=mime_type)

    with pytest.raises(ValidationError) as caught:
        send(workspace, contact, sending.TemplateContent(template, ["A"], header_media=asset))
    assert message in str(caught.value.detail["header_media_id"][0])


def test_template_without_media_header_refuses_a_file(workspace, contact, number, template):
    asset = MediaAssetFactory(workspace=workspace)

    with pytest.raises(ValidationError) as caught:
        send(workspace, contact, sending.TemplateContent(template, ["a", "b"], header_media=asset))
    assert "no picture, video or document header" in str(caught.value.detail["header_media_id"][0])


def test_missing_header_file_is_explained(workspace, contact, number):
    template = media_template(number)

    with pytest.raises(ValidationError) as caught:
        send(workspace, contact, sending.TemplateContent(template, ["A"]))
    assert caught.value.detail["header_param"] == [
        "This template's header needs a picture. Add one before sending."
    ]


def test_documents_carry_their_file_name(workspace, contact, number, fake_graph, commit):
    template = media_template(number, "DOCUMENT")
    asset = MediaAssetFactory(
        workspace=workspace, mime_type="application/pdf", file_name="price-list.pdf"
    )

    with commit():
        send(workspace, contact, sending.TemplateContent(template, ["A"], header_media=asset))

    document = header_of(fake_graph.sent_messages[0])["parameters"][0]["document"]
    assert document["filename"] == "price-list.pdf"
    assert document["id"]


def test_stored_links_still_send(workspace, contact, number, fake_graph, commit):
    template = media_template(number)
    link = {"link": "https://cdn.example.in/diwali.jpg"}

    with commit():
        send(workspace, contact, sending.TemplateContent(template, ["A"], header_param=link))

    assert header_of(fake_graph.sent_messages[0])["parameters"][0]["image"] == link
    assert fake_graph.calls_to("upload_media") == []


# --- Inbox API ------------------------------------------------------------------------------


def messages_url(conversation):
    return f"/api/v1/inbox/conversations/{conversation.pk}/messages/"


def test_inbox_api_sends_a_template_with_a_header_file(
    auth_client, workspace, conversation, fake_graph, django_capture_on_commit_callbacks
):
    template = media_template(conversation.phone_number)
    asset = MediaAssetFactory(workspace=workspace)

    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client(Role.AGENT).post(
            messages_url(conversation),
            {
                "type": "template",
                "template_id": str(template.pk),
                "body_params": ["Asha"],
                "header_media_id": str(asset.pk),
            },
            format="json",
        )

    assert response.status_code == 201, response.content
    sent = fake_graph.sent_messages[0]
    assert header_of(sent)["parameters"][0]["image"]["id"]


def test_inbox_api_refuses_another_workspaces_file(
    auth_client, other_workspace, conversation, fake_graph
):
    template = media_template(conversation.phone_number)
    foreign = MediaAssetFactory(workspace=other_workspace)

    response = auth_client(Role.AGENT).post(
        messages_url(conversation),
        {
            "type": "template",
            "template_id": str(template.pk),
            "body_params": ["Asha"],
            "header_media_id": str(foreign.pk),
        },
        format="json",
    )

    assert response.status_code == 400
    assert "header_media_id" in response.json()["error"]["details"]
    assert fake_graph.sent_messages == []


@pytest.mark.skipif(connection.vendor != "postgresql", reason="needs row locks")
@pytest.mark.django_db(transaction=True)
def test_concurrent_dispatch_uploads_once(workspace, number, fake_graph):
    """Threads racing for the same file: the row lock lets only one upload."""
    asset = MediaAssetFactory(workspace=workspace)

    def media_id():
        try:
            return tasks._meta_media_id(
                MediaAsset.objects.get(pk=asset.pk), number.phone_number_id, fake_graph
            )
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        ids = list(pool.map(lambda _: media_id(), range(3)))

    assert len(set(ids)) == 1
    assert len(fake_graph.calls_to("upload_media")) == 1


def test_alternating_numbers_upload_once_each(workspace, contact, number, fake_graph, commit):
    template = media_template(number)
    asset = MediaAssetFactory(workspace=workspace)
    second = PhoneNumberFactory(workspace=workspace, waba=number.waba)

    with commit():
        for phone in (number, second, number, second, number):
            send(
                workspace,
                contact,
                sending.TemplateContent(template, ["A"], header_media=asset),
                phone_number=phone,
            )

    uploads = [call.kwargs["phone_number_id"] for call in fake_graph.calls_to("upload_media")]
    assert uploads == [number.phone_number_id, second.phone_number_id]
    asset.refresh_from_db()
    assert set(asset.meta_uploads) == {number.phone_number_id, second.phone_number_id}


def test_forgetting_one_number_keeps_the_others(workspace, number):
    second = PhoneNumberFactory(workspace=workspace, waba=number.waba)
    now = timezone.now().isoformat()
    asset = MediaAssetFactory(
        workspace=workspace,
        meta_uploads={
            number.phone_number_id: {"id": "m-1", "at": now},
            second.phone_number_id: {"id": "m-2", "at": now},
        },
    )

    tasks.forget_media_id(asset.pk, number.phone_number_id)

    asset.refresh_from_db()
    assert asset.meta_uploads == {second.phone_number_id: {"id": "m-2", "at": now}}


def test_ids_written_by_old_code_are_still_used(workspace, contact, number, fake_graph, commit):
    template = media_template(number)
    asset = MediaAssetFactory(
        workspace=workspace,
        meta_media_id="legacy-id",
        meta_phone_number_id=number.phone_number_id,
        meta_uploaded_at=timezone.now(),
    )

    with commit():
        send(workspace, contact, sending.TemplateContent(template, ["A"], header_media=asset))

    assert fake_graph.calls_to("upload_media") == []
    assert header_of(fake_graph.sent_messages[0])["parameters"][0]["image"]["id"] == "legacy-id"
