"""Owners and admins are emailed when a key is created or cancelled; never the key."""

from unittest import mock

import pytest
from django.core import mail

from apps.developer_api import keys
from apps.developer_api.models import ApiKey
from common.roles import Role

pytestmark = pytest.mark.django_db

KEYS = "/api/v1/developer/keys/"


def test_owners_and_admins_are_emailed_on_create_and_cancel(
    auth_client, workspace, django_capture_on_commit_callbacks
):
    admin = auth_client(Role.ADMIN)
    auth_client(Role.AGENT)
    auth_client(Role.VIEWER)
    with django_capture_on_commit_callbacks(execute=True):
        response = admin.post(KEYS, {"name": "Website"}, format="json")
    secret = response.json()["key"]
    assert len(mail.outbox) == 2  # the owner and the admin, not the agent or the viewer
    for message in mail.outbox:
        assert "API key created" in message.subject
        body = message.body + message.alternatives[0][0]
        assert "Website" in body and response.json()["prefix"] in body
        assert secret not in body
        assert secret[len("upc_live_") + 8 :] not in body

    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        admin.post(f"{KEYS}{response.json()['id']}/cancel/")
        admin.post(f"{KEYS}{response.json()['id']}/cancel/")  # no second email
    assert len(mail.outbox) == 2
    assert all("API key cancelled" in message.subject for message in mail.outbox)


def test_a_mail_failure_never_undoes_the_key_action(
    auth_client, workspace, django_capture_on_commit_callbacks
):
    with (
        mock.patch("apps.developer_api.tasks.send_or_retry", side_effect=RuntimeError("smtp")),
        django_capture_on_commit_callbacks(execute=True),
    ):
        response = auth_client().post(KEYS, {"name": "Website"}, format="json")
    assert response.status_code == 201
    assert ApiKey.objects.filter(pk=response.json()["id"], cancelled_at__isnull=True).exists()


def test_the_key_row_records_who_and_when(auth_client, workspace, user):
    new = keys.create_key(workspace, name="Website", created_by=user)
    keys.cancel_key(new.api_key, by=user)
    new.api_key.refresh_from_db()
    assert new.api_key.created_by == user and new.api_key.created_at
    assert new.api_key.cancelled_by == user and new.api_key.cancelled_at
