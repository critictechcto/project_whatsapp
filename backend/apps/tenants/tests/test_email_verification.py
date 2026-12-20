"""Inviting people needs a confirmed email while EMAIL_VERIFICATION_REQUIRED_FROM applies."""

from datetime import timedelta

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.accounts.factories import UserFactory
from apps.tenants.factories import InvitationFactory, MembershipFactory
from apps.tenants.models import Invitation, Workspace
from common.roles import Role
from common.testing import assert_email_not_verified, make_api_client

pytestmark = pytest.mark.django_db

INVITATIONS = reverse("tenants:invitation-list")
INVITE = {"email": "neha@example.com", "role": "agent"}


def test_inviting_is_blocked_and_changes_nothing(
    auth_client, workspace, email_verification_on, django_capture_on_commit_callbacks
):
    open_invitation = InvitationFactory(workspace=workspace, email=INVITE["email"])

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        resend = auth_client().post(INVITATIONS, INVITE)
        new = auth_client(Role.ADMIN).post(INVITATIONS, {**INVITE, "email": "ravi@example.com"})
        invalid = auth_client().post(INVITATIONS, {})

    for response in (resend, new, invalid):
        assert_email_not_verified(response)
    assert callbacks == [] and mail.outbox == []
    assert list(Invitation.objects.all()) == [open_invitation]
    open_invitation.refresh_from_db()
    assert open_invitation.revoked_at is None


def test_role_is_checked_first(auth_client, email_verification_on):
    response = auth_client(Role.AGENT).post(INVITATIONS, INVITE)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "insufficient_role"


@pytest.mark.parametrize(
    "fields",
    [
        {"email_verified_at": timezone.now()},
        {"date_joined": timezone.now() - timedelta(days=2)},
    ],
)
def test_verified_and_older_accounts_invite(auth_client, email_verification_on, fields):
    client = auth_client(Role.ADMIN, user=UserFactory(**fields))

    assert client.post(INVITATIONS, INVITE).status_code == 201


@pytest.mark.parametrize("value", ["", "soon"])
def test_rule_off(auth_client, settings, value):
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = value

    assert auth_client().post(INVITATIONS, INVITE).status_code == 201


def test_everything_else_stays_open(auth_client, user, workspace, email_verification_on):
    client = auth_client()
    invitation = InvitationFactory(workspace=workspace)
    member = MembershipFactory(workspace=workspace, role=Role.AGENT)

    assert client.get(INVITATIONS).status_code == 200
    url = reverse("tenants:invitation-detail", args=[invitation.pk])
    assert client.delete(url).status_code == 204
    url = reverse("tenants:member-detail", args=[member.pk])
    assert client.patch(url, {"role": "viewer"}).status_code == 200
    assert client.delete(url).status_code == 204
    created = make_api_client(user).post(reverse("tenants:workspace-list"), {"name": "Second"})
    assert created.status_code == 201, created.content
    assert Workspace.objects.filter(name="Second").exists()
