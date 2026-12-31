import hashlib
import hmac
import json

import httpx
import pytest
import respx

from apps.whatsapp.client import errors
from apps.whatsapp.client.graph import HttpGraphClient

BASE = "https://graph.facebook.com/v24.0"
TOKEN = "EAAG-customer-secret-token"
PROOF = hmac.new(b"test-app-secret", TOKEN.encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def graph():
    with respx.mock(assert_all_called=True) as router:
        yield router


@pytest.fixture
def client():
    return HttpGraphClient(access_token=TOKEN, http_client=httpx.Client())


@pytest.fixture
def app_client():
    return HttpGraphClient(http_client=httpx.Client())


def ok(body=None):
    return httpx.Response(200, json=body if body is not None else {"success": True})


def assert_customer_auth(request):
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.url.params["appsecret_proof"] == PROOF


def body_of(request):
    return json.loads(request.content)


# --- App-level calls ---------------------------------------------------------------------------


def test_exchange_code_uses_app_credentials(graph, app_client):
    route = graph.get(f"{BASE}/oauth/access_token").mock(
        return_value=ok({"access_token": TOKEN, "token_type": "bearer"})
    )

    assert app_client.exchange_code("the-code") == {"access_token": TOKEN, "token_type": "bearer"}

    request = route.calls.last.request
    assert dict(request.url.params) == {
        "client_id": "1234567890",
        "client_secret": "test-app-secret",
        "code": "the-code",
    }
    assert "Authorization" not in request.headers


def test_debug_token_unwraps_data(graph, app_client):
    data = {"app_id": "1234567890", "is_valid": True, "granular_scopes": []}
    route = graph.get(f"{BASE}/debug_token").mock(return_value=ok({"data": data}))

    assert app_client.debug_token(TOKEN) == data

    params = route.calls.last.request.url.params
    assert params["input_token"] == TOKEN
    assert params["access_token"] == "1234567890|test-app-secret"


# --- Business account --------------------------------------------------------------------------


def test_get_waba(graph, client):
    route = graph.get(f"{BASE}/111").mock(return_value=ok({"id": "111", "name": "Shop"}))

    assert client.get_waba("111") == {"id": "111", "name": "Shop"}

    request = route.calls.last.request
    assert_customer_auth(request)
    fields = request.url.params["fields"].split(",")
    assert "message_template_namespace" in fields
    assert "owner_business_info" in fields


# --- Commerce: catalogs ------------------------------------------------------------------------


def paged(route_path, pages):
    """A responder serving ``pages`` in order, linking them with ``paging.next``."""

    def respond(request):
        index = int(request.url.params.get("after", "0"))
        body = {"data": pages[index]}
        if index + 1 < len(pages):
            body["paging"] = {"next": f"{BASE}/{route_path}?after={index + 1}"}
        return ok(body)

    return respond


def test_list_waba_catalogs_follows_paging(graph, client):
    route = graph.get(f"{BASE}/111/product_catalogs").mock(
        side_effect=paged("111/product_catalogs", [[{"id": "c1", "name": "One"}], [{"id": "c2"}]])
    )

    assert client.list_waba_catalogs("111") == [{"id": "c1", "name": "One"}, {"id": "c2"}]

    assert route.call_count == 2
    for call in route.calls:
        assert_customer_auth(call.request)
    assert route.calls[0].request.url.params["fields"] == "id,name"


def test_list_business_catalogs_follows_paging_and_skips_junk(graph, client):
    pages = [[{"id": "c1", "name": "Menu", "vertical": "commerce"}, "junk"], [{"id": "c2"}]]
    route = graph.get(f"{BASE}/555/owned_product_catalogs").mock(
        side_effect=paged("555/owned_product_catalogs", pages)
    )

    assert [c["id"] for c in client.list_business_catalogs("555")] == ["c1", "c2"]

    assert route.call_count == 2
    assert route.calls[0].request.url.params["fields"] == "id,name,vertical"
    assert_customer_auth(route.calls[1].request)


def test_catalog_paging_refuses_foreign_host(graph, client):
    graph.get(f"{BASE}/555/owned_product_catalogs").mock(
        return_value=ok({"data": [], "paging": {"next": "https://evil.example/steal"}})
    )

    with pytest.raises(errors.InvalidParameterError):
        client.list_business_catalogs("555")


def test_create_catalog(graph, client):
    route = graph.post(f"{BASE}/555/owned_product_catalogs").mock(return_value=ok({"id": "c9"}))

    assert client.create_catalog("555", name="Sharma Sweets") == {"id": "c9"}

    request = route.calls.last.request
    assert_customer_auth(request)
    assert body_of(request) == {"name": "Sharma Sweets", "vertical": "commerce"}


def test_connect_catalog(graph, client):
    route = graph.post(f"{BASE}/111/product_catalogs").mock(return_value=ok())

    assert client.connect_catalog("111", "c9") == {"success": True}

    request = route.calls.last.request
    assert_customer_auth(request)
    assert body_of(request) == {"catalog_id": "c9"}


def test_batch_catalog_items(graph, client):
    requests = [
        {"method": "UPDATE", "data": {"id": "KAJU-500", "title": "Kaju katli", "price": "650 INR"}},
        {"method": "DELETE", "data": {"id": "OLD-1"}},
    ]
    route = graph.post(f"{BASE}/c9/items_batch").mock(return_value=ok({"handles": ["h1"]}))

    assert client.batch_catalog_items("c9", requests) == {"handles": ["h1"]}

    request = route.calls.last.request
    assert_customer_auth(request)
    assert body_of(request) == {
        "item_type": "PRODUCT_ITEM",
        "allow_upsert": True,
        "requests": requests,
    }


def test_get_catalog_batch_status(graph, client):
    body = {"data": [{"status": "finished", "errors": []}]}
    route = graph.get(f"{BASE}/c9/check_batch_request_status").mock(return_value=ok(body))

    assert client.get_catalog_batch_status("c9", "h1") == body

    request = route.calls.last.request
    assert_customer_auth(request)
    assert request.url.params["handle"] == "h1"


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [({}, {"limit": "100"}), ({"after": "CUR", "limit": 25}, {"limit": "25", "after": "CUR"})],
)
def test_list_catalog_products_is_one_page(graph, client, kwargs, expected):
    body = {"data": [{"id": "p1", "retailer_id": "KAJU-500"}], "paging": {"next": "ignored"}}
    route = graph.get(f"{BASE}/c9/products").mock(return_value=ok(body))

    assert client.list_catalog_products("c9", **kwargs) == body

    assert route.call_count == 1
    params = route.calls.last.request.url.params
    assert_customer_auth(route.calls.last.request)
    assert {key: params[key] for key in expected} == expected
    assert "after" in params if "after" in expected else "after" not in params
    assert "retailer_id" in params["fields"].split(",")
    assert "review_status" in params["fields"].split(",")


def test_get_commerce_settings_unwraps_the_first_entry(graph, client):
    entry = {"id": "cs1", "is_cart_enabled": True, "is_catalog_visible": False}
    route = graph.get(f"{BASE}/222/whatsapp_commerce_settings").mock(
        return_value=ok({"data": [entry]})
    )

    assert client.get_commerce_settings("222") == entry
    assert_customer_auth(route.calls.last.request)


@pytest.mark.parametrize("body", [{"data": []}, {}, {"data": ["junk"]}])
def test_get_commerce_settings_without_data_raises(graph, client, body):
    graph.get(f"{BASE}/222/whatsapp_commerce_settings").mock(return_value=ok(body))

    with pytest.raises(errors.GraphAPIError):
        client.get_commerce_settings("222")


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (
            {"is_cart_enabled": True, "is_catalog_visible": False},
            {"is_cart_enabled": "true", "is_catalog_visible": "false"},
        ),
        ({"is_catalog_visible": True}, {"is_catalog_visible": "true"}),
        ({"is_cart_enabled": False}, {"is_cart_enabled": "false"}),
    ],
)
def test_update_commerce_settings_sends_query_params(graph, client, kwargs, expected):
    route = graph.post(f"{BASE}/222/whatsapp_commerce_settings").mock(return_value=ok())

    assert client.update_commerce_settings("222", **kwargs) == {"success": True}

    request = route.calls.last.request
    assert_customer_auth(request)
    params = dict(request.url.params)
    params.pop("appsecret_proof")
    assert params == expected
    assert not request.content


def test_update_commerce_settings_needs_a_value(client):
    with pytest.raises(errors.InvalidParameterError):
        client.update_commerce_settings("222")


def test_catalog_errors_are_mapped(graph, client):
    graph.post(f"{BASE}/555/owned_product_catalogs").mock(
        return_value=httpx.Response(
            403,
            json={
                "error": {
                    "message": "Missing permission",
                    "type": "OAuthException",
                    "code": 200,
                }
            },
        )
    )

    with pytest.raises(errors.GraphAPIError) as exc_info:
        client.create_catalog("555", name="Menu")

    assert exc_info.value.retryable is False
    assert exc_info.value.code == 200


def test_list_phone_numbers_follows_paging(graph, client):
    next_url = f"{BASE}/111/phone_numbers?after=CURSOR&limit=1"

    def respond(request):
        if request.url.params.get("after") == "CURSOR":
            return ok({"data": [{"id": "p2"}], "paging": {"cursors": {"after": "END"}}})
        return ok({"data": [{"id": "p1"}], "paging": {"next": next_url}})

    route = graph.get(f"{BASE}/111/phone_numbers").mock(side_effect=respond)

    assert [n["id"] for n in client.list_phone_numbers("111")] == ["p1", "p2"]
    assert route.call_count == 2
    for call in route.calls:
        assert_customer_auth(call.request)
    assert "messaging_limit_tier" in route.calls[0].request.url.params["fields"]


def test_list_phone_numbers_refuses_foreign_paging_host(graph, client):
    graph.get(f"{BASE}/111/phone_numbers").mock(
        return_value=ok({"data": [], "paging": {"next": "https://evil.example/steal"}})
    )

    with pytest.raises(errors.InvalidParameterError):
        client.list_phone_numbers("111")


def test_get_phone_number(graph, client):
    route = graph.get(f"{BASE}/222").mock(return_value=ok({"id": "222"}))

    assert client.get_phone_number("222") == {"id": "222"}
    assert_customer_auth(route.calls.last.request)
    fields = route.calls.last.request.url.params["fields"].split(",")
    assert "quality_rating" in fields
    assert {"whatsapp_business_manager_messaging_limit", "messaging_limit_tier"} <= set(fields)


def nonexisting_field(name):
    return {
        "error": {
            "message": f"(#100) Tried accessing nonexisting field ({name}) on node type "
            "(WhatsAppBusinessPhoneNumber)",
            "type": "OAuthException",
            "code": 100,
            "fbtrace_id": "AbC",
        }
    }


NEW_FIELD = "whatsapp_business_manager_messaging_limit"
NONEXISTING_FIELD = nonexisting_field(NEW_FIELD)


def test_get_phone_number_retries_once_with_only_the_new_field_when_the_old_one_is_gone(
    graph, client
):
    def respond(request):
        if "messaging_limit_tier" in request.url.params["fields"].split(","):
            return httpx.Response(400, json=nonexisting_field("messaging_limit_tier"))
        return ok({"id": "222", NEW_FIELD: "TIER_2K"})

    route = graph.get(f"{BASE}/222").mock(side_effect=respond)

    assert client.get_phone_number("222") == {"id": "222", NEW_FIELD: "TIER_2K"}
    assert route.call_count == 2
    retried = route.calls.last.request.url.params["fields"].split(",")
    assert NEW_FIELD in retried
    assert "messaging_limit_tier" not in retried
    assert "quality_rating" in retried


def test_get_phone_number_retries_only_once(graph, client):
    route = graph.get(f"{BASE}/222").mock(
        return_value=httpx.Response(400, json=nonexisting_field("something_else"))
    )

    with pytest.raises(errors.InvalidParameterError):
        client.get_phone_number("222")
    assert route.call_count == 2
    assert route.calls.last.request.url.params["fields"].split(",")[-1] == "throughput"


def test_get_phone_number_retries_once_without_the_limit_field(graph, client):
    def respond(request):
        if "whatsapp_business_manager_messaging_limit" in request.url.params["fields"]:
            return httpx.Response(400, json=NONEXISTING_FIELD)
        return ok({"id": "222", "messaging_limit_tier": "TIER_2K"})

    route = graph.get(f"{BASE}/222").mock(side_effect=respond)

    assert client.get_phone_number("222") == {"id": "222", "messaging_limit_tier": "TIER_2K"}
    assert route.call_count == 2
    retried = route.calls.last.request.url.params["fields"].split(",")
    assert "messaging_limit_tier" in retried
    assert "whatsapp_business_manager_messaging_limit" not in retried


def test_list_phone_numbers_retries_once_without_the_limit_field(graph, client):
    def respond(request):
        if "whatsapp_business_manager_messaging_limit" in request.url.params["fields"]:
            return httpx.Response(400, json=NONEXISTING_FIELD)
        return ok({"data": [{"id": "p1"}]})

    route = graph.get(f"{BASE}/111/phone_numbers").mock(side_effect=respond)

    assert [n["id"] for n in client.list_phone_numbers("111")] == ["p1"]
    assert route.call_count == 2


def test_other_invalid_parameter_errors_are_not_retried(graph, client):
    body = {"error": {"message": "(#100) Invalid parameter", "type": "OAuthException", "code": 100}}
    route = graph.get(f"{BASE}/222").mock(return_value=httpx.Response(400, json=body))

    with pytest.raises(errors.InvalidParameterError):
        client.get_phone_number("222")
    assert route.call_count == 1


def test_subscribe_and_unsubscribe_app(graph, client):
    subscribe = graph.post(f"{BASE}/111/subscribed_apps").mock(return_value=ok())
    unsubscribe = graph.delete(f"{BASE}/111/subscribed_apps").mock(return_value=ok())

    assert client.subscribe_app("111") == {"success": True}
    assert client.unsubscribe_app("111") == {"success": True}
    assert_customer_auth(subscribe.calls.last.request)
    assert_customer_auth(unsubscribe.calls.last.request)


def test_register_and_deregister_phone(graph, client):
    register = graph.post(f"{BASE}/222/register").mock(return_value=ok())
    deregister = graph.post(f"{BASE}/222/deregister").mock(return_value=ok())

    client.register_phone("222", "123456")
    client.deregister_phone("222")

    assert body_of(register.calls.last.request) == {
        "messaging_product": "whatsapp",
        "pin": "123456",
    }
    assert_customer_auth(register.calls.last.request)
    assert_customer_auth(deregister.calls.last.request)


# --- Messaging ---------------------------------------------------------------------------------


def test_send_message_adds_messaging_product(graph, client):
    route = graph.post(f"{BASE}/222/messages").mock(
        return_value=ok({"messages": [{"id": "wamid.X"}]})
    )
    message = {"to": "919800041207", "type": "text", "text": {"body": "Hi"}}

    assert client.send_message("222", message) == {"messages": [{"id": "wamid.X"}]}

    assert body_of(route.calls.last.request) == {**message, "messaging_product": "whatsapp"}
    assert_customer_auth(route.calls.last.request)


@pytest.mark.parametrize("typing", [False, True])
def test_mark_read(graph, client, typing):
    route = graph.post(f"{BASE}/222/messages").mock(return_value=ok())

    client.mark_read("222", "wamid.X", typing_indicator=typing)

    expected = {"messaging_product": "whatsapp", "status": "read", "message_id": "wamid.X"}
    if typing:
        expected["typing_indicator"] = {"type": "text"}
    assert body_of(route.calls.last.request) == expected


def test_upload_media_is_multipart(graph, client):
    route = graph.post(f"{BASE}/222/media").mock(return_value=ok({"id": "m1"}))

    assert client.upload_media(
        "222", content=b"PDFDATA", mime_type="application/pdf", filename="bill.pdf"
    ) == {"id": "m1"}

    request = route.calls.last.request
    assert request.headers["Content-Type"].startswith("multipart/form-data")
    content = request.content
    assert b'name="messaging_product"' in content
    assert b"whatsapp" in content
    assert b'filename="bill.pdf"' in content
    assert b"PDFDATA" in content
    assert_customer_auth(request)


def test_get_media(graph, client):
    route = graph.get(f"{BASE}/m1").mock(return_value=ok({"id": "m1", "url": "https://x"}))

    assert client.get_media("m1")["id"] == "m1"
    assert_customer_auth(route.calls.last.request)


def test_download_media_uses_bearer(graph, client):
    url = "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=1"
    route = graph.get(url).mock(return_value=httpx.Response(200, content=b"bytes"))

    assert client.download_media(url) == b"bytes"
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {TOKEN}"


def test_download_media_refuses_foreign_host(client):
    with pytest.raises(errors.InvalidParameterError):
        client.download_media("https://evil.example/file")


# --- Templates ---------------------------------------------------------------------------------


def test_list_templates(graph, client):
    route = graph.get(f"{BASE}/111/message_templates").mock(return_value=ok({"data": []}))

    client.list_templates("111", after="CUR", limit=25)

    params = route.calls.last.request.url.params
    assert params["after"] == "CUR"
    assert params["limit"] == "25"
    assert "quality_score" in params["fields"]
    assert_customer_auth(route.calls.last.request)


def test_create_template(graph, client):
    route = graph.post(f"{BASE}/111/message_templates").mock(
        return_value=ok({"id": "t1", "status": "PENDING", "category": "UTILITY"})
    )
    template = {"name": "order", "language": "en", "category": "UTILITY", "components": []}

    assert client.create_template("111", template)["id"] == "t1"
    assert body_of(route.calls.last.request) == template


@pytest.mark.parametrize("template_id", [None, "t1"])
def test_delete_template(graph, client, template_id):
    route = graph.delete(f"{BASE}/111/message_templates").mock(return_value=ok())

    client.delete_template("111", name="order", template_id=template_id)

    params = route.calls.last.request.url.params
    assert params["name"] == "order"
    assert params.get("hsm_id") == template_id


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        (None, {"components": [{"type": "BODY", "text": "Hi {{1}}"}]}),
        ("UTILITY", {"components": [{"type": "BODY", "text": "Hi {{1}}"}], "category": "UTILITY"}),
    ],
)
def test_edit_message_template(graph, client, category, expected):
    route = graph.post(f"{BASE}/t1").mock(return_value=ok())

    result = client.edit_message_template(
        "t1", components=[{"type": "BODY", "text": "Hi {{1}}"}], category=category
    )

    assert result == {"success": True}
    assert body_of(route.calls.last.request) == expected
    assert_customer_auth(route.calls.last.request)


def test_template_subcodes_map_to_template_error(graph, client):
    graph.post(f"{BASE}/t1").mock(
        return_value=httpx.Response(
            400,
            json={
                "error": {
                    "message": "Message template status can't be changed",
                    "code": 100,
                    "error_subcode": 2388039,
                }
            },
        )
    )

    with pytest.raises(errors.TemplateError) as caught:
        client.edit_message_template("t1", components=[])

    assert caught.value.subcode == 2388039
    assert caught.value.retryable is False


# --- Errors ------------------------------------------------------------------------------------


def meta_error(status, code, message="Meta says no"):
    return httpx.Response(
        status, json={"error": {"message": message, "type": "OAuthException", "code": code}}
    )


@pytest.mark.parametrize(
    ("response", "error_class", "retryable"),
    [
        (meta_error(401, 190, "Error validating access token"), errors.TokenInvalidError, False),
        (meta_error(400, 131047), errors.OutsideWindowError, False),
        (meta_error(400, 131050), errors.RecipientOptedOutError, False),
        (meta_error(429, 130429), errors.RateLimitedError, True),
        (meta_error(500, 1), errors.TransientError, True),
        # Maintenance mode: retried whatever the HTTP status.
        (meta_error(400, 131057), errors.TransientError, True),
        (meta_error(400, 133010), errors.PhoneRegistrationError, False),
        (httpx.Response(502, text="<html>Bad gateway</html>"), errors.TransientError, True),
    ],
)
def test_error_mapping(graph, client, response, error_class, retryable):
    graph.post(f"{BASE}/222/messages").mock(return_value=response)

    with pytest.raises(error_class) as caught:
        client.send_message("222", {"to": "1", "type": "text"})

    assert caught.value.retryable is retryable
    assert caught.value.http_status == response.status_code
    assert TOKEN not in str(caught.value)


def test_retry_after_header_is_kept(graph, client):
    graph.get(f"{BASE}/222").mock(
        return_value=httpx.Response(
            429,
            headers={"Retry-After": "120"},
            json={"error": {"message": "Too many", "code": 4}},
        )
    )

    with pytest.raises(errors.RateLimitedError) as caught:
        client.get_phone_number("222")
    assert caught.value.retry_after == 120


@pytest.mark.parametrize("exception", [httpx.ConnectTimeout, httpx.ConnectError, httpx.ReadTimeout])
def test_network_errors(graph, client, app_client, exception):
    graph.get(f"{BASE}/222").mock(side_effect=exception(f"failed for {TOKEN}"))
    graph.get(f"{BASE}/oauth/access_token").mock(side_effect=exception("client_secret=x"))

    with pytest.raises(errors.NetworkError) as caught:
        client.get_phone_number("222")
    assert caught.value.retryable is True
    assert TOKEN not in str(caught.value)
    assert caught.value.__cause__ is None

    with pytest.raises(errors.NetworkError) as caught:
        app_client.exchange_code("code")
    assert "test-app-secret" not in str(caught.value)


def test_customer_call_without_token_raises(app_client):
    with pytest.raises(errors.TokenInvalidError):
        app_client.get_waba("111")


def test_repr_hides_token(client):
    assert TOKEN not in repr(client)
    assert TOKEN not in str(client)


def test_default_http_client_uses_configured_timeout(settings):
    settings.META_GRAPH_TIMEOUT_SECONDS = 7.5

    client = HttpGraphClient(access_token=TOKEN)

    assert client._http.timeout.read == 7.5


# --- Template review samples (Resumable Upload API) --------------------------------------------

SESSION = "upload:MTphdHRhY2htZW50OjQ1?sig=ARZx"


def test_upload_template_sample_uses_app_id_and_oauth_upload(graph, client):
    start = graph.post(f"{BASE}/1234567890/uploads").mock(return_value=ok({"id": SESSION}))
    upload = graph.post(url__startswith=f"{BASE}/upload:").mock(return_value=ok({"h": "4::aW1h"}))

    result = client.upload_template_sample(
        content=b"\x89PNG\r\n\x1a\nDATA", mime_type="image/png", filename="hamper.png"
    )

    assert result == {"h": "4::aW1h"}
    first = start.calls.last.request
    assert_customer_auth(first)
    assert first.url.params["file_name"] == "hamper.png"
    assert first.url.params["file_length"] == "12"
    assert first.url.params["file_type"] == "image/png"
    assert "access_token" not in first.url.params  # the token stays out of the URL

    second = upload.calls.last.request
    assert second.url.path.endswith("/upload:MTphdHRhY2htZW50OjQ1")
    assert second.url.params["sig"] == "ARZx"
    assert second.headers["Authorization"] == f"OAuth {TOKEN}"
    assert second.headers["file_offset"] == "0"
    assert second.content == b"\x89PNG\r\n\x1a\nDATA"
    assert "access_token" not in second.url.params


@pytest.mark.parametrize("session", [{}, {"id": "nope"}, {"id": "upload:a/../b"}])
def test_upload_template_sample_rejects_bad_sessions(graph, client, session):
    graph.post(f"{BASE}/1234567890/uploads").mock(return_value=ok(session))

    with pytest.raises(errors.GraphAPIError) as caught:
        client.upload_template_sample(content=b"%PDF", mime_type="application/pdf", filename="a")
    assert TOKEN not in str(caught.value)


def test_upload_template_sample_without_handle_fails(graph, client):
    graph.post(f"{BASE}/1234567890/uploads").mock(return_value=ok({"id": SESSION}))
    graph.post(url__startswith=f"{BASE}/upload:").mock(return_value=ok({"id": SESSION}))

    with pytest.raises(errors.GraphAPIError, match="no file handle"):
        client.upload_template_sample(content=b"%PDF", mime_type="application/pdf", filename="a")


def test_upload_template_sample_maps_meta_errors_without_the_token(graph, client):
    graph.post(f"{BASE}/1234567890/uploads").mock(
        return_value=httpx.Response(
            400,
            json={
                "error": {
                    "message": "Invalid OAuth access token.",
                    "type": "OAuthException",
                    "code": 190,
                }
            },
        )
    )

    with pytest.raises(errors.TokenInvalidError) as caught:
        client.upload_template_sample(content=b"%PDF", mime_type="application/pdf", filename="a")
    assert TOKEN not in str(caught.value)


def test_upload_template_sample_needs_the_app_id(graph, client, settings):
    settings.META_APP_ID = ""

    with pytest.raises(errors.GraphAPIError, match="META_APP_ID"):
        client.upload_template_sample(content=b"%PDF", mime_type="application/pdf", filename="a")
