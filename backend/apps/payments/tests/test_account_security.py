"""Who may change the gateway account, and the email every owner gets when it changes."""

import html

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives

from apps.payments import tasks
from apps.payments.factories import PaymentAccountFactory
from apps.payments.models import PaymentAccount
from apps.tenants.factories import MembershipFactory
from apps.tenants.models import Invitation, Membership
from common.roles import Role

pytestmark = pytest.mark.django_db

ACCOUNT = "/api/v1/payments/account/"
VERIFY = f"{ACCOUNT}verify/"
ROTATE = f"{ACCOUNT}rotate-webhook/"
SECRET = "sk-very-secret-value"
SETTING_FIELDS = ("provider", "mode", "key_id", "key_secret", "webhook_secret", "webhook_token")


@pytest.fixture
def account(workspace):
    return PaymentAccountFactory(workspace=workspace, key_id="rzp_test_Abc123", mode="test")


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """Run a request with its on-commit work (Celery is eager)."""

    def run(call, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return call(*args, **kwargs)

    return run


def patch(client, data):
    return client.patch(ACCOUNT, data, format="json")


def settings_of(account) -> dict:
    account.refresh_from_db()
    return {name: getattr(account, name) for name in SETTING_FIELDS}


# --- Roles --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"key_id": "rzp_test_Rogue1"},
        {"key_secret": "rogue"},
        {"webhook_secret": "rogue"},
        {"provider": "cashfree"},
        {"mode": "live"},
        {},
    ],
)
def test_admins_cannot_change_the_account(auth_client, account, commit, payload):
    before = settings_of(account)

    response = commit(patch, auth_client(Role.ADMIN), payload)

    assert response.status_code == 403, response.content
    assert response.json()["error"]["code"] == "insufficient_role"
    assert settings_of(account) == before
    assert mail.outbox == []


def test_admins_cannot_create_an_account(auth_client, workspace):
    response = patch(auth_client(Role.ADMIN), {"key_id": "rzp_live_Rogue1", "key_secret": SECRET})

    assert response.status_code == 403
    assert not PaymentAccount.objects.filter(workspace=workspace).exists()


def test_admins_read_and_verify_but_cannot_rotate_or_delete(auth_client, account, fake_payments):
    client = auth_client(Role.ADMIN)
    before = settings_of(account)

    assert client.get(ACCOUNT).status_code == 200
    assert client.post(VERIFY).status_code == 200
    assert client.post(ROTATE).status_code == 403
    assert client.delete(ACCOUNT).status_code == 403
    assert settings_of(account) == before


def test_an_admin_cannot_become_or_make_an_owner(auth_client, workspace, django_user_model):
    admin = MembershipFactory(workspace=workspace, role=Role.ADMIN)
    colleague = MembershipFactory(workspace=workspace, role=Role.ADMIN)
    client = auth_client(Role.ADMIN, user=admin.user)

    for member in (admin, colleague):
        response = client.patch(
            f"/api/v1/workspaces/members/{member.pk}/", {"role": "owner"}, format="json"
        )
        assert response.status_code == 403, response.content
    invite = client.post(
        "/api/v1/workspaces/invitations/",
        {"email": "friend@example.test", "role": "owner"},
        format="json",
    )

    assert invite.status_code == 403, invite.content
    assert Membership.objects.filter(workspace=workspace, role=Role.OWNER).count() == 1
    assert not Invitation.objects.filter(workspace=workspace).exists()


# --- Emails -------------------------------------------------------------------------------------


def test_every_owner_is_emailed_about_a_change(auth_client, workspace, user, account, commit):
    second_owner = MembershipFactory(workspace=workspace, role=Role.OWNER).user
    MembershipFactory(workspace=workspace, role=Role.ADMIN)
    inactive = MembershipFactory(workspace=workspace, role=Role.OWNER).user
    inactive.is_active = False
    inactive.save()

    response = commit(
        patch, auth_client(Role.OWNER), {"key_id": "rzp_live_New123", "key_secret": SECRET}
    )

    assert response.status_code == 200, response.content
    assert {tuple(message.to) for message in mail.outbox} == {
        (user.email,),
        (second_owner.email,),
    }
    for message in mail.outbox:
        [(html_body, _)] = message.alternatives
        for body in (message.body, html.unescape(html_body)):
            assert workspace.name in body
            assert user.email in body
            assert "Razorpay" in body
            assert "Mode: Live" in body
            assert "Changed: Mode (test or live), Key id (App ID), Key secret" in body
            assert "didn't expect" in body
            assert "Webhook secret" not in body
            assert f"/app/w/{workspace.pk}/store/payments" in body
        for text in (message.subject, message.body, html_body, str(message.extra_headers)):
            assert SECRET not in text
            assert "rzp_live_New123" not in text
            assert "rzp_test_Abc123" not in text


def test_creating_switching_and_deleting_are_emailed(auth_client, workspace, user, commit):
    client = auth_client(Role.OWNER)

    commit(patch, client, {"key_id": "rzp_test_Abc123", "key_secret": SECRET})
    commit(patch, client, {"webhook_secret": "wh-secret-value"})
    commit(patch, client, {"provider": "cashfree"})
    commit(
        patch,
        client,
        {"provider": "cashfree", "key_id": "APP1", "key_secret": SECRET, "mode": "live"},
    )
    commit(client.delete, ACCOUNT)

    subjects = [message.subject for message in mail.outbox]
    assert subjects == [
        f"Payment gateway connected for {workspace.name}",
        *[f"Payment gateway settings changed for {workspace.name}"] * 3,
        f"Payment gateway disconnected for {workspace.name}",
    ]
    bodies = [message.body for message in mail.outbox]
    assert "Changed: Webhook secret\n" in bodies[1]
    assert (
        "Changed: Payment gateway, Mode (test or live), Key id (App ID), Key secret, "
        "Webhook secret" in bodies[2]
    )
    assert "Gateway: Cashfree\nMode: Not set" in bodies[2]
    assert "Removed: Mode (test or live), Key id (App ID), Key secret" in bodies[4]
    assert "Gateway: Cashfree\nMode: Live" in bodies[4]
    assert "wh-secret-value" not in "".join(bodies)


def test_nothing_is_sent_when_nothing_changes(auth_client, workspace, account, commit):
    client = auth_client(Role.OWNER)
    same = {
        "provider": "razorpay",
        "mode": "test",
        "key_id": " rzp_test_Abc123 ",
        "key_secret": account.key_secret,
        "webhook_secret": account.webhook_secret,
    }

    assert commit(patch, client, same).json()["status"] == "verified"
    assert commit(patch, client, {}).status_code == 200
    assert commit(patch, client, {"key_id": "nonsense"}).status_code == 400
    assert commit(client.post, ROTATE).status_code == 200
    account.delete()
    assert commit(client.delete, ACCOUNT).status_code == 204

    assert mail.outbox == []


def test_the_change_is_saved_when_the_broker_is_down(auth_client, account, commit, monkeypatch):
    def unreachable(**kwargs):
        raise ConnectionError("broker down")

    monkeypatch.setattr(tasks.send_account_changed_email, "delay", unreachable)

    response = commit(patch, auth_client(Role.OWNER), {"key_secret": SECRET})

    assert response.status_code == 200, response.content
    account.refresh_from_db()
    assert account.key_secret == SECRET


def test_the_change_is_saved_when_the_mail_server_is_down(
    auth_client, workspace, account, commit, monkeypatch
):
    def refuse(self, fail_silently=False):
        raise TimeoutError("mail server down")

    monkeypatch.setattr(EmailMultiAlternatives, "send", refuse)

    response = commit(auth_client(Role.OWNER).delete, ACCOUNT)

    assert response.status_code == 204
    assert not PaymentAccount.objects.filter(workspace=workspace).exists()


def test_a_failed_email_is_retried_with_the_same_key(
    auth_client, workspace, user, account, monkeypatch
):
    sent = []
    original = EmailMultiAlternatives.send

    def flaky(self, fail_silently=False):
        sent.append(dict(self.extra_headers))
        if len(sent) == 1:
            raise TimeoutError("mail server down")
        return original(self, fail_silently=fail_silently)

    monkeypatch.setattr(EmailMultiAlternatives, "send", flaky)
    kwargs = {
        "workspace_id": str(workspace.pk),
        "owner_id": str(user.pk),
        "actor_id": None,
        "action": "updated",
        "fields": ["key_secret"],
        "provider": "razorpay",
        "mode": "test",
        "changed_at": "2026-12-19T10:00:00+00:00",
        "change_id": "abc",
    }

    tasks.send_account_changed_email.apply(kwargs=kwargs, throw=False)

    assert len(sent) == 2
    assert sent[0] == sent[1]
    assert list(sent[0].values()) == [f"payment-account:abc:{user.pk}"]
    [message] = mail.outbox
    assert "19 Dec 2026, 15:30 (Asia/Kolkata)" in message.body
    assert "Changed by" not in message.body


def test_names_are_escaped_and_kept_on_one_line(auth_client, workspace, user, account, commit):
    workspace.name = '<a href="https://evil.test">Shop</a>'
    workspace.save()
    user.full_name = "Asha\nGateway: Fake <b>x</b>"
    user.save()

    commit(patch, auth_client(Role.OWNER), {"key_secret": SECRET})

    [message] = mail.outbox
    [(html_body, _)] = message.alternatives
    assert '<a href="https://evil.test">' not in html_body
    assert "<b>x</b>" not in html_body
    assert "&lt;b&gt;x&lt;/b&gt;" in html_body
    assert "\nGateway: Fake" not in message.body
    assert "Changed by: Asha Gateway: Fake <b>x</b> (" in message.body
    assert "\n" not in message.subject
