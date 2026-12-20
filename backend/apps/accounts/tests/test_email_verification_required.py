"""``User.email_verification_required`` and the three ways to confirm an email."""

from datetime import timedelta

import pytest
from django.core import mail
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from apps.accounts import tasks, tokens
from apps.accounts.factories import UserFactory
from apps.tenants.factories import InvitationFactory
from apps.tenants.models import Invitation
from common.testing import assert_email_not_verified, make_api_client

from .test_email_flows import NEW_PASSWORD, link_token

pytestmark = pytest.mark.django_db

ME = reverse("accounts:me")
REGISTER = reverse("accounts:register")
INVITATIONS = reverse("tenants:invitation-list")


@pytest.fixture(autouse=True)
def clear_throttles():
    cache.clear()
    yield
    cache.clear()


def required(user) -> bool:
    return make_api_client(user).get(ME).json()["email_verification_required"]


def register(api_client):
    response = api_client.post(
        REGISTER, {"email": "priya@example.com", "password": "a-Very-long-pass-42"}
    )
    assert response.status_code == 201, response.content
    return response.json()["user"]["email_verification_required"]


def test_off(api_client, user):
    assert required(user) is False
    assert register(api_client) is False


def test_on(api_client, user, email_verification_on):
    older = UserFactory(date_joined=timezone.now() - timedelta(days=2))
    verified = UserFactory(email_verified_at=timezone.now())

    assert required(user) is True
    assert required(older) is False
    assert required(verified) is False
    assert register(api_client) is True


def test_field_is_read_only(user, email_verification_on):
    response = make_api_client(user).patch(
        ME, {"email_verification_required": False, "full_name": "Asha"}, format="json"
    )

    assert response.status_code == 200
    assert response.json()["full_name"] == "Asha"
    assert response.json()["email_verification_required"] is True


def _by_link(user):
    body = {"token": tokens.make_verification_token(user)}
    return make_api_client().post(reverse("accounts:email-verify"), body)


def _by_password_reset(user):
    tasks.send_password_reset_email.delay(str(user.pk)).get()
    [message] = mail.outbox
    body = {"token": link_token(message, "/app/reset-password"), "new_password": NEW_PASSWORD}
    return make_api_client().post(reverse("accounts:password-reset-confirm"), body)


def _by_invitation(user):
    InvitationFactory(email=user.email, token_hash=Invitation.hash_token("t-ok"))
    return make_api_client(user).post(reverse("tenants:invitation-accept"), {"token": "t-ok"})


@pytest.mark.parametrize("confirm", [_by_link, _by_password_reset, _by_invitation])
def test_confirming_lifts_the_block_at_once(confirm, user, auth_client, email_verification_on):
    client = auth_client()
    invite = {"email": "neha@example.com", "role": "agent"}
    assert_email_not_verified(client.post(INVITATIONS, invite))

    assert confirm(user).status_code in (200, 204)

    assert required(user) is False
    response = client.post(INVITATIONS, invite)  # same access token
    assert response.status_code == 201, response.content
