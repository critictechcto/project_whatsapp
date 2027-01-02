"""How sure the Graph client is that a request reached Meta (``errors.NeverSentError`` and
``errors.UnknownOutcomeError``): the httpx exceptions, unclear answers, and a pooled keep-alive
connection that Meta closed. No network: ``httpx.MockTransport`` and a scripted httpcore backend."""

import json

import httpcore
import httpx
import pytest

from apps.whatsapp.client import errors
from apps.whatsapp.client.graph import HttpGraphClient

TOKEN = "EAAG-customer-secret-token"
MESSAGE = {"to": "919800041207", "type": "text", "text": {"body": "Hi"}}
ACCEPTED = {"messages": [{"id": "wamid.X"}]}


def client_with(handler) -> HttpGraphClient:
    return HttpGraphClient(
        access_token=TOKEN, http_client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def raising(exception_class):
    def handler(request):
        raise exception_class(f"failed for {TOKEN}", request=request)

    return handler


def answering(response: httpx.Response):
    return lambda request: response


# --- httpx exceptions --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exception_class", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]
)
def test_failures_before_the_request_was_written_are_never_sent(exception_class):
    client = client_with(raising(exception_class))

    with pytest.raises(errors.NeverSentError) as caught:
        client.send_message("222", MESSAGE)

    assert isinstance(caught.value, errors.NetworkError)  # existing NetworkError checks still match
    assert caught.value.retryable is True
    assert TOKEN not in str(caught.value)
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    "exception_class",
    [
        httpx.ReadTimeout,
        httpx.WriteTimeout,
        httpx.ReadError,
        httpx.WriteError,
        httpx.RemoteProtocolError,
        httpx.LocalProtocolError,
        httpx.ProxyError,
        httpx.UnsupportedProtocol,
    ],
)
def test_other_transport_errors_stay_unknown(exception_class):
    client = client_with(raising(exception_class))

    with pytest.raises(errors.NetworkError) as caught:
        client.send_message("222", MESSAGE)

    assert not isinstance(caught.value, errors.NeverSentError)
    assert caught.value.retryable is True
    assert TOKEN not in str(caught.value)


def test_non_send_calls_raise_the_same_classes():
    with pytest.raises(errors.NeverSentError):
        client_with(raising(httpx.ConnectError)).get_phone_number("222")
    with pytest.raises(errors.NetworkError) as caught:
        client_with(raising(httpx.ReadTimeout)).get_phone_number("222")
    assert not isinstance(caught.value, errors.NeverSentError)


# --- Unclear answers ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(502, text="<html>Bad gateway</html>"),
        httpx.Response(504, text=""),
        httpx.Response(500, json={"error": {"message": "Something went wrong"}}),  # no code
        httpx.Response(503, json={"unexpected": True}),
    ],
)
def test_a_5xx_without_a_graph_error_code_is_an_unknown_outcome(response):
    with pytest.raises(errors.UnknownOutcomeError) as caught:
        client_with(answering(response)).send_message("222", MESSAGE)

    assert isinstance(caught.value, errors.TransientError)
    assert caught.value.retryable is True
    assert caught.value.code is None
    assert caught.value.http_status == response.status_code


@pytest.mark.parametrize("code", [1, 2, 131000, 131016, 133004])
def test_a_5xx_with_a_graph_error_code_is_not_an_unknown_outcome(code):
    response = httpx.Response(500, json={"error": {"message": "Meta says no", "code": code}})

    with pytest.raises(errors.TransientError) as caught:
        client_with(answering(response)).send_message("222", MESSAGE)

    assert not isinstance(caught.value, errors.UnknownOutcomeError)
    assert caught.value.code == code


def test_a_429_without_a_body_is_still_rate_limited():
    error = errors.error_from_response(429, None)
    assert type(error) is errors.RateLimitedError


def test_a_4xx_without_a_graph_error_is_unchanged():
    error = errors.error_from_response(400, None)
    assert type(error) is errors.GraphAPIError
    assert error.retryable is False


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>OK</html>"),
        httpx.Response(200, json=["not", "an", "object"]),
        httpx.Response(200, json={"success": True}),
        httpx.Response(200, json={"messages": []}),
        httpx.Response(200, json={"messages": [{"id": ""}]}),
    ],
)
def test_a_send_answered_without_a_message_id_is_an_unknown_outcome(response):
    with pytest.raises(errors.UnknownOutcomeError) as caught:
        client_with(answering(response)).send_message("222", MESSAGE)

    assert caught.value.http_status == 200


def test_a_send_with_a_message_id_returns_the_body():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=ACCEPTED)

    assert client_with(handler).send_message("222", MESSAGE) == ACCEPTED
    assert json.loads(seen[0].content) == {**MESSAGE, "messaging_product": "whatsapp"}
    assert seen[0].headers["Authorization"] == f"Bearer {TOKEN}"
    assert "appsecret_proof" in seen[0].url.params


def test_an_unreadable_success_of_other_calls_is_unchanged():
    client = client_with(answering(httpx.Response(200, text="<html>OK</html>")))

    with pytest.raises(errors.GraphAPIError) as caught:
        client.get_waba("111")

    assert type(caught.value) is errors.GraphAPIError
    assert caught.value.retryable is False


# --- A pooled keep-alive connection --------------------------------------------------------------


def http_response(body: dict) -> bytes:
    content = json.dumps(body).encode()
    return (
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(content)}\r\n\r\n".encode()
        + content
    )


class ScriptedStream(httpcore.NetworkStream):
    """One TCP connection: answers the first request, then behaves as a connection Meta closed."""

    def __init__(self, reads: list[bytes], *, readable_when_idle=False, on_dead_write=None):
        self.reads = list(reads)
        self.written: list[bytes] = []
        self.readable_when_idle = readable_when_idle
        self.on_dead_write = on_dead_write

    def read(self, max_bytes, timeout=None):
        if self.reads:
            return self.reads.pop(0)
        if self.on_dead_write is not None:
            raise httpcore.ReadError("Connection reset by peer")
        return b""  # the peer closed the connection

    def write(self, buffer, timeout=None):
        if not self.reads and self.on_dead_write is not None:
            self.on_dead_write.append(buffer)
            raise httpcore.WriteError("Broken pipe")
        self.written.append(buffer)

    def close(self):
        pass

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        return self

    def get_extra_info(self, info):
        if info == "is_readable":
            # Meta's close already arrived while the connection sat idle in the pool.
            return self.readable_when_idle and not self.reads
        return None


class ScriptedBackend(httpcore.NetworkBackend):
    def __init__(self, *streams: ScriptedStream):
        self.streams = list(streams)
        self.connects = 0

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.connects += 1
        if not self.streams:
            raise httpcore.ConnectError("[Errno 111] Connection refused")
        return self.streams.pop(0)

    def connect_unix_socket(self, path, timeout=None, socket_options=None):  # pragma: no cover
        raise NotImplementedError


def pooled_client(backend: ScriptedBackend) -> HttpGraphClient:
    transport = httpx.HTTPTransport()
    # httpx's transport with httpcore's real connection pool over the scripted sockets, so the
    # exceptions are httpcore's own, mapped by httpx as in production.
    transport._pool = httpcore.ConnectionPool(network_backend=backend)
    return HttpGraphClient(access_token=TOKEN, http_client=httpx.Client(transport=transport))


def requests_in(stream: ScriptedStream) -> int:
    return b"".join(stream.written).count(b"POST /")


def test_a_reused_connection_closed_by_meta_is_unknown_not_never_sent():
    stream = ScriptedStream([http_response(ACCEPTED)])
    backend = ScriptedBackend(stream)
    client = pooled_client(backend)
    assert client.send_message("222", MESSAGE) == ACCEPTED

    # The request is written to the reused connection, then the read finds it closed
    # ("Server disconnected without sending a response.").
    with pytest.raises(errors.NetworkError) as caught:
        client.send_message("222", MESSAGE)

    assert not isinstance(caught.value, errors.NeverSentError)
    assert "RemoteProtocolError" in str(caught.value)
    assert backend.connects == 1  # httpcore didn't open a new connection and send it again
    assert requests_in(stream) == 2


def test_a_write_to_a_dead_pooled_connection_is_unknown_not_never_sent():
    dead_writes: list[bytes] = []
    stream = ScriptedStream([http_response(ACCEPTED)], on_dead_write=dead_writes)
    backend = ScriptedBackend(stream)
    client = pooled_client(backend)
    client.send_message("222", MESSAGE)

    # httpcore swallows the write error and reads, which fails: as unclear as any read error.
    with pytest.raises(errors.NetworkError) as caught:
        client.send_message("222", MESSAGE)

    assert not isinstance(caught.value, errors.NeverSentError)
    assert "ReadError" in str(caught.value)
    assert dead_writes  # the request was being written
    assert backend.connects == 1


def test_a_pooled_connection_seen_closed_is_replaced_and_a_failed_connect_is_never_sent():
    stream = ScriptedStream([http_response(ACCEPTED)], readable_when_idle=True)
    backend = ScriptedBackend(stream)  # no second connection: the reconnect is refused
    client = pooled_client(backend)
    client.send_message("222", MESSAGE)

    with pytest.raises(errors.NeverSentError):
        client.send_message("222", MESSAGE)

    assert backend.connects == 2
    assert requests_in(stream) == 1  # nothing of the second request went anywhere


def test_a_pooled_connection_seen_closed_is_replaced_and_the_send_goes_out_once():
    first = ScriptedStream([http_response(ACCEPTED)], readable_when_idle=True)
    second = ScriptedStream([http_response({"messages": [{"id": "wamid.Y"}]})])
    backend = ScriptedBackend(first, second)
    client = pooled_client(backend)
    client.send_message("222", MESSAGE)

    assert client.send_message("222", MESSAGE) == {"messages": [{"id": "wamid.Y"}]}
    assert (requests_in(first), requests_in(second)) == (1, 1)
