"""Sample files for template review: the picture, video or PDF Meta looks at when it reviews a
template with a media header.

Meta's template docs say media for a media header "must" be uploaded with the Resumable Upload API
before the template is created; the returned handle goes into ``example.header_handle``
(https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/components).
The Resumable Upload API accepts PDF, JPEG, PNG and MP4
(https://developers.facebook.com/docs/graph-api/guides/upload). The sample is only for review:
the media sent to customers is chosen when sending, and the handle is not a media id.

The file is checked and passed to Meta; Meta's handle goes in the template's components. After
Meta accepts it, ``sample_files.keep`` stores a private copy that senders may choose to reuse.

The type is read from the file's first bytes, never from its name or the browser's type. The
request body over the cap gets a 413 before Django copies it (``common.upload_limits``; a real
limit on what the server receives needs the edge, as daphne buffers the body). The size
caps follow Meta's media limits (image 5 MB, video 16 MB); PDFs are capped at 16 MB by UpChatz,
well under Meta's 100 MB document limit, because a review sample doesn't need more. The type
signatures are a small copy of ``apps.inbox.media`` (which other apps may not import) limited to
the four types this upload accepts.
"""

import logging

from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from rest_framework.exceptions import APIException

from apps.whatsapp.client.errors import GraphAPIError, NetworkError, TokenInvalidError
from apps.whatsapp.models import WhatsAppBusinessAccount
from common.exceptions import UpstreamUnavailable

from . import services, validators

logger = logging.getLogger(__name__)

MB = 1024 * 1024

SAMPLE_FORMATS = validators.SAMPLE_HEADER_FORMATS
# Header format -> MIME types Meta's resumable upload accepts for it.
ALLOWED_TYPES: dict[str, tuple[str, ...]] = {
    "IMAGE": ("image/jpeg", "image/png"),
    "VIDEO": ("video/mp4",),
    "DOCUMENT": ("application/pdf",),
}
MAX_BYTES: dict[str, int] = {"IMAGE": 5 * MB, "VIDEO": 16 * MB, "DOCUMENT": 16 * MB}
LARGEST = max(MAX_BYTES.values())
# Room for the multipart boundaries and the other form fields.
REQUEST_OVERHEAD = 64 * 1024
EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "video/mp4": ".mp4",
    "application/pdf": ".pdf",
}
KIND_WORDS = validators.SAMPLE_KIND_WORDS
TYPE_HINTS = {"IMAGE": "a JPG or PNG picture", "VIDEO": "an MP4 video", "DOCUMENT": "a PDF"}
HEAD_BYTES = 16
# ISO media major brands of MP4 video (the same list as apps.inbox.media.MP4_VIDEO_BRANDS).
MP4_BRANDS = frozenset(
    {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash"}
)


class SampleFileTooLarge(APIException):
    status_code = 413
    default_code = "file_too_large"
    default_detail = "This file is too big for a sample."


class UnsupportedSampleType(APIException):
    status_code = 400
    default_code = "unsupported_file_type"
    default_detail = "This type of file can't be used as a sample."


class SampleUploadFailed(APIException):
    status_code = 400
    default_code = "sample_upload_failed"
    default_detail = "Meta did not accept this file. Try another one."


def max_bytes_message(header_format: str) -> str:
    return (
        f"This file is too big. A sample {KIND_WORDS[header_format]} can be up to "
        f"{MAX_BYTES[header_format] // MB} MB."
    )


class SampleSizeLimitHandler(FileUploadHandler):
    """Stops multipart parsing as soon as an uploaded file passes ``max_bytes``. Under daphne the
    body was already received by then (only the edge can cap that); the ASGI wrapper
    ``common.upload_limits.UploadSizeLimit`` (config/asgi.py) refuses it before Django copies it.
    This is the second line, for WSGI, tests or a missing wrapper."""

    def __init__(self, request=None, *, max_bytes: int = LARGEST) -> None:
        super().__init__(request)
        self.max_bytes = max_bytes
        self.exceeded = False

    def receive_data_chunk(self, raw_data, start):
        if start + len(raw_data) > self.max_bytes:
            self.exceeded = True
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size):
        return None


def sniff_type(head: bytes) -> str | None:
    """The MIME type of a JPEG, PNG, MP4 or PDF from its first bytes; None for anything else."""
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    # ISO media: "ftyp" then a known MP4 major brand (3GPP, QuickTime and others are refused).
    if head[4:8] == b"ftyp" and head[8:12] in MP4_BRANDS:
        return "video/mp4"
    return None


def check_file(upload, header_format: str) -> str:
    """The file's MIME type, after checking its content matches ``header_format`` and its size."""
    upload.seek(0)
    head = upload.read(HEAD_BYTES) or b""
    upload.seek(0)
    mime_type = sniff_type(head)
    if mime_type not in ALLOWED_TYPES[header_format]:
        raise UnsupportedSampleType(
            f"This file can't be used for a {KIND_WORDS[header_format]} header. "
            f"Choose {TYPE_HINTS[header_format]}."
        )
    if upload.size > MAX_BYTES[header_format]:
        raise SampleFileTooLarge(max_bytes_message(header_format))
    return mime_type


def upload_sample(waba: WhatsAppBusinessAccount, upload, *, header_format: str) -> dict:
    """Check ``upload`` and send it to Meta as a review sample; returns the handle and facts."""
    mime_type = check_file(upload, header_format)
    client = services.client_for(waba)  # WabaNotConnected before reading the file
    content = upload.read()
    try:
        response = client.upload_template_sample(
            content=content, mime_type=mime_type, filename=f"sample{EXTENSIONS[mime_type]}"
        )
    except GraphAPIError as exc:
        # The error text carries Meta's message and codes, never the token.
        logger.info("Template sample upload failed for WABA %s: %s", waba.pk, exc)
        if isinstance(exc, TokenInvalidError):
            raise services.WabaNotConnected(
                "WhatsApp needs to be reconnected before you can add a sample."
            ) from exc
        if exc.retryable or isinstance(exc, NetworkError):
            raise UpstreamUnavailable() from exc
        if exc.code is None:
            # Not an error Meta sent (no META_APP_ID, no upload session or no handle in the
            # answer): logged above, and the seller gets a generic message, not our internals.
            logger.warning("Template sample upload could not complete for WABA %s", waba.pk)
            raise UpstreamUnavailable() from exc
        detail = SampleUploadFailed.default_detail
        if exc.message:
            detail = f"Meta did not accept this file: {exc.message}"
        raise SampleUploadFailed(detail) from exc
    return {
        "header_handle": response["h"],
        "header_format": header_format,
        "mime_type": mime_type,
        "size": len(content),
    }
