"""An ASGI wrapper that caps the request body of upload endpoints before Django reads it.

Under daphne, Django's ``ASGIHandler`` reads the whole body into a temporary file before any
middleware or view runs, so a check in the view can't stop a huge upload from being received.
This wrapper sits in front of Django for the listed paths (``POST`` only):

- a ``Content-Length`` above the path's cap is answered with ``413 file_too_large`` at once, and
  Django never runs;
- otherwise the body is counted as it arrives; past the cap, Django is told the client went away
  (it stops reading and sends nothing) and the wrapper answers ``413``. So at most the cap (plus
  one chunk) is ever received for these paths, with or without a truthful ``Content-Length``.

Other paths and methods pass through untouched. The cap is the largest file the endpoint accepts
plus room for the multipart wrapping; the view still checks each file's own limit.
"""

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

Scope = dict[str, Any]
Message = dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

MB = 1024 * 1024


def _too_large_body(limit: int) -> bytes:
    size = f"{limit // MB} MB" if limit >= MB else f"{limit // 1024} KB"
    return json.dumps(
        {
            "error": {
                "code": "file_too_large",
                "message": f"This file is too big. Uploads here can be up to about {size}.",
                "details": None,
            }
        }
    ).encode()


async def _send_too_large(send: Send, limit: int) -> None:
    body = _too_large_body(limit)
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class UploadSizeLimit:
    def __init__(self, app: ASGIApp, limits: Mapping[str, int]) -> None:
        self.app = app
        self.limits = {path.rstrip("/"): limit for path, limit in limits.items()}

    def limit_for(self, scope: Scope) -> int | None:
        if scope.get("type") != "http" or scope.get("method") != "POST":
            return None
        return self.limits.get(str(scope.get("path") or "").rstrip("/"))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = self.limit_for(scope)
        if limit is None:
            await self.app(scope, receive, send)
            return

        for name, value in scope.get("headers") or ():
            if name.lower() == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > limit:
                    await _send_too_large(send, limit)
                    return

        received = 0
        exceeded = False
        started = False

        async def limited_receive() -> Message:
            nonlocal received, exceeded
            if exceeded:
                return {"type": "http.disconnect"}
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    exceeded = True
                    return {"type": "http.disconnect"}
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        await self.app(scope, limited_receive, tracked_send)
        if exceeded and not started:
            await _send_too_large(send, limit)
