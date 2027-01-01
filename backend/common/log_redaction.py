"""A logging filter that keeps UpChatz API keys out of log lines.

Django logs request paths ("Not Found: /…"), and a client could put a key in a path. The filter
rewrites a record's message when it holds ``upc_live_…``; it is set on the console handler in
``config.settings.base.LOGGING``, so it covers every logger that reaches the console.
"""

import logging

from .access_log import API_KEY_RE, REDACTED_KEY


class RedactApiKeys(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a broken format string: leave the record as it is
            return True
        if "upc_live_" in message:
            record.msg = API_KEY_RE.sub(REDACTED_KEY, message)
            record.args = None
        return True
