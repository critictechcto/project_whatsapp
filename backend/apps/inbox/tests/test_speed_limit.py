"""Meta's 130429 (throughput reached): the message waits in the database and is sent again later,
the number slows down, and nothing is ever sent twice."""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.contacts.models import Contact
from apps.inbox import limiter, retry, sending
from apps.inbox.factories import ConversationFactory, MediaAssetFactory
from apps.inbox.models import Message, SendWait
from apps.inbox.tasks import (
    MAX_SEND_RETRIES,
    SWEEP_GRACE,
    SWEEP_LEASE,
    dispatch_message,
    dispatch_waiting,
    fail_stuck_messages,
)
from apps.message_templates.models import MessageTemplate
from apps.whatsapp.client.errors import (
    InvalidParameterError,
    NetworkError,
    RateLimitedError,
    error_from_response,
)
from apps.whatsapp.factories import PhoneNumberFactory
from common.events import MessageDeliveryUpdated

pytestmark = pytest.mark.django_db


def speed_limit(retry_after=None):
    return RateLimitedError(
        "(#130429) Rate limit hit", http_status=400, code=130429, retry_after=retry_after
    )


def queue_text(conversation, *, source=Message.Source.CAMPAIGN, body="Hello"):
    return sending.send_message(
        workspace=conversation.workspace,
        contact=conversation.contact,
        content=sending.TextContent(body),
        conversation=conversation,
        source=source,
        source_ref="campaign-7",
        dispatch=False,
    )


def run(message, **options):
    return dispatch_message.apply(args=[str(message.pk)], throw=False, **options).get()


def wait_of(message) -> SendWait:
    return SendWait.objects.get(message=message)


def make_due(message, *, by=timedelta(seconds=30)) -> None:
    """The wait is over (as if its time had come), without moving the clock."""
    SendWait.objects.filter(message=message).update(next_attempt_at=timezone.now() - by)


@pytest.fixture
def frozen(time_machine):
    time_machine.move_to(timezone.now(), tick=False)
    return time_machine


# --- Backoff, jitter and limits ------------------------------------------------------------------


class Edge:
    """A random source that always returns one end of the range."""

    def __init__(self, end: str) -> None:
        self.end = end

    def uniform(self, low: float, high: float) -> float:
        return low if self.end == "low" else high


def test_backoff_grows_with_jitter_and_is_capped():
    for attempt in range(1, 15):
        ceiling = min(retry.BACKOFF_CAP_SECONDS, retry.BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))
        low = retry.backoff_seconds(attempt, rng=Edge("low"))
        high = retry.backoff_seconds(attempt, rng=Edge("high"))
        assert (low, high) == (ceiling / 2, ceiling)
        real = retry.backoff_seconds(attempt)
        assert ceiling / 2 <= real <= ceiling
    assert retry.backoff_seconds(1, rng=Edge("low")) == 2.0
    assert retry.backoff_seconds(40, rng=Edge("high")) == retry.BACKOFF_CAP_SECONDS


def test_backoff_respects_retry_after_but_stays_capped():
    assert retry.backoff_seconds(1, retry_after=20, rng=Edge("low")) == 20
    assert retry.backoff_seconds(1, retry_after=10_000, rng=Edge("low")) == 300


def test_jitter_spreads_messages_that_hit_the_limit_together():
    waits = {round(retry.backoff_seconds(3), 3) for _ in range(50)}
    assert len(waits) > 10


def test_limits_per_kind():
    def msg(**fields):
        return Message(**{"source": Message.Source.CAMPAIGN, "type": Message.Type.TEXT, **fields})

    assert retry.retry_limit(msg()) == timedelta(hours=1)
    assert retry.retry_limit(msg(source=Message.Source.API)) == timedelta(hours=1)
    assert retry.retry_limit(msg(source=Message.Source.INBOX)) == timedelta(minutes=5)
    assert retry.retry_limit(msg(source=Message.Source.AUTOMATION)) == timedelta(minutes=10)
    assert retry.retry_limit(msg(source=Message.Source.COMMERCE)) == timedelta(minutes=10)
    order_update = msg(source=Message.Source.COMMERCE, order_placed_at=timezone.now())
    assert retry.retry_limit(order_update) == timedelta(minutes=30)
    otp = msg(
        source=Message.Source.API,
        type=Message.Type.TEMPLATE,
        template_category=MessageTemplate.Category.AUTHENTICATION,
    )
    assert retry.retry_limit(otp) == timedelta(minutes=5)


def test_only_speed_refusals_wait():
    assert retry.is_refused_for_speed(speed_limit())
    assert retry.is_refused_for_speed(error_from_response(429, {}))  # no Meta code
    for code in (131056, 80007, 4, 17, 32, 613):
        assert not retry.is_refused_for_speed(RateLimitedError("limit", code=code))
    assert not retry.is_refused_for_speed(NetworkError("Read timed out"))
    assert not retry.is_refused_for_speed(error_from_response(502, "<html>Bad gateway</html>"))


# --- Waiting and sending again -------------------------------------------------------------------


def test_130429_waits_instead_of_failing(conversation, fake_graph, frozen, commit, recorded):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())

    with commit():
        assert run(message) == Message.Status.QUEUED

    message.refresh_from_db()
    assert (message.status, message.error_code) == ("queued", "130429")
    assert message.error_message.startswith("Waiting: Meta's speed limit")
    assert message.failed_at is None and message.wamid is None
    wait = wait_of(message)
    assert wait.workspace_id == message.workspace_id
    assert wait.attempts == 1
    assert wait.first_limited_at == timezone.now()
    assert wait.deadline == timezone.now() + timedelta(hours=1)
    assert timedelta(seconds=2) <= wait.next_attempt_at - timezone.now() <= timedelta(seconds=4)
    events = recorded.of(MessageDeliveryUpdated)
    assert [(e.status, e.error_code) for e in events] == [("queued", "130429")]
    # The countdown ran at once (eager) and, not due yet, did nothing.
    assert len(fake_graph.calls_to("send_message")) == 1


def test_waiting_message_is_sent_when_due(conversation, fake_graph, frozen, commit, recorded):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)

    frozen.shift(timedelta(seconds=5))
    with commit():
        assert run(message) == Message.Status.SENT

    message.refresh_from_db()
    assert (message.status, message.error_code, message.error_message) == ("sent", "", "")
    assert message.wamid
    assert not SendWait.objects.filter(message=message).exists()
    assert len(fake_graph.calls_to("send_message")) == 2
    assert [e.status for e in recorded.of(MessageDeliveryUpdated)] == ["sent"]


def test_dispatch_before_the_wait_is_over_does_nothing(conversation, fake_graph, frozen):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)

    # A stale task (for example a limiter countdown from before the 130429) arrives early.
    assert run(message) is None

    message.refresh_from_db()
    assert message.status == Message.Status.QUEUED
    assert len(fake_graph.calls_to("send_message")) == 1


def test_waits_grow_and_the_limit_stops_after_about_an_hour(conversation, fake_graph, frozen):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit(), times=1000)
    started = timezone.now()

    waits = []
    for _ in range(100):
        if run(message) == Message.Status.FAILED:
            break
        wait = wait_of(message)
        waits.append(wait.next_attempt_at - timezone.now())
        frozen.move_to(wait.next_attempt_at, tick=False)
    else:
        pytest.fail("The message never stopped waiting")

    message.refresh_from_db()
    assert (message.status, message.error_code) == ("failed", "130429")
    assert "after 60 minutes of retries" in message.error_message
    assert timezone.now() - started == timedelta(hours=1)  # the last try is at the deadline
    assert not SendWait.objects.filter(message=message).exists()
    assert waits[1] > waits[0] and waits[3] > waits[1]
    assert max(waits) <= timedelta(seconds=retry.BACKOFF_CAP_SECONDS)
    # About 20 requests an hour, not a tight loop.
    assert 12 <= len(fake_graph.calls_to("send_message")) <= 40


def test_inbox_replies_give_up_sooner(conversation, fake_graph, frozen):
    message = queue_text(conversation, source=Message.Source.INBOX)
    fake_graph.fail("send_message", speed_limit(), times=1000)
    started = timezone.now()

    while run(message) != Message.Status.FAILED:
        frozen.move_to(wait_of(message).next_attempt_at, tick=False)

    assert timezone.now() - started == timedelta(minutes=5)
    message.refresh_from_db()
    assert message.error_code == "130429"


def test_retry_after_header_is_respected(conversation, fake_graph, frozen):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit(retry_after=45))

    run(message)

    assert wait_of(message).next_attempt_at - timezone.now() == timedelta(seconds=45)


def test_http_429_without_a_code_waits(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", error_from_response(429, {}))

    assert run(message) == Message.Status.QUEUED
    assert wait_of(message).attempts == 1


def test_media_upload_refused_for_speed_waits_without_sending(workspace, conversation, fake_graph):
    asset = MediaAssetFactory(workspace=workspace)
    message = sending.send_message(
        workspace=workspace,
        contact=conversation.contact,
        content=sending.MediaContent(asset),
        source=Message.Source.INBOX,
        dispatch=False,
    )
    fake_graph.fail("upload_media", speed_limit())

    assert run(message) == Message.Status.QUEUED

    assert fake_graph.calls_to("send_message") == []
    assert wait_of(message).attempts == 1


# --- Errors that must not wait ------------------------------------------------------------------


def test_network_error_on_a_retry_is_not_retried(conversation, fake_graph, commit, recorded):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)
    fake_graph.fail("send_message", NetworkError("Read timed out"))

    with commit():
        assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert (message.status, message.error_code) == ("failed", "network_unknown")
    assert not SendWait.objects.filter(message=message).exists()
    assert len(fake_graph.calls_to("send_message")) == 2
    # The sweep never sends it again.
    with commit():
        assert dispatch_waiting() == 0
    assert len(fake_graph.calls_to("send_message")) == 2


def test_network_error_on_first_send_is_unchanged(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", NetworkError("Read timed out"))

    assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert message.error_code == "network_unknown"
    assert not SendWait.objects.exists()


def test_response_without_a_message_id_is_not_retried(conversation, fake_graph, monkeypatch):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)
    monkeypatch.setattr(fake_graph, "send_message", lambda *args, **kwargs: {"messages": []})

    assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert message.error_code == "invalid_response"
    assert not SendWait.objects.filter(message=message).exists()


def test_other_rate_limits_keep_their_retries(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", RateLimitedError("Pair rate limit", code=131056), times=2)

    run(message, retries=MAX_SEND_RETRIES - 1)

    message.refresh_from_db()
    assert (message.status, message.error_code) == ("failed", "131056")
    assert not SendWait.objects.exists()


def test_a_final_error_on_a_retry_fails_with_its_code(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)
    fake_graph.fail("send_message", InvalidParameterError("Bad parameter", code=100))

    assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert message.error_code == "100"
    assert not SendWait.objects.filter(message=message).exists()


# --- Checks before each retry ---------------------------------------------------------------------


def test_opt_out_during_the_wait_stops_the_message(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    contact = conversation.contact
    contact.marketing_opt_in_status = Contact.OptInStatus.OPTED_OUT
    contact.opted_out_at = timezone.now()
    contact.save()
    make_due(message)

    assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert message.error_code == "contact_opted_out"
    assert len(fake_graph.calls_to("send_message")) == 1
    assert not SendWait.objects.filter(message=message).exists()


def test_service_window_closing_during_the_wait_stops_free_form(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    conversation.service_window_expires_at = timezone.now() - timedelta(minutes=1)
    conversation.save()
    make_due(message)

    assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert message.error_code == "outside_service_window"
    assert len(fake_graph.calls_to("send_message")) == 1


def test_a_held_message_is_checked_again_later(conversation, fake_graph, frozen, monkeypatch):
    held = {"on": True}

    def check(message):
        if held["on"]:
            raise sending.RetryHeld()

    monkeypatch.setitem(sending._RETRY_CHECKS, Message.Source.CAMPAIGN, check)
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    frozen.shift(timedelta(seconds=5))

    assert run(message) == Message.Status.QUEUED

    wait = wait_of(message)
    assert wait.attempts == 1  # holding is not an attempt
    assert wait.next_attempt_at == timezone.now() + timedelta(seconds=60)
    assert len(fake_graph.calls_to("send_message")) == 1

    held["on"] = False
    frozen.shift(timedelta(seconds=60))
    assert run(message) == Message.Status.SENT


def test_a_message_held_past_its_limit_fails(conversation, fake_graph, frozen, monkeypatch):
    def hold(message):
        raise sending.RetryHeld()

    monkeypatch.setitem(sending._RETRY_CHECKS, Message.Source.CAMPAIGN, hold)
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)

    while run(message) != Message.Status.FAILED:
        frozen.move_to(wait_of(message).next_attempt_at, tick=False)

    message.refresh_from_db()
    assert message.error_code == "130429"
    assert len(fake_graph.calls_to("send_message")) == 1


def test_a_retry_check_can_stop_the_message(conversation, fake_graph, monkeypatch):
    class Stopped(sending.SendPolicyError):
        default_code = "stopped_for_test"

    def stop(message):
        raise Stopped()

    monkeypatch.setitem(sending._RETRY_CHECKS, Message.Source.CAMPAIGN, stop)
    message = queue_text(conversation)

    # The first send is unchanged: retry checks run only on retries.
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)

    assert run(message) == Message.Status.FAILED
    message.refresh_from_db()
    assert message.error_code == "stopped_for_test"
    assert len(fake_graph.calls_to("send_message")) == 1


# --- Restarts, redelivery and the sweep --------------------------------------------------------


def test_restart_mid_wait_sends_once_from_the_sweep(conversation, fake_graph, commit):
    """The countdown task was lost with the worker: the state in the database is enough."""
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)  # its countdown is never run: the on_commit callback is dropped
    make_due(message)

    with commit():
        assert dispatch_waiting() == 1
    with commit():
        assert dispatch_waiting() == 0

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.calls_to("send_message")) == 2
    assert not SendWait.objects.exists()


def test_sweep_leaves_rows_that_are_not_late_yet(conversation, fake_graph, frozen):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    frozen.move_to(wait_of(message).next_attempt_at, tick=False)

    # Due now, but its own countdown normally dispatches it: the sweep waits SWEEP_GRACE.
    assert dispatch_waiting() == 0
    frozen.shift(SWEEP_GRACE)
    assert dispatch_waiting() == 1


def test_a_lost_sweep_dispatch_is_sent_again_after_the_lease(
    conversation, fake_graph, frozen, django_capture_on_commit_callbacks
):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)

    with django_capture_on_commit_callbacks(execute=False) as lost:
        assert dispatch_waiting() == 1  # its task is lost (not run)
    assert len(lost) == 1
    wait = wait_of(message)
    assert wait.lease_until == timezone.now() + SWEEP_LEASE
    assert dispatch_waiting() == 0  # leased

    frozen.shift(SWEEP_LEASE + timedelta(seconds=1))
    with django_capture_on_commit_callbacks(execute=True):
        assert dispatch_waiting() == 1

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.calls_to("send_message")) == 2


def test_two_workers_with_the_same_waiting_message_send_it_once(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)

    # The countdown task, the sweep's task and a redelivered copy all run.
    results = [run(message), run(message), run(message)]

    assert results == [Message.Status.SENT, None, None]
    assert len(fake_graph.calls_to("send_message")) == 2


def test_a_message_claimed_by_another_worker_is_not_sent(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)
    Message.objects.filter(pk=message.pk).update(status=Message.Status.SENDING)

    assert run(message) is None
    assert dispatch_waiting() == 0  # sending: left to its worker (or fail_stuck_messages)
    assert SendWait.objects.filter(message=message).exists()
    assert len(fake_graph.calls_to("send_message")) == 1


def test_a_worker_dying_mid_send_of_a_retry_is_failed_unknown(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    Message.objects.filter(pk=message.pk).update(
        status=Message.Status.SENDING, updated_at=timezone.now() - timedelta(hours=1)
    )

    assert fail_stuck_messages() == 1

    message.refresh_from_db()
    assert (message.status, message.error_code) == ("failed", "network_unknown")
    assert not SendWait.objects.filter(message=message).exists()


def test_sweep_deletes_rows_of_messages_that_are_no_longer_queued(conversation, fake_graph):
    sent = queue_text(conversation, body="one")
    failed = queue_text(conversation, body="two")
    for message in (sent, failed):
        fake_graph.fail("send_message", speed_limit())
        run(message)
        make_due(message)
    # Sent by older code during a deploy; failed some other way.
    Message.objects.filter(pk=sent.pk).update(status=Message.Status.SENT, wamid="wamid.OLD1")
    Message.objects.filter(pk=failed.pk).update(status=Message.Status.FAILED)

    assert dispatch_waiting() == 0

    assert not SendWait.objects.exists()
    assert len(fake_graph.calls_to("send_message")) == 2


def test_a_message_too_late_after_an_outage_fails_without_sending(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    SendWait.objects.filter(message=message).update(
        next_attempt_at=timezone.now() - timedelta(hours=3),
        deadline=timezone.now() - timedelta(hours=2),
    )

    assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert message.error_code == "130429"
    assert len(fake_graph.calls_to("send_message")) == 1


def test_deleting_the_message_deletes_its_wait(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)

    Message.objects.filter(pk=message.pk).delete()

    assert not SendWait.objects.exists()


def test_sweep_uses_a_constant_number_of_queries(
    workspace, contact, number, fake_graph, django_assert_max_num_queries
):
    conversation = ConversationFactory(
        workspace=workspace, contact=contact, phone_number=number, window_open=True
    )
    messages = [queue_text(conversation, body=f"Hello {n}") for n in range(25)]
    fake_graph.fail("send_message", speed_limit(), times=25)
    for message in messages:
        run(message)
    SendWait.objects.update(next_attempt_at=timezone.now() - timedelta(minutes=1))
    # Five more whose messages were sent meanwhile: deleted in the same run.
    Message.objects.filter(pk__in=[m.pk for m in messages[:5]]).update(status="sent")

    with django_assert_max_num_queries(6):
        assert dispatch_waiting() == 20

    assert SendWait.objects.count() == 20


def test_sweep_serves_every_workspace_and_keeps_rows_in_their_own(
    conversation, other_workspace, fake_graph, commit
):
    other_number = PhoneNumberFactory(
        workspace=other_workspace, waba__workspace=other_workspace, is_default=True
    )
    other_conversation = ConversationFactory(
        workspace=other_workspace, phone_number=other_number, window_open=True
    )
    mine = queue_text(conversation)
    theirs = queue_text(other_conversation)
    fake_graph.fail("send_message", speed_limit(), times=2)
    run(mine)
    run(theirs)

    assert wait_of(mine).workspace_id == conversation.workspace_id
    assert wait_of(theirs).workspace_id == other_workspace.pk
    SendWait.objects.update(next_attempt_at=timezone.now() - timedelta(minutes=1))
    with commit():
        assert dispatch_waiting() == 2

    sent = {call.kwargs["phone_number_id"] for call in fake_graph.calls_to("send_message")[2:]}
    assert sent == {conversation.phone_number.phone_number_id, other_number.phone_number_id}


# --- Slowing the number down -------------------------------------------------------------------


class RecordingLimiter:
    def __init__(self) -> None:
        self.slowed: list[str] = []

    def acquire(self, key: str) -> float:
        return 0.0

    def slow_down(self, key: str) -> float:
        self.slowed.append(key)
        return 40.0


def test_130429_slows_the_number_down(conversation, fake_graph):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    recording = RecordingLimiter()

    with limiter.override_limiter(recording):
        run(message)

    assert recording.slowed == [conversation.phone_number.phone_number_id]


def test_a_limiter_without_slow_down_is_left_alone(conversation, fake_graph):
    class Plain:
        def acquire(self, key: str) -> float:
            return 0.0

    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())

    with limiter.override_limiter(Plain()):
        assert run(message) == Message.Status.QUEUED


def test_slowdown_halves_then_recovers():
    full = 80.0
    rate, changed = limiter.rate_after_limit(full, None, None, 1000.0)
    assert (rate, changed) == (40.0, True)
    # Hits in the same burst count once.
    assert limiter.rate_after_limit(full, 40.0, 1000.0, 1001.0) == (40.0, False)
    # A later hit halves the current rate again.
    assert limiter.rate_after_limit(full, 40.0, 1000.0, 1003.0)[0] == pytest.approx(
        40.0 * 2 ** (3 / 30) / 2
    )
    # Recovery: doubles every 30 s, never above the full rate.
    assert limiter.effective_rate(full, 40.0, 1000.0, 1000.0) == 40.0
    assert limiter.effective_rate(full, 10.0, 1000.0, 1030.0) == pytest.approx(20.0)
    assert limiter.effective_rate(full, 10.0, 1000.0, 1090.0) == pytest.approx(80.0)
    assert limiter.effective_rate(full, 10.0, 1000.0, 5000.0) == 80.0
    assert limiter.effective_rate(full, None, None, 1000.0) == 80.0


def test_slowdown_never_goes_below_the_minimum():
    rate = 80.0
    at = 0.0
    for _ in range(19):
        rate, _ = limiter.rate_after_limit(80.0, rate, at, at + 2.0)
        at += 2.0
    assert rate == limiter.MIN_RATE_PER_SECOND


def test_slowdown_ttl_lasts_until_recovered():
    assert limiter.slowdown_ttl(80.0, 80.0, 30.0) == 60
    assert limiter.slowdown_ttl(80.0, 40.0, 30.0) == 90
    assert limiter.slowdown_ttl(80.0, 10.0, 30.0) == 150


def _redis_or_skip():
    redis = pytest.importorskip("redis")
    url = "redis://localhost:6379/15"
    try:
        redis.Redis.from_url(url, socket_connect_timeout=0.5).ping()
    except redis.RedisError:
        pytest.skip("Redis is not running")
    return redis, url


def test_redis_slowdown_per_number_and_recovery():
    redis, url = _redis_or_skip()
    bucket = limiter.RedisTokenBucketLimiter(url, rate_per_second=10, burst=10)
    key, other = f"test-{uuid.uuid4().hex}", f"test-{uuid.uuid4().hex}"
    client = redis.Redis.from_url(url)
    try:
        assert bucket.slow_down(key) == pytest.approx(5.0)
        assert bucket.slow_down(key) == pytest.approx(5.0, rel=0.05)  # same burst: once
        slow = client.hgetall(f"{limiter.SLOW_KEY_PREFIX}{key}")
        assert float(slow[b"rate"]) == pytest.approx(5.0)
        ttl = client.ttl(f"{limiter.SLOW_KEY_PREFIX}{key}")
        assert 60 < ttl <= limiter.slowdown_ttl(10.0, 5.0, limiter.RECOVERY_DOUBLING_SECONDS)

        # The slowed number's burst is half: 5 sends now, then a wait of about 1/5 s.
        assert [bucket.acquire(key) for _ in range(5)] == [0.0] * 5
        assert 0.0 < bucket.acquire(key) <= 0.25
        # Another number is not slowed.
        assert [bucket.acquire(other) for _ in range(10)] == [0.0] * 10
        assert not client.exists(f"{limiter.SLOW_KEY_PREFIX}{other}")

        # Recovered (as if the 130429 were long ago): the full burst again.
        client.hset(f"{limiter.SLOW_KEY_PREFIX}{key}", "ts", "0")
        client.delete(f"{limiter.KEY_PREFIX}{key}")
        assert [bucket.acquire(key) for _ in range(10)] == [0.0] * 10
    finally:
        client.delete(
            *(
                f"{prefix}{k}"
                for prefix in (limiter.KEY_PREFIX, limiter.SLOW_KEY_PREFIX)
                for k in (key, other)
            )
        )


def test_redis_slowdown_fails_open():
    unreachable = limiter.RedisTokenBucketLimiter("redis://127.0.0.1:1/0", rate_per_second=80)

    assert unreachable.slow_down("106540352242922") == 80.0
