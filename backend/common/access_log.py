"""Keep daphne's access log without query strings or API keys.

daphne writes one line per request with the raw URI (``"POST /path?query" 202``) straight to
stdout, outside Python logging, when it runs at the default verbosity. A query string can hold a
secret: a developer API key put in the URL by mistake, a WebSocket ticket. :func:`install`
wraps ``daphne.access.AccessLogGenerator.write_entry`` so each line keeps the method, the path,
the status and the size, drops everything after ``?`` and redacts anything that looks like an
UpChatz API key. ``config.asgi`` installs it; daphne's CLI loads the application before it first
writes to the log, and the method is looked up on every call, so the running server uses it.
"""

import re

API_KEY_RE = re.compile(r"upc_live_[A-Za-z0-9_\-]+")
REDACTED_KEY = "upc_live_[redacted]"
_MARK = "_upchatz_without_query"


def clean_request_line(request: str) -> str:
    """``"POST /a/b?key=x"`` → ``"POST /a/b"``, with API keys redacted."""
    text = str(request)
    if "?" in text:
        text = text.split("?", 1)[0]
    return API_KEY_RE.sub(REDACTED_KEY, text)


def install() -> bool:
    """Wrap daphne's access log writer once. False when daphne isn't installed."""
    try:
        from daphne.access import AccessLogGenerator
    except ImportError:
        return False
    original = AccessLogGenerator.write_entry
    if getattr(original, _MARK, False):
        return True

    def write_entry(self, host, date, request, *args, **kwargs):
        return original(self, host, date, clean_request_line(request), *args, **kwargs)

    setattr(write_entry, _MARK, True)
    AccessLogGenerator.write_entry = write_entry
    return True
