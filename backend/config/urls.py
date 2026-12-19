"""Root URL map. Every app is mounted here once; apps own only their own urls.py."""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.decorators.csp import csp_override
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerSplitView

from common.admin_path import admin_mount_path
from common.views import healthz, readyz

api_v1 = [
    path("auth/", include("apps.accounts.urls")),
    path("workspaces/", include("apps.tenants.urls")),
    path("whatsapp/", include("apps.whatsapp.urls")),
    path("templates/", include("apps.message_templates.urls")),
    path("contacts/", include("apps.contacts.urls")),
    path("campaigns/", include("apps.campaigns.urls")),
    path("inbox/", include("apps.inbox.urls")),
    path("automations/", include("apps.automations.urls")),
    path("billing/", include("apps.billing.urls")),
    path("catalog/", include("apps.catalog.urls")),
    path("orders/", include("apps.orders.urls")),
    path("store/", include("apps.orders.store_urls")),
    path("payments/", include("apps.payments.urls")),
    path("seller-alerts/", include("apps.seller_alerts.urls")),
    path("analytics/", include("apps.analytics.urls")),
    path("offers/", include("apps.offers.urls")),
    path("developer/", include("apps.developer_api.urls")),
]

urlpatterns = [
    path("api/v1/", include(api_v1)),
    path("webhooks/meta/", include("apps.webhooks.urls")),
    path("webhooks/payments/merchants/", include("apps.payments.webhook_urls")),
    path("pay/return/", include("apps.payments.return_urls")),
    path("webhooks/razorpay/", include("apps.billing.webhook_urls")),
    path("webhooks/cashfree/billing/", include("apps.billing.cashfree_webhook_urls")),
    path("healthz/", healthz, name="healthz"),
    path("readyz/", readyz, name="readyz"),
]

if settings.API_DOCS_ENABLED:
    # Split view: Swagger UI's init script is a same-origin file (?script), not inline, so the
    # docs page runs under API_DOCS_CSP (config/settings/base.py) without 'unsafe-inline' scripts.
    docs = SpectacularSwaggerSplitView.as_view(url_name="schema")
    urlpatterns += [
        path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
        path("api/docs/", csp_override(settings.API_DOCS_CSP)(docs), name="api-docs"),
    ]

admin_path = admin_mount_path(
    settings.ADMIN_PATH, private=settings.ADMIN_PATH_PRIVATE, urlpatterns=urlpatterns
)
if admin_path:
    urlpatterns.append(path(admin_path, admin.site.urls))
