import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

django_asgi_app = get_asgi_application()

from common import access_log  # noqa: E402

# daphne's access log keeps method, path and status, never the query string (common/access_log.py).
access_log.install()

from django.conf import settings  # noqa: E402
from django.core.exceptions import ImproperlyConfigured  # noqa: E402

if getattr(settings, "BUILD_ONLY", False):
    raise ImproperlyConfigured("config.settings.build is for collectstatic only; use prod.")

from channels.routing import ProtocolTypeRouter  # noqa: E402
from django.urls import get_resolver  # noqa: E402

from common import email_verification  # noqa: E402
from common.ws_auth import websocket_application  # noqa: E402
from config.routing import websocket_urlpatterns  # noqa: E402

# Load the URLs now, not on the first request, so a warning about the admin's path (common/
# admin_path.py) is in the start-up log.
get_resolver().url_patterns  # noqa: B018

# The same for EMAIL_VERIFICATION_REQUIRED_FROM: say now whether the rule is on or the value is bad.
email_verification.required_from()

# WebSockets: Origin must be in WS_ALLOWED_ORIGINS, then a single-use ticket authenticates the
# connection (common.ws_auth), then routes collected from each app's routing.py handle it.
from apps.inbox import media as inbox_media  # noqa: E402
from apps.message_templates import samples as template_samples  # noqa: E402
from common.upload_limits import UploadSizeLimit  # noqa: E402

# Upload endpoints: refuse bodies over the largest accepted file before Django copies them
# (a clean 413; daphne has already received the body, so the real cap belongs at the edge).
UPLOAD_LIMITS = {
    "/api/v1/templates/media-samples/": template_samples.LARGEST
    + template_samples.REQUEST_OVERHEAD,
    "/api/v1/inbox/media/": max(inbox_media.META_MAX_BYTES.values())
    + template_samples.REQUEST_OVERHEAD,
}

application = ProtocolTypeRouter(
    {
        "http": UploadSizeLimit(django_asgi_app, UPLOAD_LIMITS),
        "websocket": websocket_application(websocket_urlpatterns),
    }
)
