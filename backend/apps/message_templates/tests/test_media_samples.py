"""Review samples for media headers: POST /api/v1/templates/media-samples/ and the submit rule."""

import io
import logging

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.uploadhandler import StopUpload
from django.urls import reverse

from apps.accounts.factories import UserFactory
from apps.inbox.models import MediaAsset
from apps.message_templates import samples, validators
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.views import MediaSampleUserThrottle, MediaSampleWorkspaceThrottle
from apps.whatsapp.client.errors import (
    GraphAPIError,
    InvalidParameterError,
    NetworkError,
    TokenInvalidError,
)
from apps.whatsapp.factories import WhatsAppBusinessAccountFactory
from common.roles import Role
from common.testing import make_api_client

URL = reverse("message_templates:template-media-sample-list")

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"\x00" * 64
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
GP3 = b"\x00\x00\x00\x18ftyp3gp4" + b"\x00" * 64


def upload(content=PNG, name="hamper.png", content_type="image/png"):
    return SimpleUploadedFile(name, content, content_type=content_type)


def form(waba, *, header_format="IMAGE", file=None):
    return {"waba": str(waba.pk), "header_format": header_format, "file": file or upload()}


@pytest.fixture(autouse=True)
def _clear_throttles():
    cache.clear()
    yield
    cache.clear()


# --- Pure checks (no database) --------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (PNG, "image/png"),
        (JPEG, "image/jpeg"),
        (PDF, "application/pdf"),
        (MP4, "video/mp4"),
        (GP3, None),
        (b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8, "video/mp4"),
        (b"\x00\x00\x00\x18ftypqt  " + b"\x00" * 8, None),
        (b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 8, None),
        (b"GIF89a" + b"\x00" * 16, None),
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", None),
        (b"", None),
    ],
)
def test_sniff_type_reads_the_content(content, expected):
    assert samples.sniff_type(content[: samples.HEAD_BYTES]) == expected


def test_check_file_ignores_the_name_and_browser_type():
    # A PDF renamed to .png and labelled image/png is still a PDF.
    disguised = upload(PDF, name="photo.png", content_type="image/png")

    with pytest.raises(samples.UnsupportedSampleType) as caught:
        samples.check_file(disguised, "IMAGE")
    assert "Choose a JPG or PNG picture" in str(caught.value.detail)

    # And a real PNG labelled as a PDF is accepted as a PNG.
    assert samples.check_file(upload(PNG, content_type="application/pdf"), "IMAGE") == "image/png"


@pytest.mark.parametrize(
    ("header_format", "content", "mime_type"),
    [
        ("IMAGE", JPEG, "image/jpeg"),
        ("VIDEO", MP4, "video/mp4"),
        ("DOCUMENT", PDF, "application/pdf"),
    ],
)
def test_check_file_accepts_each_format(header_format, content, mime_type):
    assert samples.check_file(upload(content), header_format) == mime_type


@pytest.mark.parametrize(
    ("header_format", "content"), [("IMAGE", MP4), ("VIDEO", PNG), ("DOCUMENT", JPEG)]
)
def test_check_file_rejects_the_wrong_kind(header_format, content):
    with pytest.raises(samples.UnsupportedSampleType):
        samples.check_file(upload(content), header_format)


def test_check_file_size_cap_per_format():
    big_png = upload(PNG + b"\x00" * (5 * samples.MB))

    with pytest.raises(samples.SampleFileTooLarge) as caught:
        samples.check_file(big_png, "IMAGE")
    assert str(caught.value.detail) == ("This file is too big. A sample image can be up to 5 MB.")


def test_size_limit_handler_stops_reading_past_the_cap():
    handler = samples.SampleSizeLimitHandler(max_bytes=100)

    assert handler.receive_data_chunk(b"x" * 60, 0) == b"x" * 60
    with pytest.raises(StopUpload) as caught:
        handler.receive_data_chunk(b"x" * 60, 60)
    assert caught.value.connection_reset is True
    assert handler.exceeded is True


@pytest.mark.parametrize(
    ("header", "required"),
    [
        ({"type": "HEADER", "format": "IMAGE"}, True),
        ({"type": "HEADER", "format": "VIDEO", "example": {"header_handle": []}}, True),
        ({"type": "HEADER", "format": "DOCUMENT", "example": {"header_handle": [" "]}}, True),
        ({"type": "HEADER", "format": "IMAGE", "example": {"header_handle": ["4::aW"]}}, False),
        # Synced from Meta with a media link instead of a handle: not a sample.
        (
            {
                "type": "HEADER",
                "format": "IMAGE",
                "example": {"header_handle": ["https://scontent.whatsapp.net/v/t61/abc.jpg"]},
            },
            True,
        ),
        ({"type": "HEADER", "format": "LOCATION"}, False),
        ({"type": "HEADER", "format": "TEXT", "text": "Hello"}, False),
    ],
)
def test_check_media_samples(header, required):
    components = [header, {"type": "BODY", "text": "Hi"}]
    if required:
        with pytest.raises(validators.SampleRequired) as caught:
            validators.check_media_samples(components)
        assert caught.value.default_code == "header_sample_required"
        assert "Meta looks at it" in str(caught.value.detail)
    else:
        validators.check_media_samples(components)


def test_check_media_samples_names_the_kind():
    with pytest.raises(validators.SampleRequired) as caught:
        validators.check_media_samples([{"type": "HEADER", "format": "DOCUMENT"}])
    assert "Add a sample PDF for the header" in str(caught.value.detail)


# --- The endpoint ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_url_is_mounted():
    assert URL == "/api/v1/templates/media-samples/"


@pytest.mark.django_db
def test_admin_uploads_a_sample(auth_client, waba, fake_graph):
    response = auth_client(Role.ADMIN).post(URL, form(waba), format="multipart")

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["header_handle"].startswith("4::image/png:fake-sample-")
    assert body == {
        "header_handle": body["header_handle"],
        "header_format": "IMAGE",
        "mime_type": "image/png",
        "size": len(PNG),
        "media_id": body["media_id"],
        "file_name": "hamper.png",
    }
    assert body["media_id"]  # a private copy is kept (see test_sample_files.py)
    [call] = fake_graph.calls_to("upload_template_sample")
    assert call.kwargs == {"mime_type": "image/png", "filename": "sample.png", "size": len(PNG)}
    assert call.access_token == waba.access_token


@pytest.mark.django_db
@pytest.mark.parametrize("role", [Role.AGENT, Role.VIEWER])
def test_agents_and_viewers_cannot_upload(auth_client, waba, fake_graph, role):
    response = auth_client(role).post(URL, form(waba), format="multipart")

    assert response.status_code == 403
    assert fake_graph.calls == []


@pytest.mark.django_db
def test_non_members_get_404(waba, fake_graph):
    # Someone outside the workspace sends its id: not found, nothing uploaded.
    outsider = make_api_client(UserFactory(), waba.workspace)

    response = outsider.post(URL, form(waba), format="multipart")

    assert response.status_code == 404
    assert fake_graph.calls == []


@pytest.mark.django_db
def test_another_workspaces_waba_is_rejected(auth_client, other_waba, fake_graph):
    response = auth_client().post(URL, form(other_waba), format="multipart")

    assert response.status_code == 400
    assert "waba" in response.json()["error"]["details"]
    assert fake_graph.calls == []


@pytest.mark.django_db
def test_type_comes_from_the_content(auth_client, waba, fake_graph):
    disguised = upload(PDF, name="photo.png", content_type="image/png")

    response = auth_client().post(URL, form(waba, file=disguised), format="multipart")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_file_type"
    assert fake_graph.calls == []


@pytest.mark.django_db
def test_oversized_request_is_refused_before_reading(auth_client, waba, fake_graph):
    client = auth_client()
    huge = samples.LARGEST + samples.REQUEST_OVERHEAD + 1

    response = client.generic(
        "POST",
        URL,
        data=b"",
        content_type="multipart/form-data; boundary=x",
        CONTENT_LENGTH=str(huge),
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"
    assert fake_graph.calls == []


@pytest.mark.django_db
def test_file_over_the_cap_while_streaming_is_refused(auth_client, waba, fake_graph, monkeypatch):
    monkeypatch.setattr(samples, "LARGEST", 1024)
    big = upload(PNG + b"\x00" * 4096)

    response = auth_client().post(URL, form(waba, file=big), format="multipart")

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"
    assert fake_graph.calls == []


@pytest.mark.django_db
def test_image_over_5_mb_is_refused(auth_client, waba, fake_graph):
    big = upload(PNG + b"\x00" * (5 * samples.MB))

    response = auth_client().post(URL, form(waba, file=big), format="multipart")

    assert response.status_code == 413
    assert "up to 5 MB" in response.json()["error"]["message"]
    assert fake_graph.calls == []


@pytest.mark.django_db
def test_disconnected_waba_is_409(auth_client, workspace, fake_graph):
    waba = WhatsAppBusinessAccountFactory(workspace=workspace, access_token="")

    response = auth_client().post(URL, form(waba), format="multipart")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "whatsapp_not_connected"
    assert fake_graph.calls == []


@pytest.mark.django_db
def test_expired_token_asks_to_reconnect(auth_client, waba, fake_graph, caplog):
    fake_graph.fail("upload_template_sample", TokenInvalidError("Error validating access token"))

    with caplog.at_level(logging.INFO):
        response = auth_client().post(URL, form(waba), format="multipart")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "whatsapp_not_connected"
    assert waba.access_token not in caplog.text
    assert waba.access_token not in response.content.decode()


@pytest.mark.django_db
def test_meta_refusal_is_sample_upload_failed(auth_client, waba, fake_graph, caplog):
    fake_graph.fail(
        "upload_template_sample", InvalidParameterError("File type not supported", code=100)
    )

    with caplog.at_level(logging.INFO):
        response = auth_client().post(URL, form(waba), format="multipart")

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "sample_upload_failed"
    assert error["message"] == "Meta did not accept this file: File type not supported"
    assert waba.access_token not in caplog.text
    assert waba.access_token not in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "message",
    [
        "META_APP_ID is not configured; template samples need it.",
        "Graph API returned no upload session.",
        "Graph API returned no file handle for the upload.",
    ],
)
def test_our_own_failures_are_a_generic_503(auth_client, waba, fake_graph, message):
    fake_graph.fail("upload_template_sample", GraphAPIError(message))

    response = auth_client().post(URL, form(waba), format="multipart")

    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "upstream_unavailable"
    assert "META_APP_ID" not in error["message"]
    assert "Meta did not accept" not in error["message"]


@pytest.mark.django_db
def test_network_errors_are_503(auth_client, waba, fake_graph):
    fake_graph.fail("upload_template_sample", NetworkError("Could not reach the Graph API"))

    response = auth_client().post(URL, form(waba), format="multipart")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "upstream_unavailable"


@pytest.mark.django_db
def test_uploads_are_throttled_per_member(auth_client, waba, fake_graph, monkeypatch):
    monkeypatch.setattr(MediaSampleUserThrottle, "rate", "2/hour")
    client = auth_client()

    statuses = [client.post(URL, form(waba), format="multipart").status_code for _ in range(3)]

    assert statuses == [201, 201, 429]
    assert len(fake_graph.calls_to("upload_template_sample")) == 2


@pytest.mark.django_db
def test_uploads_are_throttled_per_workspace(auth_client, waba, fake_graph, monkeypatch):
    monkeypatch.setattr(MediaSampleWorkspaceThrottle, "rate", "1/hour")

    first = auth_client().post(URL, form(waba), format="multipart")
    second = auth_client(Role.ADMIN).post(URL, form(waba), format="multipart")

    assert (first.status_code, second.status_code) == (201, 429)


@pytest.mark.django_db
def test_nothing_is_stored_when_meta_refuses(auth_client, waba, fake_graph, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    fake_graph.fail("upload_template_sample", InvalidParameterError("Bad file", code=100))

    response = auth_client().post(URL, form(waba), format="multipart")

    assert response.status_code == 400
    assert list(tmp_path.rglob("*.*")) == []
    assert not MediaAsset.objects.exists()


# --- Submitting ------------------------------------------------------------------------------


def media_components(header):
    return [header, {"type": "BODY", "text": "Our Diwali hampers are here."}]


@pytest.mark.django_db
def test_submit_without_a_sample_is_blocked(auth_client, waba, fake_graph):
    template = MessageTemplateFactory(
        waba=waba, components=media_components({"type": "HEADER", "format": "IMAGE"})
    )

    response = auth_client().post(reverse("message_templates:template-submit", args=[template.pk]))

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "header_sample_required"
    assert error["message"].startswith("Add a sample image for the header")
    assert fake_graph.calls_to("create_template") == []


@pytest.mark.django_db
def test_drafts_can_be_saved_without_a_sample(auth_client, waba):
    response = auth_client().post(
        reverse("message_templates:template-list"),
        {
            "waba": str(waba.pk),
            "name": "diwali_hampers",
            "language": "en",
            "category": "MARKETING",
            "components": media_components({"type": "HEADER", "format": "VIDEO"}),
        },
        format="json",
    )

    assert response.status_code == 201, response.content
    assert response.json()["status"] == "DRAFT"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "header",
    [
        {"type": "HEADER", "format": "LOCATION"},
        {"type": "HEADER", "format": "IMAGE", "example": {"header_handle": ["4::aW1h"]}},
    ],
)
def test_submit_with_a_sample_or_location_goes_to_meta(auth_client, waba, fake_graph, header):
    template = MessageTemplateFactory(
        waba=waba, category="MARKETING", components=media_components(header)
    )

    response = auth_client().post(reverse("message_templates:template-submit", args=[template.pk]))

    assert response.status_code == 200, response.content
    [call] = fake_graph.calls_to("create_template")
    assert call.kwargs["template"]["components"][0] == header


def test_bytes_io_is_accepted_by_check_file():
    # Uploads handed over as plain file objects (no Django wrapper) still work.
    handle = io.BytesIO(JPEG)
    handle.size = len(JPEG)
    assert samples.check_file(handle, "IMAGE") == "image/jpeg"
