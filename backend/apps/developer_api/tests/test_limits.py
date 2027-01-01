"""Per-minute limits, the failed-key limit per IP, the cache-down fallback and the daily cap."""

import logging
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.developer_api import keys, services, throttling
from apps.developer_api.models import ApiAccessFailure, ApiRequest
from apps.inbox.models import Message
from common.roles import Role

from .conftest import URL, error, key_client, payload

pytestmark = pytest.mark.django_db

SETTINGS = "/api/v1/developer/settings/"


class BrokenCache:
    """A cache whose every call fails, like Redis being down."""

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise ConnectionError("cache down")

        return fail


@pytest.fixture
def cache_down(monkeypatch):
    monkeypatch.setattr(throttling, "cache", BrokenCache())


def send(client, index, **overrides):
    return client.post(URL, payload(reference=f"ref-{index}", **overrides), format="json")


def test_per_key_limit(settings, api, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"key": 2}
    assert send(api, 1).status_code == 202
    assert send(api, 2).status_code == 202
    response = send(api, 3)
    assert response.status_code == 429
    assert error(response)["code"] == "throttled"
    assert error(response)["details"]["limit"] == "key"
    assert 1 <= int(response.headers["Retry-After"]) <= 60
    assert Message.objects.count() == 2


def test_per_workspace_limit_covers_every_key(settings, api, workspace, user, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"workspace": 2}
    second = key_client(keys.create_key(workspace, name="Two", created_by=user).secret)
    assert send(api, 1).status_code == 202
    assert send(second, 2).status_code == 202
    response = send(second, 3)
    assert response.status_code == 429
    assert error(response)["details"]["limit"] == "workspace"


def test_many_keys_dont_multiply_the_workspace_limit(settings, workspace, user, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"workspace": 3}
    clients = [
        key_client(keys.create_key(workspace, name=f"k{i}", created_by=user).secret)
        for i in range(5)
    ]
    codes = [send(client, index).status_code for index, client in enumerate(clients)]
    assert codes == [202, 202, 202, 429, 429]


def test_failed_keys_block_the_ip(settings, api, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"ip_failures": 3}
    bad = key_client("upc_live_wrongwrongwrongwrongwrongwrongwrongwrongwr")
    for _ in range(3):
        assert bad.post(URL, payload(), format="json").status_code == 401
    blocked = bad.post(URL, payload(), format="json")
    assert blocked.status_code == 429
    assert error(blocked)["details"]["limit"] == "ip"
    # Junk keys from a shared IP never block a valid key from the same IP.
    assert api.post(URL, payload(), format="json").status_code == 202
    other_ip = bad.post(URL, payload(), format="json", REMOTE_ADDR="198.51.100.7")
    assert other_ip.status_code == 401


def test_a_spoofed_forwarded_for_neither_dodges_nor_moves_the_ip_limit(settings, api, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"ip_failures": 2}
    bad = key_client("upc_live_wrongwrongwrongwrongwrongwrongwrongwrongwr")
    for index in range(2):
        bad.post(URL, payload(), format="json", HTTP_X_FORWARDED_FOR=f"203.0.113.{index}")
    response = bad.post(URL, payload(), format="json", HTTP_X_FORWARDED_FOR="203.0.113.99")
    assert response.status_code == 429
    assert set(ApiAccessFailure.objects.values_list("ip", flat=True)) == {"127.0.0.1"}


def test_cache_down_falls_back_to_counting_logged_requests(
    settings, api, template, cache_down, caplog
):
    settings.DEVELOPER_API_RATE_LIMITS = {"key": 2, "workspace": 100}
    caplog.set_level(logging.WARNING)
    assert send(api, 1).status_code == 202
    assert send(api, 2).status_code == 202
    response = send(api, 3)
    assert response.status_code == 429
    assert error(response)["details"]["limit"] == "key"
    assert 1 <= int(response.headers["Retry-After"]) <= 60
    assert "rate limit cache unavailable" in caplog.text
    assert Message.objects.count() == 2


def test_cache_down_workspace_limit_uses_the_database_too(
    settings, api, workspace, user, template, cache_down
):
    settings.DEVELOPER_API_RATE_LIMITS = {"key": 100, "workspace": 2}
    second = key_client(keys.create_key(workspace, name="Two", created_by=user).secret)
    assert send(api, 1).status_code == 202
    assert send(second, 2).status_code == 202
    response = send(second, 3)
    assert response.status_code == 429
    assert error(response)["details"]["limit"] == "workspace"


def test_cache_down_the_ip_limit_fails_open_but_keys_are_still_checked(
    settings, api, template, cache_down
):
    settings.DEVELOPER_API_RATE_LIMITS = {"ip_failures": 1}
    bad = key_client("upc_live_wrongwrongwrongwrongwrongwrongwrongwrongwr")
    for _ in range(3):
        assert bad.post(URL, payload(), format="json").status_code == 401
    assert send(api, 1).status_code == 202


# --- Daily cap ----------------------------------------------------------------------------------


def test_daily_cap(api, workspace, template):
    services.set_daily_limit(workspace, 2)
    assert send(api, 1).status_code == 202
    assert send(api, 2).status_code == 202
    response = send(api, 3)
    assert response.status_code == 429
    assert error(response)["code"] == "daily_limit_reached"
    assert error(response)["details"]["limit"] == 2
    assert int(response.headers["Retry-After"]) > 60
    assert Message.objects.count() == 2
    # The refused request didn't use up its reference.
    services.set_daily_limit(workspace, 3)
    assert send(api, 3).status_code == 202


def test_daily_cap_counts_the_last_24_hours(api, workspace, template):
    services.set_daily_limit(workspace, 1)
    assert send(api, 1).status_code == 202
    ApiRequest.objects.filter(outcome="accepted").update(
        created_at=timezone.now() - timedelta(hours=25)
    )
    assert send(api, 2).status_code == 202


def test_daily_cap_holds_with_the_cache_down(api, workspace, template, cache_down):
    services.set_daily_limit(workspace, 1)
    assert send(api, 1).status_code == 202
    assert error(send(api, 2))["code"] == "daily_limit_reached"


def test_replays_dont_count_against_the_cap(api, workspace, template):
    services.set_daily_limit(workspace, 1)
    assert send(api, 1).status_code == 202
    assert send(api, 1).status_code == 202  # the same request again


def test_owners_and_admins_set_the_daily_cap(auth_client, workspace, api, template):
    body = auth_client().get(SETTINGS).json()
    assert body == {
        "daily_limit": 1000,
        "daily_limit_default": 1000,
        "daily_limit_max": 10000,
        "accepted_last_24h": 0,
    }
    send(api, 1)
    response = auth_client(Role.ADMIN).patch(SETTINGS, {"daily_limit": 50}, format="json")
    assert response.status_code == 200
    assert response.json()["daily_limit"] == 50
    assert response.json()["accepted_last_24h"] == 1
    assert response.headers["Cache-Control"] == "no-store"
    for value in (0, 10001, "lots"):
        assert (
            auth_client().patch(SETTINGS, {"daily_limit": value}, format="json").status_code == 400
        )


@pytest.mark.parametrize("role", [Role.AGENT, Role.VIEWER])
def test_agents_and_viewers_cant_see_or_change_the_cap(auth_client, role):
    client = auth_client(role)
    assert client.get(SETTINGS).status_code == 403
    assert client.patch(SETTINGS, {"daily_limit": 5}, format="json").status_code == 403


def test_the_cap_is_per_workspace(auth_client, workspace, other_workspace):
    auth_client(workspace=other_workspace).patch(SETTINGS, {"daily_limit": 7}, format="json")
    assert auth_client().get(SETTINGS).json()["daily_limit"] == 1000
