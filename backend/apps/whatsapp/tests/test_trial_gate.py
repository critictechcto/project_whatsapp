"""Embedded Signup while the subscription is ``awaiting_payment``: one number can be connected
before paying, a second one is refused by the quota."""

import pytest
from django.urls import reverse

from apps.billing import entitlements
from apps.billing import services as billing_services
from apps.billing.models import Subscription
from apps.whatsapp.models import PhoneNumber, WhatsAppBusinessAccount
from common.roles import Role

from .conftest import PHONE_ID, SIGNUP_CODE, WABA_ID

pytestmark = pytest.mark.django_db

EMBEDDED_SIGNUP = reverse("whatsapp:embedded-signup")
SECOND_WABA_ID = "104000000000002"
SECOND_PHONE_ID = "204000000000002"
SECOND_CODE = "signup-code-2"


def set_status(workspace, status: str) -> None:
    subscription = billing_services.get_subscription(workspace)
    Subscription.objects.filter(pk=subscription.pk).update(status=status)
    entitlements.clear_cache(workspace)


def test_one_number_connects_and_a_second_is_refused(
    auth_client, workspace, fake_graph, meta_signup, django_capture_on_commit_callbacks
):
    set_status(workspace, "awaiting_payment")
    fake_graph.add_waba(SECOND_WABA_ID, name="Second Business")
    fake_graph.add_phone_number(
        SECOND_WABA_ID, SECOND_PHONE_ID, display_phone_number="+91 98000 41208"
    )
    fake_graph.add_signup(SECOND_CODE, waba_id=SECOND_WABA_ID)
    client = auth_client(Role.ADMIN)

    with django_capture_on_commit_callbacks(execute=True):
        first = client.post(
            EMBEDDED_SIGNUP,
            {"code": SIGNUP_CODE, "waba_id": WABA_ID, "phone_number_id": PHONE_ID},
        )

    assert first.status_code == 201, first.content
    phone = PhoneNumber.objects.get(phone_number_id=PHONE_ID)
    assert phone.workspace_id == workspace.pk
    # Finishing onboarding (webhook subscription, registration) sends no message.
    assert fake_graph.calls_to("send_message") == []

    # Reconnecting the same number is not a new number.
    with django_capture_on_commit_callbacks(execute=True):
        again = client.post(
            EMBEDDED_SIGNUP,
            {"code": SIGNUP_CODE, "waba_id": WABA_ID, "phone_number_id": PHONE_ID},
        )
    assert again.status_code == 201, again.content

    second = client.post(
        EMBEDDED_SIGNUP,
        {"code": SECOND_CODE, "waba_id": SECOND_WABA_ID, "phone_number_id": SECOND_PHONE_ID},
    )

    assert second.status_code == 409, second.content
    assert second.json()["error"] == {
        "code": "quota_exceeded",
        "message": "Start your trial or choose a plan to add more WhatsApp numbers.",
        "details": {"metric": "whatsapp_numbers", "limit": 1, "used": 1},
    }
    assert not WhatsAppBusinessAccount.objects.filter(waba_id=SECOND_WABA_ID).exists()
    assert not PhoneNumber.objects.filter(phone_number_id=SECOND_PHONE_ID).exists()


def test_the_trial_plan_allows_the_second_number(
    auth_client, workspace, fake_graph, meta_signup, django_capture_on_commit_callbacks
):
    """Once paid (trialing on Complete), the plan's limit applies again."""
    fake_graph.add_waba(SECOND_WABA_ID, name="Second Business")
    fake_graph.add_phone_number(
        SECOND_WABA_ID, SECOND_PHONE_ID, display_phone_number="+91 98000 41208"
    )
    fake_graph.add_signup(SECOND_CODE, waba_id=SECOND_WABA_ID)
    client = auth_client(Role.ADMIN)

    with django_capture_on_commit_callbacks(execute=True):
        assert (
            client.post(
                EMBEDDED_SIGNUP,
                {"code": SIGNUP_CODE, "waba_id": WABA_ID, "phone_number_id": PHONE_ID},
            ).status_code
            == 201
        )
        second = client.post(
            EMBEDDED_SIGNUP,
            {"code": SECOND_CODE, "waba_id": SECOND_WABA_ID, "phone_number_id": SECOND_PHONE_ID},
        )

    assert second.status_code == 201, second.content
    assert PhoneNumber.objects.filter(workspace=workspace).count() == 2
