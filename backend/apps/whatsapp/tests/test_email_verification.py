"""Connecting a number needs a confirmed email while EMAIL_VERIFICATION_REQUIRED_FROM applies."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.factories import UserFactory
from apps.whatsapp.factories import PhoneNumberFactory, WhatsAppBusinessAccountFactory
from apps.whatsapp.models import PhoneNumber, WhatsAppBusinessAccount
from common.roles import Role
from common.testing import assert_email_not_verified

from .conftest import WABA_ID
from .test_api import EMBEDDED_SIGNUP, SIGNUP_CONFIG, account_url, phone_url, signup_body

pytestmark = pytest.mark.django_db

Status = WhatsAppBusinessAccount.Status
Registration = PhoneNumber.RegistrationStatus
RERUNS = ("resync", "retry-registration")


def rows():
    return (
        list(WhatsAppBusinessAccount.objects.order_by("pk").values()),
        list(PhoneNumber.objects.order_by("pk").values()),
    )


def rerun(client, name, phone):
    url = account_url(phone.waba, name) if name == "resync" else phone_url(phone, name)
    return client.post(url)


@pytest.mark.parametrize("overrides", [{}, {"coexistence": True}, {"code": ""}])
def test_signup_is_blocked_before_meta(
    auth_client, fake_graph, meta_signup, email_verification_on, overrides
):
    response = auth_client().post(EMBEDDED_SIGNUP, signup_body(**overrides), format="json")

    assert_email_not_verified(response)
    assert fake_graph.calls == []
    assert rows() == ([], [])


def test_reconnecting_is_blocked(
    auth_client, workspace, fake_graph, meta_signup, email_verification_on
):
    WhatsAppBusinessAccountFactory(
        workspace=workspace, waba_id=WABA_ID, status=Status.DISCONNECTED, access_token=""
    )
    before = rows()

    assert_email_not_verified(auth_client().post(EMBEDDED_SIGNUP, signup_body()))
    assert fake_graph.calls == []
    assert rows() == before


def test_role_is_checked_first(auth_client, fake_graph, meta_signup, email_verification_on):
    response = auth_client(Role.AGENT).post(EMBEDDED_SIGNUP, signup_body())

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "insufficient_role"


@pytest.mark.parametrize(
    "fields",
    [
        {"email_verified_at": timezone.now()},
        {"date_joined": timezone.now() - timedelta(days=2)},
    ],
)
def test_verified_and_older_accounts_connect(
    auth_client, fake_graph, meta_signup, email_verification_on, fields
):
    client = auth_client(Role.ADMIN, user=UserFactory(**fields))

    assert client.post(EMBEDDED_SIGNUP, signup_body()).status_code == 201


@pytest.mark.parametrize("value", ["", "soon"])
def test_rule_off(auth_client, fake_graph, meta_signup, settings, value):
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = value

    assert auth_client().post(EMBEDDED_SIGNUP, signup_body()).status_code == 201


@pytest.mark.parametrize("name", RERUNS)
@pytest.mark.parametrize(
    "status, registration, coexistence",
    [
        (Status.ACTIVE, Registration.FAILED, False),
        (Status.ACTIVE, Registration.PENDING, False),
        (Status.PENDING, Registration.REGISTERED, False),
        (Status.PENDING, Registration.PENDING, True),
    ],
)
def test_finishing_a_connection_is_blocked(
    auth_client,
    workspace,
    fake_graph,
    email_verification_on,
    django_capture_on_commit_callbacks,
    name,
    status,
    registration,
    coexistence,
):
    phone = PhoneNumberFactory(
        waba__workspace=workspace,
        waba__status=status,
        registration_status=registration,
        is_coexistence=coexistence,
    )
    before = rows()

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        assert_email_not_verified(rerun(auth_client(), name, phone))
    assert callbacks == [] and fake_graph.calls == []
    assert rows() == before


def test_retry_on_a_live_number_does_not_register_another(
    auth_client, workspace, fake_graph, email_verification_on
):
    live = PhoneNumberFactory(waba__workspace=workspace)
    PhoneNumberFactory(waba=live.waba, registration_status=Registration.PENDING)

    assert_email_not_verified(rerun(auth_client(), "retry-registration", live))


def test_maintaining_a_live_number_stays_open(
    auth_client, workspace, fake_graph, email_verification_on
):
    client = auth_client()
    phone = PhoneNumberFactory(waba__workspace=workspace)
    # Coexistence numbers are never registered, so they don't count as unfinished.
    PhoneNumberFactory(
        waba=phone.waba, is_coexistence=True, registration_status=Registration.PENDING
    )
    fake_graph.add_phone_number(phone.waba.waba_id, phone.phone_number_id)

    assert client.get(SIGNUP_CONFIG).status_code == 200
    for name in RERUNS:
        assert rerun(client, name, phone).status_code == 202
    for name in ("refresh", "set-default"):
        assert client.post(phone_url(phone, name)).status_code == 200
    assert client.delete(account_url(phone.waba)).status_code == 204
