"""An ASGI wrapper that refuses oversized bodies on upload endpoints before Django handles them.

What it does and doesn't do: under daphne, Twisted buffers the whole request body before the ASGI
app runs, so this wrapper does NOT limit how much the server receives. It stops Django from
making its own copy of an oversized body (Django's ``ASGIHandler`` spools the body to a temporary
file before any middleware or view) and gives a clean ``413 file_too_large`` in our error format.
A real cap on what is received needs the edge (App Platform's request limits, a CDN or a proxy).

For the listed paths (``POST`` only):

- a ``Content-Length`` above the path's cap is answered with ``413`` at once; Django never runs;
- otherwise the body is counted as Django reads it; past the cap, Django is told the client went
  away (it stops reading and sends nothing) and the wrapper answers ``413``. This also covers a
  missing or untruthful ``Content-Length``.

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
