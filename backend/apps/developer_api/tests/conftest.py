import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.billing import entitlements
from apps.billing import services as billing_services
from apps.billing.models import Plan, Subscription
from apps.developer_api import keys
from apps.message_templates.factories import MessageTemplateFactory, standard_components
from apps.message_templates.models import MessageTemplate
from apps.whatsapp.factories import PhoneNumberFactory, WhatsAppBusinessAccountFactory

URL = "/api/v1/developer/messages/"
PHONE = "+919876543210"


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Rate-limit counters live in the cache; each test starts with none."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def number(workspace):
    waba = WhatsAppBusinessAccountFactory(workspace=workspace)
    return PhoneNumberFactory(waba=waba, is_default=True)


@pytest.fixture
def template(number):
    return MessageTemplateFactory(
        waba=number.waba,
        name="welcome",
        language="en",
        category=MessageTemplate.Category.UTILITY,
        status=MessageTemplate.Status.APPROVED,
        components=standard_components("Hi {{1}}, welcome to {{2}}."),
    )


@pytest.fixture
def new_key(workspace, user):
    return keys.create_key(workspace, name="Website", created_by=user)


def key_client(secret: str | None) -> APIClient:
    client = APIClient()
    if secret:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {secret}")
    return client


@pytest.fixture
def api(new_key):
    return key_client(new_key.secret)


def payload(**overrides) -> dict:
    body = {
        "phone": PHONE,
        "name": "Asha Rao",
        "template": "welcome",
        "values": ["Asha", "Example Store"],
        "whatsapp_permission": True,
        "reference": "user-1001-welcome",
    }
    body.update(overrides)
    return {key: value for key, value in body.items() if value is not None}


def error(response) -> dict:
    return response.json()["error"]


def details(response) -> dict:
    """The error's details without ``request_id``, which every developer API error carries."""
    found = dict(error(response)["details"] or {})
    assert found.pop("request_id") == response.headers["X-Request-Id"]
    return found


def set_status(workspace, status: str) -> None:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status=status)
    entitlements.clear_cache(workspace)


def set_plan(workspace, slug: str) -> None:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(plan=Plan.objects.get(slug=slug))
    entitlements.clear_cache(workspace)
