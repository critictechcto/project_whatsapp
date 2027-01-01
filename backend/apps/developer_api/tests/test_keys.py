import hashlib

import pytest

from apps.developer_api import keys
from apps.developer_api.models import ApiKey
from apps.tenants.models import Membership
from common.roles import Role
from common.testing import assert_tenant_isolated

from .conftest import URL, error, key_client, payload

KEYS = "/api/v1/developer/keys/"

pytestmark = pytest.mark.django_db


def test_owner_creates_a_key_shown_once(auth_client, workspace):
    response = auth_client().post(KEYS, {"name": "Website"}, format="json")
    assert response.status_code == 201, response.content
    body = response.json()
    secret = body["key"]
    assert secret.startswith("upc_live_") and len(secret) >= 50
    assert body["prefix"] == secret[: len("upc_live_") + 8]
    assert body["status"] == "active"
    assert body["created_by_is_member"] is True

    api_key = ApiKey.objects.get(pk=body["id"])
    assert api_key.key_hash == hashlib.sha256(secret.encode()).hexdigest()
    assert secret not in str(api_key.__dict__)

    listed = auth_client().get(KEYS).json()
    assert [item["id"] for item in listed] == [body["id"]]
    assert "key" not in listed[0]
    assert secret not in str(listed)


def test_admin_may_manage_keys_but_agents_and_viewers_may_not(auth_client):
    assert auth_client(Role.ADMIN).post(KEYS, {"name": "Shop"}, format="json").status_code == 201
    for role in (Role.AGENT, Role.VIEWER):
        client = auth_client(role)
        assert client.get(KEYS).status_code == 403
        assert client.post(KEYS, {"name": "x"}, format="json").status_code == 403


def test_blank_name_is_refused(auth_client):
    response = auth_client().post(KEYS, {"name": "   "}, format="json")
    assert response.status_code == 400
    assert error(response)["code"] == "invalid"


def test_active_keys_are_capped(auth_client, workspace, user):
    for index in range(keys.MAX_ACTIVE_KEYS):
        keys.create_key(workspace, name=f"key {index}", created_by=user)
    response = auth_client().post(KEYS, {"name": "one more"}, format="json")
    assert response.status_code == 409
    assert error(response)["code"] == "api_key_limit"

    keys.cancel_key(ApiKey.objects.filter(workspace=workspace).first(), by=user)
    assert auth_client().post(KEYS, {"name": "one more"}, format="json").status_code == 201


def test_cancelling_takes_effect_on_the_next_request(auth_client, new_key, template):
    api = key_client(new_key.secret)
    assert api.post(URL, payload(reference="a"), format="json").status_code == 202

    response = auth_client().post(f"{KEYS}{new_key.api_key.pk}/cancel/")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert response.json()["cancelled_by_name"]

    refused = api.post(URL, payload(reference="b"), format="json")
    assert refused.status_code == 401
    assert error(refused)["code"] == "invalid_api_key"

    again = auth_client().post(f"{KEYS}{new_key.api_key.pk}/cancel/")
    assert again.status_code == 200
    assert again.json()["cancelled_at"] == response.json()["cancelled_at"]


def test_keys_are_tenant_isolated(auth_client, other_workspace, new_key):
    other = auth_client(workspace=other_workspace)
    assert_tenant_isolated(other, object_id=new_key.api_key.pk, list_url=KEYS)
    assert other.post(f"{KEYS}{new_key.api_key.pk}/cancel/").status_code == 404
    new_key.api_key.refresh_from_db()
    assert new_key.api_key.is_active


def test_a_removed_creator_is_marked_and_the_key_keeps_working(auth_client, workspace, template):
    admin_client = auth_client(Role.ADMIN)
    created = admin_client.post(KEYS, {"name": "Agency"}, format="json").json()
    creator = ApiKey.objects.get(pk=created["id"]).created_by
    Membership.objects.filter(workspace=workspace, user=creator).delete()

    listed = {item["id"]: item for item in auth_client().get(KEYS).json()}
    assert listed[created["id"]]["created_by_is_member"] is False
    assert listed[created["id"]]["created_by_name"] == creator.get_full_name()

    response = key_client(created["key"]).post(URL, payload(), format="json")
    assert response.status_code == 202


def test_a_key_never_opens_dashboard_endpoints(new_key, workspace):
    client = key_client(new_key.secret)
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {new_key.secret}", HTTP_X_WORKSPACE_ID=str(workspace.pk)
    )
    for url in (
        KEYS,
        "/api/v1/developer/requests/",
        "/api/v1/contacts/",
        "/api/v1/inbox/conversations/",
    ):
        response = client.get(url)
        assert response.status_code == 401, (url, response.content)
        assert new_key.secret not in response.content.decode()


def test_a_dashboard_token_never_opens_the_public_api(auth_client, template):
    client = auth_client()  # JWT and X-Workspace-ID
    response = client.post(URL, payload(), format="json")
    assert response.status_code == 401
    assert error(response)["code"] == "invalid_api_key"
    # Without the workspace header too.
    client.credentials(HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"])
    response = client.post(URL, payload(), format="json")
    assert response.status_code == 401
    assert error(response)["code"] == "invalid_api_key"


@pytest.mark.parametrize(
    "header",
    [None, "Bearer", "Bearer upc_live_", "Bearer upc_live_nottherealkey000000000000", "Token x"],
)
def test_missing_or_wrong_keys_are_401(header, template):
    client = key_client(None)
    if header:
        client.credentials(HTTP_AUTHORIZATION=header)
    response = client.post(URL, payload(), format="json")
    assert response.status_code == 401
    assert error(response)["code"] == "invalid_api_key"
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


def test_last_used_is_recorded(api, new_key, template, auth_client):
    assert new_key.api_key.last_used_at is None
    api.post(URL, payload(), format="json")
    new_key.api_key.refresh_from_db()
    assert new_key.api_key.last_used_at is not None
    assert new_key.api_key.last_used_ip == "127.0.0.1"
    listed = auth_client().get(KEYS).json()[0]
    assert listed["last_used_ip"] == "127.0.0.1" and listed["last_used_at"]


def test_a_key_of_an_inactive_workspace_is_refused(api, workspace, template):
    type(workspace).objects.filter(pk=workspace.pk).update(is_active=False)
    response = api.post(URL, payload(), format="json")
    assert response.status_code == 401
