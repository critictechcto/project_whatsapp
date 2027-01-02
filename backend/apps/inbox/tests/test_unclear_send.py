"""Sends with no clear answer from Meta are "Not confirmed" and never sent again by themselves;
sends that never left UpChatz are retried (docs/contracts/wave-2.md, "Not confirmed")."""

import httpx
import pytest

from apps.inbox import sending
from apps.inbox.factories import MediaAssetFactory, MessageFactory
from apps.inbox.models import Message
from apps.inbox.tasks import (
    GRAPH_REFUSED,
    INVALID_RESPONSE,
    MAX_SEND_RETRIES,
    MEDIA_UPLOAD_FAILED,
    META_UNCONFIRMED,
    NETWORK_UNKNOWN,
    NOT_SENT_CONNECTION,
    NOT_SENT_ERROR,
    dispatch_message,
    download_media,
)
from apps.whatsapp.client import override_client
from apps.whatsapp.client.errors import (
    GraphAPIError,
    NetworkError,
    NeverSentError,
    RateLimitedError,
    TokenInvalidError,
    UnknownOutcomeError,
    error_from_response,
)
from apps.whatsapp.client.graph import HttpGraphClient
from common.events import MessageDeliveryUpdated

pytestmark = pytest.mark.django_db


def queue_text(conversation, body="Hello"):
    return sending.send_message(
        workspace=conversation.workspace,
        contact=conversation.contact,
        content=sending.TextContent(body),
        conversation=conversation,
        source=Message.Source.CAMPAIGN,
        source_ref="campaign-7",
        dispatch=False,
    )


def run(message, **options):
    return dispatch_message.apply(args=[str(message.pk)], throw=False, **options)


def meta_error(status, code):
    return error_from_response(
        status, {"error": {"message": "Meta says no", "type": "OAuthException", "code": code}}
    )


def unknown_5xx():
    return error_from_response(502, None)


def assert_not_confirmed(message, code):
    message.refresh_from_db()
    assert message.status == Message.Status.FAILED
    assert message.error_code == code
    assert code in Message.NOT_CONFIRMED_ERROR_CODES
    assert message.wamid is None
    assert message.failed_at is not None


# --- No clear answer: failed, never resent -----------------------------------------------------


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (unknown_5xx(), NETWORK_UNKNOWN),
        (error_from_response(500, {"error": {"message": "no code"}}), NETWORK_UNKNOWN),
        (NetworkError("Read timed out"), NETWORK_UNKNOWN),
        (UnknownOutcomeError("no id", http_status=200), INVALID_RESPONSE),
        (meta_error(500, 1), "meta_unconfirmed"),
    ],
)
def test_no_clear_answer_is_not_confirmed_and_not_resent(
    conversation, fake_graph, commit, recorded, error, code
):
    message = queue_text(conversation)
    fake_graph.fail("send_message", error)

    with commit():
        assert run(message).get() == Message.Status.FAILED

    assert_not_confirmed(message, code)
    assert len(fake_graph.calls_to("send_message")) == 1
    [event] = recorded.of(MessageDeliveryUpdated)
    assert (event.status, event.error_code) == ("failed", code)


def test_a_redelivered_task_doesnt_send_a_not_confirmed_message_again(
    conversation, fake_graph, commit
):
    message = queue_text(conversation)
    fake_graph.fail("send_message", unknown_5xx())

    with commit():
        run(message)
        # The broker delivers the task again (worker restart, visibility timeout), twice.
        assert run(message).get() is None
        assert dispatch_message.apply(args=[str(message.pk)]).get() is None

    assert_not_confirmed(message, NETWORK_UNKNOWN)
    assert len(fake_graph.calls_to("send_message")) == 1


@pytest.mark.parametrize("code", [131000, 2, 131016, 133004])
def test_metas_structured_temporary_errors_are_still_retried(conversation, fake_graph, code):
    message = queue_text(conversation)
    fake_graph.fail("send_message", meta_error(503, code))

    run(message)

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.calls_to("send_message")) == 2


def test_a_success_without_a_message_id_from_another_client_is_invalid_response(
    conversation, fake_graph, monkeypatch
):
    message = queue_text(conversation)
    monkeypatch.setattr(fake_graph, "send_message", lambda phone_number_id, body: {"ok": True})

    run(message)

    assert_not_confirmed(message, INVALID_RESPONSE)


# --- Never sent: retried -----------------------------------------------------------------------


def test_never_sent_is_retried_then_sent_once(conversation, fake_graph, commit, recorded):
    message = queue_text(conversation)
    fake_graph.fail("send_message", NeverSentError("Connection refused"))

    with commit():
        run(message)

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert (message.error_code, message.error_message) == ("", "")
    assert len(fake_graph.calls_to("send_message")) == 2
    assert len(fake_graph.sent_messages) == 1
    assert [e.status for e in recorded.of(MessageDeliveryUpdated)] == ["sent"]


def test_never_sent_after_the_last_retry_fails_with_not_sent_connection(
    conversation, fake_graph, commit, recorded
):
    message = queue_text(conversation)
    fake_graph.fail("send_message", NeverSentError("Connection refused"), times=2)

    with commit():
        run(message, retries=MAX_SEND_RETRIES - 1)

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, NOT_SENT_CONNECTION)
    assert NOT_SENT_CONNECTION not in Message.NOT_CONFIRMED_ERROR_CODES
    assert len(fake_graph.calls_to("send_message")) == 2
    assert [e.error_code for e in recorded.of(MessageDeliveryUpdated)] == [NOT_SENT_CONNECTION]


def test_never_sent_is_a_network_error_but_not_unknown(conversation, fake_graph):
    # NeverSentError subclasses NetworkError; the dispatch checks it first.
    assert issubclass(NeverSentError, NetworkError)
    message = queue_text(conversation)
    fake_graph.fail("send_message", NeverSentError("DNS lookup failed"))

    run(message)

    message.refresh_from_db()
    assert message.status == Message.Status.SENT


# --- The real client end to end ----------------------------------------------------------------


@pytest.fixture
def graph_http():
    """``graph_http(*answers)``: the real Graph client over a mock transport; each answer is an
    ``httpx.Response`` or an exception class raised for that request."""

    def install(*answers):
        queue = list(answers)
        requests = []

        def handler(request):
            requests.append(request)
            answer = queue.pop(0)
            if isinstance(answer, type):
                raise answer("failed", request=request)
            return answer

        client = HttpGraphClient(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        return client, requests

    return install


def test_a_502_page_is_sent_once_and_not_confirmed(conversation, graph_http, commit):
    client, requests = graph_http(httpx.Response(502, text="<html>Bad gateway</html>"))
    message = queue_text(conversation)

    with override_client(client), commit():
        run(message)
        run(message)

    assert_not_confirmed(message, NETWORK_UNKNOWN)
    assert len(requests) == 1


def test_a_refused_connection_is_retried_and_sent_once(conversation, graph_http, commit):
    client, requests = graph_http(
        httpx.ConnectError, httpx.Response(200, json={"messages": [{"id": "wamid.REAL1"}]})
    )
    message = queue_text(conversation)

    with override_client(client), commit():
        run(message)

    message.refresh_from_db()
    assert (message.status, message.wamid) == (Message.Status.SENT, "wamid.REAL1")
    assert len(requests) == 2


def test_a_read_timeout_is_sent_once_and_not_confirmed(conversation, graph_http):
    client, requests = graph_http(httpx.ReadTimeout)
    message = queue_text(conversation)

    with override_client(client):
        run(message)

    assert_not_confirmed(message, NETWORK_UNKNOWN)
    assert len(requests) == 1


def test_a_success_without_an_id_is_sent_once_and_not_confirmed(conversation, graph_http):
    client, requests = graph_http(httpx.Response(200, json={"success": True}))
    message = queue_text(conversation)

    with override_client(client):
        run(message)

    assert_not_confirmed(message, INVALID_RESPONSE)
    assert len(requests) == 1


# --- Calls that aren't sends keep retrying -----------------------------------------------------


def test_a_media_upload_with_no_clear_answer_is_retried(workspace, conversation, fake_graph):
    asset = MediaAssetFactory(workspace=workspace)
    message = sending.send_message(
        workspace=workspace,
        contact=conversation.contact,
        content=sending.MediaContent(asset),
        source=Message.Source.INBOX,
        dispatch=False,
    )
    fake_graph.fail("upload_media", unknown_5xx())

    run(message)

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.calls_to("upload_media")) == 2
    assert len(fake_graph.calls_to("send_message")) == 1


def test_a_media_download_with_no_clear_answer_is_retried(conversation, fake_graph):
    media_id = fake_graph.upload_media(
        conversation.phone_number.phone_number_id,
        content=b"png-bytes",
        mime_type="image/png",
        filename="x.png",
    )["id"]
    message = MessageFactory(
        conversation=conversation,
        inbound=True,
        type=Message.Type.IMAGE,
        media_id=media_id,
        mime_type="image/png",
    )
    fake_graph.fail("get_media", unknown_5xx())

    download_media.apply(args=[str(message.pk)], throw=False)

    message.refresh_from_db()
    assert message.file
    assert len(fake_graph.calls_to("get_media")) == 2


# --- Definite failures are not "Not confirmed" -------------------------------------------------


def test_a_code_1_status_webhook_after_sending_stays_a_plain_failure(conversation, fake_graph):
    from apps.inbox import receivers
    from common.events import MessageStatus, MetaError

    message = queue_text(conversation)
    run(message)
    message.refresh_from_db()
    assert message.wamid
    error = MetaError(code=1, title="Unknown error", message="Possible server error")
    event = MessageStatus(
        workspace_id=message.workspace_id,
        waba_id=conversation.phone_number.waba.waba_id,
        phone_number_id=conversation.phone_number.phone_number_id,
        wamid=message.wamid,
        recipient_wa_id=conversation.contact.wa_id,
        status="failed",
        timestamp=message.sent_at,
        errors=(error,),
    )

    receivers.on_message_status(sender=None, event=event)

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, "1")
    assert "1" not in Message.NOT_CONFIRMED_ERROR_CODES
    assert META_UNCONFIRMED in Message.NOT_CONFIRMED_ERROR_CODES


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (GraphAPIError("Forbidden", http_status=403), GRAPH_REFUSED),
        (RateLimitedError("Too many requests", http_status=429), GRAPH_REFUSED),
        (
            TokenInvalidError("No access token is configured for this Graph API call."),
            NOT_SENT_ERROR,
        ),
    ],
)
def test_a_refusal_without_a_code_is_a_definite_failure(conversation, fake_graph, error, code):
    message = queue_text(conversation)
    fake_graph.fail("send_message", error, times=2)

    run(message, retries=MAX_SEND_RETRIES - 1)

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, code)
    assert code not in Message.NOT_CONFIRMED_ERROR_CODES


def queue_media(workspace, conversation):
    return sending.send_message(
        workspace=workspace,
        contact=conversation.contact,
        content=sending.MediaContent(MediaAssetFactory(workspace=workspace)),
        source=Message.Source.INBOX,
        dispatch=False,
    )


@pytest.mark.parametrize(
    "error",
    [unknown_5xx(), NetworkError("Read timed out"), meta_error(500, 1)],
)
def test_an_upload_with_no_clear_answer_fails_as_media_upload_failed(
    workspace, conversation, fake_graph, error
):
    message = queue_media(workspace, conversation)
    fake_graph.fail("upload_media", error, times=2)

    run(message, retries=MAX_SEND_RETRIES - 1)

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, MEDIA_UPLOAD_FAILED)
    assert MEDIA_UPLOAD_FAILED not in Message.NOT_CONFIRMED_ERROR_CODES
    assert fake_graph.calls_to("send_message") == []


def test_an_upload_refused_with_a_meta_code_keeps_the_code(workspace, conversation, fake_graph):
    message = queue_media(workspace, conversation)
    fake_graph.fail("upload_media", meta_error(400, 131053))

    run(message)

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, "131053")


def test_an_upload_that_never_left_fails_as_not_sent_connection(
    workspace, conversation, fake_graph
):
    message = queue_media(workspace, conversation)
    fake_graph.fail("upload_media", NeverSentError("Connection refused"), times=2)

    run(message, retries=MAX_SEND_RETRIES - 1)

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, NOT_SENT_CONNECTION)


# --- Failures after the claim, before any request ----------------------------------------------


def test_an_account_disconnected_after_the_checks_fails_instead_of_staying_sending(
    conversation, fake_graph, monkeypatch
):
    from apps.whatsapp.models import WhatsAppBusinessAccount

    message = queue_text(conversation)
    WhatsAppBusinessAccount.objects.filter(pk=conversation.phone_number.waba_id).update(
        status=WhatsAppBusinessAccount.Status.DISCONNECTED
    )
    # Disconnected between the dispatch checks and building the client.
    monkeypatch.setattr(sending, "check_dispatch_policy", lambda message: None)

    run(message)

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, "whatsapp_not_connected")
    assert fake_graph.calls_to("send_message") == []


def test_an_unreadable_stored_file_fails_as_media_unavailable(
    workspace, conversation, fake_graph, monkeypatch
):
    message = queue_media(workspace, conversation)

    class StorageDown(Exception):
        pass

    def broken_open(*args, **kwargs):
        raise StorageDown("S3 said no")

    monkeypatch.setattr(type(message.media_asset.file.storage), "open", broken_open)

    run(message)

    message.refresh_from_db()
    assert (message.status, message.error_code) == (Message.Status.FAILED, "media_unavailable")
