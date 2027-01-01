"""No CORS, strict input, the key only in the Authorization header and never in logs, errors,
responses or Sentry."""

import json
import logging

import pytest

from apps.developer_api.models import ApiAccessFailure, ApiKey, ApiRequest
from apps.tenants.factories import WorkspaceFactory
from common import error_reporting

from .conftest import PHONE, URL, error, key_client, payload

pytestmark = pytest.mark.django_db

ORIGIN = "http://testserver-frontend"


@pytest.fixture(autouse=True)
def _dashboard_origin_allowed(settings):
    settings.CORS_ALLOWED_ORIGINS = [ORIGIN]


def test_no_cors_headers_on_the_public_api(api, template):
    response = api.post(URL, payload(), format="json", HTTP_ORIGIN=ORIGIN)
    assert response.status_code == 202
    assert not [name for name in response.headers if name.lower().startswith("access-control")]

    preflight = api.options(
        URL,
        HTTP_ORIGIN=ORIGIN,
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization, content-type",
    )
    assert not [name for name in preflight.headers if name.lower().startswith("access-control")]


def test_the_dashboard_endpoints_keep_cors(auth_client):
    response = auth_client().get("/api/v1/developer/keys/", HTTP_ORIGIN=ORIGIN)
    assert response.headers.get("Access-Control-Allow-Origin") == ORIGIN


def test_json_only(api, template):
    response = api.post(
        URL, "phone=%2B919876543210", content_type="application/x-www-form-urlencoded"
    )
    assert response.status_code == 415
    assert error(response)["code"] == "unsupported_media_type"


def test_the_body_is_small(api, template):
    big = payload(name="A" * 200, values=["x" * 1000] * 17)
    response = api.post(URL, big, format="json")
    assert response.status_code == 413
    assert error(response)["code"] == "request_too_large"


@pytest.mark.parametrize("body", ['["a list"]', '"text"', "123", "null"])
def test_the_body_must_be_an_object(api, template, body):
    response = api.post(URL, body, content_type="application/json")
    assert response.status_code == 400


def test_unknown_fields_are_refused(api, template):
    response = api.post(URL, payload(phone_number="+919876543210", extra=1), format="json")
    assert response.status_code == 400
    assert error(response)["code"] == "invalid"
    assert error(response)["details"]["extra"] == ["Unknown field."]
    assert error(response)["details"]["phone_number"] == ["Unknown field."]


@pytest.mark.parametrize(
    "field",
    [
        {"name": "Asha\u0000"},
        {"name": "Asha\u202eRao"},
        {"name": "Asha\nRao"},
        {"template": "welcome\r\nX-Injected: 1"},
        {"values": ["Asha\u2028", "Store"]},
        {"values": ["Asha\u001b[31m", "Store"]},
    ],
)
def test_control_characters_are_refused(api, template, field):
    response = api.post(URL, payload(**field), format="json")
    assert response.status_code == 400
    assert error(response)["code"] == "invalid"


def test_joiners_used_by_indian_scripts_are_fine(api, template):
    response = api.post(URL, payload(values=["\u0915\u094d\u200d\u0937", "Store"]), format="json")
    assert response.status_code == 202


@pytest.mark.parametrize("value", [True, 1, "true", "yes"])
def test_marketing_permission_must_be_a_boolean(api, template, value):
    response = api.post(URL, payload(marketing_permission=value), format="json")
    if value is True:
        assert response.status_code == 202
    else:
        assert response.status_code == 400
        assert "marketing_permission" in error(response)["details"]


def test_whatsapp_permission_must_be_literally_true(api, template):
    for value in ("true", 1, None):
        body = payload()
        body["whatsapp_permission"] = value
        response = api.post(URL, body, format="json")
        assert error(response)["code"] == "permission_required"


# --- The key only in the Authorization header ---------------------------------------------------


def test_a_key_in_the_url_is_refused_and_never_echoed(api, new_key, template):
    response = api.post(f"{URL}?api_key={new_key.secret}", payload(), format="json")
    assert response.status_code == 400
    assert error(response)["code"] == "api_key_in_wrong_place"
    assert new_key.secret not in response.content.decode()
    assert "upc_live_" not in response.content.decode()


def test_a_key_in_the_body_is_refused(new_key, template):
    client = key_client(None)
    response = client.post(URL, payload(api_key=new_key.secret), format="json")
    assert response.status_code == 400
    assert error(response)["code"] == "api_key_in_wrong_place"
    assert new_key.secret not in response.content.decode()
    failure = ApiAccessFailure.objects.get()
    assert failure.reason == "key_in_wrong_place"
    assert new_key.secret not in json.dumps(
        {field.name: str(getattr(failure, field.name)) for field in failure._meta.fields}
    )


def test_the_key_never_appears_in_logs_responses_or_the_database(
    api, new_key, auth_client, template, caplog
):
    caplog.set_level(logging.DEBUG)
    secret = new_key.secret
    responses = [
        api.post(URL, payload(), format="json"),
        api.post(URL, payload(reference="other", template="missing"), format="json"),
        key_client(secret[:-3] + "xyz").post(URL, payload(), format="json"),
        api.post(f"{URL}?key={secret}", payload(), format="json"),
        auth_client().get("/api/v1/developer/keys/"),
        auth_client().get("/api/v1/developer/requests/"),
    ]
    for response in responses:
        assert secret not in response.content.decode()
        assert secret[len("upc_live_") + 8 :] not in response.content.decode()
    assert secret not in caplog.text
    for model in (ApiKey, ApiRequest, ApiAccessFailure):
        for row in model.objects.all():
            dump = json.dumps(
                {field.attname: str(getattr(row, field.attname)) for field in row._meta.fields}
            )
            assert secret not in dump
            assert secret[len("upc_live_") + 8 :] not in dump


def test_sentry_never_receives_the_key_or_the_body():
    secret = "upc_live_" + "s" * 43
    event = {
        "request": {
            "method": "POST",
            "url": f"https://app.upchatz.com/api/v1/developer/messages/?api_key={secret}",
            "headers": {
                "Authorization": f"Bearer {secret}",
                "Content-Type": "application/json",
                "User-Agent": "website",
            },
            "data": {"phone": PHONE, "values": ["Asha"]},
            "query_string": f"api_key={secret}",
        }
    }
    cleaned = error_reporting._clean_request(event)
    text = json.dumps(cleaned)
    assert secret not in text
    assert "Authorization" not in text
    assert PHONE not in text and "Asha" not in text


def test_every_response_is_no_store(api, auth_client, template):
    assert api.post(URL, payload(), format="json").headers["Cache-Control"] == "no-store"
    created = auth_client().post("/api/v1/developer/keys/", {"name": "Site"}, format="json")
    assert created.status_code == 201
    assert created.headers["Cache-Control"] == "no-store"
    assert auth_client().get("/api/v1/developer/keys/").headers["Cache-Control"] == "no-store"


def test_one_answer_for_every_bad_key(api, new_key, workspace, user, template):
    from apps.developer_api import keys

    cancelled = keys.create_key(workspace, name="Old", created_by=user)
    keys.cancel_key(cancelled.api_key, by=user)
    inactive = keys.create_key(WorkspaceFactory(is_active=False), name="x", created_by=user)
    answers = set()
    for secret in (
        "upc_live_" + "u" * 43,
        "not-a-key",
        cancelled.secret,
        inactive.secret,
    ):
        response = key_client(secret).post(URL, payload(), format="json")
        assert response.status_code == 401
        body = error(response)
        answers.add((body["code"], body["message"]))
    assert len(answers) == 1
