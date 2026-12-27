"""The ASGI wrapper that caps upload bodies before Django reads them."""

import asyncio
import json

from common.upload_limits import UploadSizeLimit

PATH = "/api/v1/templates/media-samples/"
LIMIT = 100


def scope(path=PATH, method="POST", length=None):
    headers = [(b"content-type", b"multipart/form-data; boundary=x")]
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    return {"type": "http", "method": method, "path": path, "headers": headers}


def run(app_scope, chunks, app=None):
    """Runs the wrapper around ``app`` (default: an app that reads the whole body, like Django)."""
    sent: list[dict] = []
    seen = {"bytes": 0, "called": False, "aborted": False}
    queue = [
        {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1}
        for i, chunk in enumerate(chunks)
    ]

    async def receive():
        return queue.pop(0) if queue else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    async def reading_app(scope, receive, send):
        seen["called"] = True
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                seen["aborted"] = True  # Django raises RequestAborted and sends nothing
                return
            seen["bytes"] += len(message.get("body") or b"")
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 201, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    wrapper = UploadSizeLimit(app or reading_app, {PATH: LIMIT})
    asyncio.run(wrapper(app_scope, receive, send))
    return sent, seen


def status(sent):
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def body(sent):
    return json.loads(
        b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    )


def test_declared_length_over_the_cap_is_refused_without_calling_django():
    sent, seen = run(scope(length=LIMIT + 1), [b"x" * 10])

    assert status(sent) == 413
    assert body(sent)["error"]["code"] == "file_too_large"
    assert seen["called"] is False


def test_body_without_a_length_is_cut_off_at_the_cap():
    sent, seen = run(scope(), [b"x" * 60, b"x" * 60, b"x" * 60])

    assert status(sent) == 413
    assert seen["aborted"] is True
    assert seen["bytes"] == 60  # the chunk that crossed the cap never reached Django


def test_a_lying_content_length_is_cut_off_too():
    sent, seen = run(scope(length=10), [b"x" * 80, b"x" * 80])

    assert status(sent) == 413
    assert seen["bytes"] == 80


def test_body_within_the_cap_passes_through():
    sent, seen = run(scope(length=90), [b"x" * 50, b"x" * 40])

    assert status(sent) == 201
    assert seen["bytes"] == 90


def test_other_paths_and_methods_are_untouched():
    for other in (
        scope(path="/api/v1/contacts/import/", length=10_000),
        scope(method="GET", length=10_000),
    ):
        sent, seen = run(other, [b"x" * 500])
        assert status(sent) == 201
        assert seen["bytes"] == 500


def test_path_without_trailing_slash_is_capped():
    sent, _ = run(scope(path=PATH.rstrip("/"), length=LIMIT + 1), [b"x"])

    assert status(sent) == 413


def test_the_real_application_caps_both_upload_paths():
    from config import asgi

    assert asgi.UPLOAD_LIMITS["/api/v1/templates/media-samples/"] < 17 * 1024 * 1024
    assert asgi.UPLOAD_LIMITS["/api/v1/inbox/media/"] > 100 * 1024 * 1024
    http_app = asgi.application.application_mapping["http"]
    assert isinstance(http_app, UploadSizeLimit)
