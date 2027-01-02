"""Client IP handling: only the platform's header is trusted when it is configured (production);
an address that can't be confirmed is recorded as unknown, and unknown traffic works normally."""

import pytest
from django.test import RequestFactory

from apps.developer_api import throttling
from apps.developer_api.client_ip import client_ip
from apps.developer_api.models import ApiAccessFailure, ApiRequest
from common.testing import assert_tenant_isolated

from .conftest import URL, error, key_client, payload

pytestmark = pytest.mark.django_db

ACTIVITY = "/api/v1/developer/requests/"
KEYS = "/api/v1/developer/keys/"
SETTINGS = "/api/v1/developer/settings/"
HEADER = "do-connecting-ip"
BAD_KEY = "upc_live_wrongwrongwrongwrongwrongwrongwrongwrongwr"


@pytest.fixture
def production_ip(settings):
    """The production setting: the platform's header is configured."""
    settings.CLIENT_IP_HEADER = HEADER


def request_with(**meta):
    request = RequestFactory().post(URL)
    request.META.pop("REMOTE_ADDR", None)
    request.META.update(meta)
    return request


# --- Reading the address --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("203.0.113.9", "203.0.113.9"),
        (" 203.0.113.9 ", "203.0.113.9"),
        ("2001:DB8::1", "2001:db8::1"),
        ("2001:db8:0:0:0:0:0:1", "2001:db8::1"),
    ],
)
def test_one_valid_header_value_gives_that_ip(production_ip, value, expected):
    assert client_ip(request_with(HTTP_DO_CONNECTING_IP=value)) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        "garbage",
        "unknown",
        "999.1.1.1",
        "203.0.113",
        "01.2.3.4",
        "203.0.113.9,198.51.100.1",  # a repeated header, as Django joins it
        "203.0.113.9, 198.51.100.1",
        "203.0.113.9 198.51.100.1",
        "fe80::1%eth0",
        "2001:db8::1/64",
        "2001:db8::" + ":1" * 20,
    ],
)
def test_a_missing_invalid_or_repeated_header_is_unknown(production_ip, value):
    meta = {"REMOTE_ADDR": "198.51.100.5"}
    if value is not None:
        meta["HTTP_DO_CONNECTING_IP"] = value
    assert client_ip(request_with(**meta)) == ""


def test_remote_addr_is_ignored_when_the_header_is_configured(production_ip):
    assert client_ip(request_with(REMOTE_ADDR="198.51.100.5")) == ""
    assert (
        client_ip(request_with(REMOTE_ADDR="198.51.100.5", HTTP_DO_CONNECTING_IP="203.0.113.9"))
        == "203.0.113.9"
    )


def test_without_a_configured_header_remote_addr_is_used(settings):
    settings.CLIENT_IP_HEADER = ""
    request = request_with(REMOTE_ADDR="198.51.100.5", HTTP_DO_CONNECTING_IP="203.0.113.9")
    assert client_ip(request) == "198.51.100.5"
    assert client_ip(request_with(REMOTE_ADDR="not-an-ip")) == ""


def test_a_drf_request_works_too(production_ip):
    from rest_framework.request import Request

    request = Request(request_with(HTTP_DO_CONNECTING_IP="203.0.113.9"))
    assert client_ip(request) == "203.0.113.9"


# --- Valid requests with a confirmed address ----------------------------------------------------


def test_a_valid_request_with_the_header_is_unchanged(production_ip, api, new_key, template):
    response = api.post(URL, payload(), format="json", HTTP_DO_CONNECTING_IP="203.0.113.9")
    assert response.status_code == 202
    row = ApiRequest.objects.get()
    assert row.outcome == "accepted" and row.ip == "203.0.113.9" and row.new_ip is True
    new_key.api_key.refresh_from_db()
    assert new_key.api_key.last_used_ip == "203.0.113.9"


# --- All-unknown traffic ----------------------------------------------------------------------


def test_unknown_traffic_is_accepted_and_logged_without_an_ip(
    production_ip, api, new_key, template, auth_client
):
    for index in range(3):
        response = api.post(URL, payload(reference=f"r{index}"), format="json")
        assert response.status_code == 202
    rows = ApiRequest.objects.all()
    assert rows.count() == 3
    assert set(rows.values_list("ip", flat=True)) == {""}
    assert not rows.filter(new_ip=True).exists()  # no "New IP address" badge for unknown

    new_key.api_key.refresh_from_db()
    assert new_key.api_key.last_used_ip == ""
    listed = auth_client().get(KEYS).json()[0]
    assert listed["last_used_ip"] == "" and listed["last_used_at"]

    items = auth_client().get(ACTIVITY).json()["results"]
    assert [item["ip"] for item in items] == ["", "", ""]
    assert not any(item["new_ip"] for item in items)


def test_unknown_traffic_does_not_rewrite_last_used_on_every_request(
    production_ip, api, new_key, template
):
    api.post(URL, payload(reference="a"), format="json")
    new_key.api_key.refresh_from_db()
    first = new_key.api_key.last_used_at
    for index in range(3):
        api.post(URL, payload(reference=f"b{index}"), format="json")
    new_key.api_key.refresh_from_db()
    assert new_key.api_key.last_used_at == first
    assert new_key.api_key.last_used_ip == ""


def test_a_confirmed_address_after_unknown_ones_is_flagged_new(production_ip, api, template):
    api.post(URL, payload(reference="a"), format="json")
    api.post(URL, payload(reference="b"), format="json", HTTP_DO_CONNECTING_IP="203.0.113.9")
    flags = dict(ApiRequest.objects.values_list("reference", "new_ip"))
    assert flags == {"a": False, "b": True}


def test_the_activity_filter_finds_unknown_and_normalised_addresses(
    production_ip, api, template, auth_client
):
    api.post(URL, payload(reference="a"), format="json")
    api.post(URL, payload(reference="b"), format="json", HTTP_DO_CONNECTING_IP="2001:db8::1")
    client = auth_client()

    def references(ip):
        response = client.get(ACTIVITY, {"ip": ip})
        assert response.status_code == 200
        return [item["reference"] for item in response.json()["results"]]

    assert references("unknown") == ["a"]
    assert references("Unknown") == ["a"]
    assert references("2001:DB8::1") == ["b"]
    assert references("203.0.113.200") == []


def test_unknown_rows_stay_in_their_workspace(
    production_ip, api, template, auth_client, other_workspace
):
    api.post(URL, payload(), format="json")
    row = ApiRequest.objects.get()
    assert row.ip == ""
    other = auth_client(workspace=other_workspace)
    assert_tenant_isolated(other, object_id=row.pk, list_url=ACTIVITY)
    assert other.get(ACTIVITY, {"ip": "unknown"}).json()["results"] == []


# --- The shared failed-key bucket for unknown addresses ---------------------------------------


def test_the_unknown_bucket_limit_is_higher_than_one_addresses():
    assert throttling.limit_for("ip_failures_unknown") == 60
    assert throttling.limit_for("ip_failures_unknown") > throttling.limit_for("ip_failures")


def test_the_full_unknown_bucket_never_blocks_a_valid_key_or_the_dashboard(
    production_ip, settings, api, template, auth_client
):
    settings.DEVELOPER_API_RATE_LIMITS = {"ip_failures_unknown": 3}
    bad = key_client(BAD_KEY)
    for _ in range(3):
        assert bad.post(URL, payload(), format="json").status_code == 401
    blocked = bad.post(URL, payload(), format="json")
    assert blocked.status_code == 429
    assert error(blocked)["details"]["limit"] == "ip"
    assert set(ApiAccessFailure.objects.values_list("ip", flat=True)) == {""}

    # A valid key is looked up before the bucket is read.
    for index in range(3):
        response = api.post(URL, payload(reference=f"ok-{index}"), format="json")
        assert response.status_code == 202
    # The dashboard uses its own sign-in and never meets the bucket.
    owner = auth_client()
    assert owner.get(ACTIVITY).status_code == 200
    assert owner.get(KEYS).status_code == 200
    assert owner.get(SETTINGS).status_code == 200
    # A request whose address is confirmed has its own bucket.
    confirmed = bad.post(URL, payload(), format="json", HTTP_DO_CONNECTING_IP="198.51.100.7")
    assert confirmed.status_code == 401


def test_unknown_and_confirmed_failures_use_separate_limits(production_ip, settings, template):
    settings.DEVELOPER_API_RATE_LIMITS = {"ip_failures": 1, "ip_failures_unknown": 5}
    bad = key_client(BAD_KEY)
    known = {"HTTP_DO_CONNECTING_IP": "203.0.113.9"}
    assert bad.post(URL, payload(), format="json", **known).status_code == 401
    assert bad.post(URL, payload(), format="json", **known).status_code == 429
    codes = [bad.post(URL, payload(), format="json").status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
