"""Where the Django admin is mounted (``DJANGO_ADMIN_PATH``), or whether it is mounted at all."""

import logging
import re
from collections.abc import Iterable

logger = logging.getLogger(__name__)

DEFAULT_ADMIN_PATH = "admin/"

_SEGMENT = re.compile(r"[A-Za-z0-9_\-]{1,128}")
# Answered outside the URLconf: WebSockets, WhiteNoise and locally stored media.
_RESERVED = ("ws", "static", "media")


def path_segments(path: str) -> list[str]:
    return [segment for segment in path.strip().split("/") if segment]


def admin_mount_path(raw: str, *, private: bool, urlpatterns: Iterable) -> str | None:
    """The route for ``admin.site.urls``, or None (with a warning) to leave the admin out.

    ``private`` (production) refuses the default path too. Nothing here raises, because a missing
    or wrong value must not stop a deploy, and the configured value is never logged.
    """
    segments = path_segments(raw)
    if private and "/".join(segments).lower() in {"", "admin"}:
        logger.warning(
            "The Django admin is off: DJANGO_ADMIN_PATH must be set to a private path, not admin/. "
            "See docs/deployment/app-platform.md."
        )
        return None
    if not segments or not all(_SEGMENT.fullmatch(segment) for segment in segments):
        logger.warning(
            "The Django admin is off: DJANGO_ADMIN_PATH is not a usable path. Use letters, digits, "
            "- and _ between slashes."
        )
        return None
    taken = [path_segments(str(entry.pattern).split("<", 1)[0]) for entry in urlpatterns]
    taken += [[word] for word in _RESERVED]
    for other in taken:
        shared = min(len(other), len(segments))
        if other[:shared] == segments[:shared]:  # one contains the other
            logger.warning(
                "The Django admin is off: DJANGO_ADMIN_PATH overlaps another route of this app."
            )
            return None
    return "/".join(segments) + "/"
