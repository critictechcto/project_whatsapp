"""``/api/v1/developer/``: the public API (``messages``, API key only) and the dashboard's keys
and activity list (JWT only). docs/contracts/developer-api.md."""

from django.urls import path, re_path
from rest_framework.routers import SimpleRouter

from .views import ApiKeyViewSet, ApiRequestViewSet, ApiSettingsView, MessageView

app_name = "developer_api"

router = SimpleRouter()
router.register("keys", ApiKeyViewSet, basename="key")
router.register("requests", ApiRequestViewSet, basename="request")

urlpatterns = [
    # With or without the trailing slash: a server-side client may leave it out, and a redirect
    # would drop the POST body. CORS is off for this path (CORS_URLS_REGEX in settings).
    re_path(r"^messages/?$", MessageView.as_view(), name="messages"),
    path("settings/", ApiSettingsView.as_view(), name="settings"),
    *router.urls,
]
