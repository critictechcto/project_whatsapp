"""Meta's 130429 (throughput reached): the message waits in the database and is sent again later,
the number slows down, and nothing is ever sent twice."""

import heapq
import math
import time
import uuid
from datetime import timedelta

import pytest
from django.db.models import BooleanField, ExpressionWrapper, Value
from django.utils import timezone

from apps.contacts.models import Contact
from apps.inbox import holds, limiter, retry, sending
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


def test_backoff_respects_retry_after_even_above_the_cap():
    assert retry.backoff_seconds(1, retry_after=20, rng=Edge("low")) == 20
    assert retry.backoff_seconds(1, retry_after=900, rng=Edge("low")) == 900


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
    for key in ("orders:1:payment_link:2", "orders:1:notify:payment_reminder:17000"):
        link = msg(
            source=Message.Source.COMMERCE, order_placed_at=timezone.now(), idempotency_key=key
        )
        assert retry.retry_limit(link) == timedelta(minutes=10)
    shipped = msg(
        source=Message.Source.COMMERCE,
        order_placed_at=timezone.now(),
        idempotency_key="orders:1:notify:shipped:17000",
    )
    assert retry.retry_limit(shipped) == timedelta(minutes=30)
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


def test_a_long_retry_after_is_left_to_the_sweep(
    conversation, fake_graph, frozen, django_capture_on_commit_callbacks
):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit(retry_after=900))

    with django_capture_on_commit_callbacks(execute=False) as scheduled:
        run(message)

    # 15 minutes: no countdown task (above 300 s), the wait is in the row.
    assert wait_of(message).next_attempt_at - timezone.now() == timedelta(seconds=900)
    assert not any("apply_async" in repr(callback) for callback in scheduled)
    frozen.shift(timedelta(seconds=899))
    assert dispatch_waiting() == 0
    frozen.shift(timedelta(seconds=1) + SWEEP_GRACE)
    with django_capture_on_commit_callbacks(execute=True):
        assert dispatch_waiting() == 1
    message.refresh_from_db()
    assert message.status == Message.Status.SENT


def test_a_retry_after_beyond_the_deadline_stops_at_the_deadline(conversation, fake_graph, frozen):
    message = queue_text(conversation, source=Message.Source.INBOX)
    fake_graph.fail("send_message", speed_limit(retry_after=900))

    run(message)

    wait = wait_of(message)
    assert wait.next_attempt_at == wait.deadline == timezone.now() + timedelta(minutes=5)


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


# --- Holds: an owner (the campaign) pauses or cancels queued messages ----------------------------


class FakeStops(sending.StopRules):
    """Stop rules for the campaign source whose status the test sets (``state``)."""

    stop_code = "stopped_for_test"
    stop_detail = "Not sent: stopped for the test."

    def __init__(self, state=sending.SEND) -> None:
        self.state = state
        self.locked = 0
        self.before_lock = None  # runs when a worker takes the owner's lock

    def stopped(self):
        return ExpressionWrapper(Value(self.state != sending.SEND), output_field=BooleanField())

    def status(self, message):
        return self.state

    def locked_status(self, message):
        self.locked += 1
        if self.before_lock is not None:
            self.before_lock()
        return self.state

    def statuses(self, refs):
        return {ref: self.state for ref in refs}


@pytest.fixture
def stops(monkeypatch):
    rules = FakeStops()
    monkeypatch.setitem(sending._STOP_RULES, Message.Source.CAMPAIGN, rules)
    return rules


def release(conversation):
    return holds.release_held(
        workspace_id=conversation.workspace_id,
        source=Message.Source.CAMPAIGN,
        source_ref="campaign-7",
    )


def queue_otp(conversation, template):
    message = sending.send_message(
        workspace=conversation.workspace,
        contact=conversation.contact,
        content=sending.TemplateContent(template, body_params=["Asha", "ORD-1"]),
        conversation=conversation,
        source=Message.Source.CAMPAIGN,
        source_ref="campaign-7",
        dispatch=False,
    )
    Message.objects.filter(pk=message.pk).update(
        template_category=MessageTemplate.Category.AUTHENTICATION
    )
    message.refresh_from_db()
    return message


def test_a_held_message_waits_without_polling(conversation, fake_graph, frozen, stops):
    stops.state = sending.HOLD
    message = queue_text(conversation)

    assert run(message) == Message.Status.QUEUED
    assert run(message) == Message.Status.QUEUED  # a duplicate task: still held, once

    message.refresh_from_db()
    assert message.status == Message.Status.QUEUED
    assert message.error_message == retry.HELD_TEXT
    wait = wait_of(message)
    assert (wait.attempts, wait.held_since) == (0, timezone.now())
    assert wait.next_attempt_at == timezone.now() + holds.HOLD_CHECK_AFTER
    assert fake_graph.calls_to("send_message") == []
    # No periodic runs: the sweep leaves it alone until its 30-minute safety check.
    frozen.shift(timedelta(minutes=29))
    assert dispatch_waiting() == 0


def test_release_sends_each_held_message_once(conversation, fake_graph, stops, commit):
    stops.state = sending.HOLD
    first, second = queue_text(conversation, body="one"), queue_text(conversation, body="two")
    run(first)
    run(second)
    stops.state = sending.SEND

    with commit():
        assert release(conversation) == 2
    with commit():
        assert release(conversation) == 0  # Resume run twice queues nothing twice

    for message in (first, second):
        message.refresh_from_db()
        assert (message.status, message.error_message) == ("sent", "")
    assert len(fake_graph.calls_to("send_message")) == 2
    assert not SendWait.objects.exists()


def test_resume_between_the_check_and_the_hold_still_sends_once(
    conversation, fake_graph, stops, commit
):
    """The worker sees "paused", then Resume commits and releases (nothing is held yet), then
    the worker takes the lock: it sees "running" and sends, instead of holding for ever."""
    stops.state = sending.HOLD
    message = queue_text(conversation)

    def resume():
        stops.state = sending.SEND
        release(conversation)

    stops.before_lock = resume
    with commit():
        assert run(message) == Message.Status.SENT

    assert stops.locked == 1
    assert len(fake_graph.calls_to("send_message")) == 1
    assert not SendWait.objects.exists()


def test_pause_resume_pause_in_quick_succession(conversation, fake_graph, stops, commit):
    stops.state = sending.HOLD
    message = queue_text(conversation)
    run(message)
    stops.state = sending.SEND
    release(conversation)  # its dispatch (on commit) never ran: paused again first
    stops.state = sending.HOLD

    with commit():
        assert run(message) == Message.Status.QUEUED  # held again
    assert wait_of(message).held_since is not None
    stops.state = sending.SEND
    with commit():
        assert release(conversation) == 1

    message.refresh_from_db()
    assert message.status == Message.Status.SENT
    assert len(fake_graph.calls_to("send_message")) == 1


def test_held_time_does_not_count_toward_the_limit(conversation, fake_graph, frozen, stops):
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    deadline = wait_of(message).deadline
    stops.state = sending.HOLD
    frozen.shift(timedelta(seconds=5))
    run(message)
    frozen.shift(timedelta(hours=3))  # paused three hours: past its one-hour limit

    stops.state = sending.SEND
    release(conversation)

    assert wait_of(message).deadline == deadline + timedelta(hours=3)
    assert run(message) == Message.Status.SENT


def test_a_held_one_time_password_is_never_sent_late(
    conversation, template, fake_graph, frozen, stops
):
    stops.state = sending.HOLD
    message = queue_otp(conversation, template)
    run(message)
    frozen.shift(timedelta(minutes=10))
    stops.state = sending.SEND
    release(conversation)

    assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert (message.error_code, message.error_message) == (
        retry.NOT_IN_TIME_CODE,
        retry.NOT_IN_TIME_TEXT,
    )
    assert fake_graph.calls_to("send_message") == []


def test_a_stopped_message_is_never_sent(conversation, fake_graph, stops, commit, recorded):
    stops.state = sending.STOP
    message = queue_text(conversation)

    with commit():
        assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert message.error_code == "stopped_for_test"
    assert fake_graph.calls_to("send_message") == []
    assert [e.error_code for e in recorded.of(MessageDeliveryUpdated)] == ["stopped_for_test"]


def test_the_sweep_releases_or_stops_held_messages_whose_owner_changed(
    conversation, fake_graph, stops, commit
):
    stops.state = sending.HOLD
    kept, later = queue_text(conversation, body="one"), queue_text(conversation, body="two")
    run(kept)
    run(later)
    with commit():
        dispatch_waiting()
    assert SendWait.objects.filter(held_since__isnull=False).count() == 2  # still paused

    stops.state = sending.SEND  # resumed, but its release was lost
    with commit():
        dispatch_waiting()

    kept.refresh_from_db()
    assert kept.status == Message.Status.SENT
    assert len(fake_graph.calls_to("send_message")) == 2

    stops.state = sending.HOLD
    third = queue_text(conversation, body="three")
    run(third)
    stops.state = sending.STOP  # cancelled, and its stop was lost
    with commit():
        dispatch_waiting()
    third.refresh_from_db()
    assert (third.status, third.error_code) == ("failed", "stopped_for_test")


def test_other_sources_are_never_held(conversation, fake_graph, stops):
    stops.state = sending.HOLD
    reply = queue_text(conversation, source=Message.Source.INBOX)

    assert run(reply) == Message.Status.SENT
    assert stops.locked == 0


def test_the_normal_send_path_takes_no_owner_lock(conversation, fake_graph, stops):
    message = queue_text(conversation)

    assert run(message) == Message.Status.SENT
    assert run(message) is None  # already sent
    assert stops.locked == 0


# --- Long limiter waits -------------------------------------------------------------------------


class BookedFor:
    """A limiter that books every message ``seconds`` ahead."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    def reserve(self, key, token=None):
        return limiter.Reservation(self.seconds, True)


def test_a_long_limiter_wait_gets_a_row_for_the_sweep(conversation, fake_graph, monkeypatch):
    from apps.inbox import tasks

    monkeypatch.setattr(tasks.dispatch_message, "apply_async", lambda *a, **k: None)
    message = queue_text(conversation)

    with limiter.override_limiter(BookedFor(120.0)):
        assert run(message) == Message.Status.QUEUED

    wait = wait_of(message)
    assert wait.attempts == 0
    ahead = wait.next_attempt_at - timezone.now()
    assert timedelta(seconds=117) <= ahead <= timedelta(seconds=120)
    message.refresh_from_db()
    assert message.error_code == ""  # not "Waiting": Meta refused nothing


def test_a_short_limiter_wait_gets_no_row(conversation, fake_graph, monkeypatch):
    from apps.inbox import tasks

    monkeypatch.setattr(tasks.dispatch_message, "apply_async", lambda *a, **k: None)
    message = queue_text(conversation)

    with limiter.override_limiter(BookedFor(5.0)):
        assert run(message) == Message.Status.QUEUED

    assert not SendWait.objects.exists()


def test_a_failing_schedule_leaves_a_row_for_the_sweep(conversation, fake_graph, monkeypatch):
    from apps.inbox import tasks

    def broken(*args, **kwargs):
        raise ConnectionError("broker down")

    monkeypatch.setattr(tasks.dispatch_message, "apply_async", broken)
    message = queue_text(conversation)

    with limiter.override_limiter(BookedFor(5.0)):
        assert run(message) == Message.Status.QUEUED

    assert wait_of(message).attempts == 0
    message.refresh_from_db()
    assert message.status == Message.Status.QUEUED


def test_a_limiter_wait_past_a_wall_clock_deadline_fails_instead(
    conversation, fake_graph, frozen, monkeypatch
):
    from apps.inbox import tasks

    monkeypatch.setattr(tasks.dispatch_message, "apply_async", lambda *a, **k: None)
    message = queue_text(conversation, source=Message.Source.INBOX)
    fake_graph.fail("send_message", speed_limit())
    run(message)  # 130429: a 5-minute wait starts
    frozen.move_to(wait_of(message).next_attempt_at, tick=False)

    with limiter.override_limiter(BookedFor(310.0)):
        assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert (message.error_code, message.error_message) == ("130429", retry.QUEUE_TOO_LONG_TEXT)
    assert len(fake_graph.calls_to("send_message")) == 1


def test_a_limiter_wait_past_a_campaign_deadline_fails_too(
    conversation, fake_graph, frozen, monkeypatch
):
    from apps.inbox import tasks

    monkeypatch.setattr(tasks.dispatch_message, "apply_async", lambda *a, **k: None)
    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    SendWait.objects.filter(message=message).update(
        deadline=timezone.now() + timedelta(seconds=60),
        next_attempt_at=timezone.now() - timedelta(seconds=1),
    )

    with limiter.override_limiter(BookedFor(120.0)):
        assert run(message) == Message.Status.FAILED

    message.refresh_from_db()
    assert (message.error_code, message.error_message) == ("130429", retry.QUEUE_TOO_LONG_TEXT)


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
    assert message.error_message == retry.TOO_LATE_TEXT
    assert message.error_message.startswith("Not sent in time")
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

    # The held-message safety net (one query when nothing is held), then one query per step.
    with django_assert_max_num_queries(8):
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
    # Hits in the same burst count once: the rate is not halved again, and it keeps recovering
    # as it does between hits (the same sums as the Lua script).
    assert limiter.rate_after_limit(full, 40.0, 1000.0, 1001.0) == (
        pytest.approx(40.0 * 2 ** (1 / 30)),
        False,
    )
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


class FakeClock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_redis_slowdown_per_number_and_recovery():
    redis, url = _redis_or_skip()
    clock = FakeClock()
    bucket = limiter.RedisTokenBucketLimiter(url, rate_per_second=10, burst=10, clock=clock)
    key, other = f"test-{uuid.uuid4().hex}", f"test-{uuid.uuid4().hex}"
    client = redis.Redis.from_url(url)
    try:
        assert bucket.slow_down(key) == pytest.approx(5.0)
        clock.now += 1
        assert bucket.slow_down(key) == pytest.approx(5.0 * 2 ** (1 / 30))  # same burst: once
        slow = client.hgetall(f"{limiter.SLOW_KEY_PREFIX}{key}")
        assert float(slow[b"rate"]) == pytest.approx(5.0)
        ttl = client.ttl(f"{limiter.SLOW_KEY_PREFIX}{key}")
        assert 60 < ttl <= limiter.slowdown_ttl(10.0, 5.0, limiter.RECOVERY_DOUBLING_SECONDS)

        # The slowed number's burst is about half: 5 sends now, then booked slots 1/rate apart.
        clock.now -= 1
        assert [bucket.acquire(key) for _ in range(5)] == [0.0] * 5
        assert bucket.acquire(key) == pytest.approx(0.2)
        assert bucket.acquire(key) == pytest.approx(0.4)
        # Another number is not slowed.
        assert [bucket.acquire(other) for _ in range(10)] == [0.0] * 10
        assert not client.exists(f"{limiter.SLOW_KEY_PREFIX}{other}")

        # Recovered (the 130429 was long ago) and the debt paid: the full burst again.
        clock.now += 3600
        assert [bucket.acquire(key) for _ in range(10)] == [0.0] * 10
        assert bucket.acquire(key) == pytest.approx(0.1)
    finally:
        client.delete(
            *(
                f"{prefix}{k}"
                for prefix in (limiter.KEY_PREFIX, limiter.SLOW_KEY_PREFIX)
                for k in (key, other)
            )
        )


def test_redis_and_memory_limiters_do_the_same_sums():
    """The Lua scripts and ``MemoryTokenBucketLimiter`` (used by the load test) agree."""
    redis, url = _redis_or_skip()
    clock = FakeClock()
    options = {"rate_per_second": 4, "burst": 4, "doubling_seconds": 20, "clock": clock}
    real = limiter.RedisTokenBucketLimiter(url, **options)
    memory = limiter.MemoryTokenBucketLimiter(**options)
    key = f"test-{uuid.uuid4().hex}"
    tokens = [f"msg-{uuid.uuid4().hex}" for _ in range(12)]
    client = redis.Redis.from_url(url)
    try:
        steps = []
        for index, token in enumerate(tokens):
            if index == 6:
                steps.append(("slow", real.slow_down(key), memory.slow_down(key)))
            steps.append(("reserve", real.reserve(key, token), memory.reserve(key, token)))
            steps.append(("capacity", real.capacity(key, 2), memory.capacity(key, 2)))
            clock.now += 0.1
        clock.now += 1.0
        for token in tokens:  # each comes back: its slot, not a new one
            steps.append(("again", real.reserve(key, token), memory.reserve(key, token)))
        for name, got, expected in steps:
            if isinstance(expected, limiter.Reservation):
                assert got.reserved == expected.reserved, name
                assert got.wait == pytest.approx(expected.wait, abs=1e-6), name
            else:
                assert got == pytest.approx(expected, abs=1e-6), name
    finally:
        keys = [f"{limiter.KEY_PREFIX}{key}", f"{limiter.SLOW_KEY_PREFIX}{key}"]
        client.delete(*keys, *(f"{limiter.SLOT_KEY_PREFIX}{token}" for token in tokens))


def test_redis_and_memory_limiters_agree_on_the_horizon_and_the_ttls():
    redis, url = _redis_or_skip()
    clock = FakeClock()
    options = {"rate_per_second": 1, "burst": 1, "doubling_seconds": 30, "clock": clock}
    real = limiter.RedisTokenBucketLimiter(url, **options)
    memory = limiter.MemoryTokenBucketLimiter(**options)
    key = f"test-{uuid.uuid4().hex}"
    horizon = int(limiter.MAX_RESERVATION_SECONDS)
    tokens = [f"msg-{uuid.uuid4().hex}" for _ in range(horizon + 3)]
    client = redis.Redis.from_url(url)
    try:
        results = [(real.reserve(key, t), memory.reserve(key, t)) for t in tokens]
        for got, expected in results:
            assert got.reserved == expected.reserved
            assert got.wait == pytest.approx(expected.wait, abs=1e-6)
        # One slot now (the burst), then one a second up to the horizon, then nothing booked.
        assert [r.reserved for r, _ in results] == [True] * (horizon + 1) + [False] * 2
        assert results[-1][0] == limiter.Reservation(limiter.MAX_RESERVATION_SECONDS, False)
        assert real.capacity(key, 2) == memory.capacity(key, 2) == 0.0

        # The bucket lives until its debt is paid back, plus a minute.
        bucket_tokens, _ = memory.buckets[key]
        expected_ttl = limiter.bucket_ttl(bucket_tokens, 1.0, 1.0)
        assert abs(client.ttl(f"{limiter.KEY_PREFIX}{key}") - expected_ttl) <= 1
        # A booked slot lives for its wait plus SLOT_TTL_EXTRA_SECONDS; an unbooked one has none.
        booked, wait = tokens[10], results[10][0].wait
        expected_slot_ttl = math.ceil(wait) + limiter.SLOT_TTL_EXTRA_SECONDS
        assert abs(client.ttl(f"{limiter.SLOT_KEY_PREFIX}{booked}") - expected_slot_ttl) <= 1
        assert not client.exists(f"{limiter.SLOT_KEY_PREFIX}{tokens[-1]}")
        # A slowdown key lives until the rate has recovered, plus a minute.
        real.slow_down(key)
        memory.slow_down(key)
        slowed_rate, _ = memory.slowed[key]
        expected_slow_ttl = limiter.slowdown_ttl(1.0, slowed_rate, 30)
        assert abs(client.ttl(f"{limiter.SLOW_KEY_PREFIX}{key}") - expected_slow_ttl) <= 1
    finally:
        keys = [f"{limiter.KEY_PREFIX}{key}", f"{limiter.SLOW_KEY_PREFIX}{key}"]
        client.delete(*keys, *(f"{limiter.SLOT_KEY_PREFIX}{token}" for token in tokens))


def test_redis_slowdown_fails_open():
    unreachable = limiter.RedisTokenBucketLimiter("redis://127.0.0.1:1/0", rate_per_second=80)

    assert unreachable.slow_down("106540352242922") == 80.0
    assert unreachable.reserve("106540352242922", "msg-1") == limiter.NOW
    assert unreachable.capacity("106540352242922", 2) is None


# --- Booking slots instead of polling ---------------------------------------------------------


def memory_limiter(rate=5.0, burst=5.0, clock=None):
    return limiter.MemoryTokenBucketLimiter(
        rate_per_second=rate, burst=burst, doubling_seconds=1e9, clock=clock or FakeClock()
    )


def test_each_message_books_its_own_slot():
    clock = FakeClock()
    bucket = memory_limiter(clock=clock)

    assert [bucket.reserve("n", f"m{i}").wait for i in range(5)] == [0.0] * 5
    assert bucket.reserve("n", "m5") == limiter.Reservation(pytest.approx(0.2), True)
    assert bucket.reserve("n", "m6") == limiter.Reservation(pytest.approx(0.4), True)
    # m5 asking again (an early or duplicate run) gets its own slot back, not a new one.
    assert bucket.reserve("n", "m5").wait == pytest.approx(0.2)
    assert bucket.reserve("n", "m7").wait == pytest.approx(0.6)

    clock.now += 0.2
    assert bucket.reserve("n", "m5") == limiter.NOW  # its slot: send now
    assert "m5" not in bucket.slots


def test_slots_are_booked_up_to_the_horizon_only():
    clock = FakeClock()
    bucket = memory_limiter(rate=1.0, burst=1.0, clock=clock)
    horizon = int(limiter.MAX_RESERVATION_SECONDS)

    waits = [bucket.reserve("n", f"m{i}") for i in range(horizon + 1)]
    assert waits[-1] == limiter.Reservation(pytest.approx(horizon), True)

    beyond = bucket.reserve("n", "late")
    assert beyond == limiter.Reservation(limiter.MAX_RESERVATION_SECONDS, False)
    assert "late" not in bucket.slots
    assert bucket.capacity("n", 2) == 0.0


def test_capacity_follows_the_slowed_rate_and_the_booked_slots():
    clock = FakeClock()
    bucket = limiter.MemoryTokenBucketLimiter(
        rate_per_second=80, burst=80, doubling_seconds=1e9, clock=clock
    )
    assert bucket.capacity("n", 2) == 80 + 160

    bucket.slow_down("n")  # 40/s, burst 40
    assert bucket.capacity("n", 2) == 40 + 80
    for i in range(100):
        bucket.reserve("n", f"m{i}")
    assert bucket.capacity("n", 2) == 20  # 60 booked ahead, 80 more in two seconds


def test_a_limiter_wait_is_never_a_tight_loop():
    from apps.inbox.tasks import MIN_LIMITER_WAIT_SECONDS, _limiter_wait

    assert _limiter_wait(limiter.Reservation(0.001, True)) == MIN_LIMITER_WAIT_SECONDS
    assert _limiter_wait(limiter.Reservation(3.0, True)) == 3.0
    beyond = {_limiter_wait(limiter.Reservation(240.0, False)) for _ in range(20)}
    assert all(240.0 <= wait <= 300.0 for wait in beyond) and len(beyond) > 1


def test_the_limiter_books_one_slot_per_message_in_dispatch(conversation, fake_graph, monkeypatch):
    from apps.inbox import tasks

    clock = FakeClock(timezone.now().timestamp())
    bucket = memory_limiter(rate=1.0, burst=1.0, clock=clock)
    later: list = []

    def apply_async(args=None, kwargs=None, countdown=None, **options):
        later.append(countdown)  # the run at the slot, not run here

    monkeypatch.setattr(tasks.dispatch_message, "apply_async", apply_async)
    first, second = queue_text(conversation, body="one"), queue_text(conversation, body="two")

    with limiter.override_limiter(bucket):
        assert run(first) == Message.Status.SENT
        assert run(second) == Message.Status.QUEUED
        assert later == [pytest.approx(1.0)]
        assert bucket.slots == {str(second.pk): pytest.approx(clock.now + 1.0)}
        assert run(second) == Message.Status.QUEUED  # an early duplicate: same slot, no new one
        assert len(bucket.slots) == 1 and len(later) == 2
        clock.now += 1.0
        assert run(second) == Message.Status.SENT

    assert len(fake_graph.calls_to("send_message")) == 2


# --- Releases move the wait (no second chain) -------------------------------------------------


def test_a_retryable_error_after_a_wait_moves_the_wait_to_its_retry(
    conversation, fake_graph, frozen
):
    from apps.inbox.tasks import DUE_TOLERANCE
    from apps.whatsapp.client.errors import TransientError

    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)
    fake_graph.fail("send_message", TransientError("Service unavailable", code=131000))

    # Eager Celery runs its retry at once, before it is due, so that run does nothing.
    dispatch_message.apply(args=[str(message.pk)], throw=False)

    wait = wait_of(message)
    assert wait.next_attempt_at == timezone.now() + timedelta(seconds=5) - DUE_TOLERANCE
    assert wait.lease_until is None
    message.refresh_from_db()
    assert message.status == Message.Status.QUEUED
    # The sweep leaves it to that retry: no second chain.
    frozen.shift(timedelta(seconds=5) + SWEEP_GRACE - timedelta(seconds=2))
    assert dispatch_waiting() == 0
    assert run(message) == Message.Status.SENT  # the retry, when it comes
    assert len(fake_graph.calls_to("send_message")) == 3


class BookedOnce:
    """A limiter that books the first message 10 seconds ahead, then allows every send."""

    def __init__(self) -> None:
        self.calls = 0

    def reserve(self, key, token=None):
        self.calls += 1
        return limiter.Reservation(10.0, True) if self.calls == 1 else limiter.NOW


def test_a_limiter_wait_of_a_waiting_message_moves_the_wait(conversation, fake_graph, frozen):
    from apps.inbox.tasks import DUE_TOLERANCE

    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)
    make_due(message)

    with limiter.override_limiter(BookedOnce()):
        assert run(message) == Message.Status.QUEUED

        wait = wait_of(message)
        assert wait.next_attempt_at == timezone.now() + timedelta(seconds=10) - DUE_TOLERANCE
        frozen.shift(timedelta(seconds=10) + SWEEP_GRACE - timedelta(seconds=2))
        assert dispatch_waiting() == 0  # its own countdown does it
        assert run(message) == Message.Status.SENT
    assert len(fake_graph.calls_to("send_message")) == 2


def test_the_waiting_event_is_sent_each_time_a_message_starts_waiting(
    conversation, fake_graph, frozen, commit, recorded
):
    def waiting_events():
        return [e for e in recorded.of(MessageDeliveryUpdated) if e.status == "queued"]

    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit(), times=3)
    with commit():
        run(message)
    frozen.move_to(wait_of(message).next_attempt_at, tick=False)
    with commit():
        run(message)  # still waiting: no second event
    assert len(waiting_events()) == 1
    assert wait_of(message).attempts == 2

    # Its waiting code was cleared (for example by older code) while the row stayed: it starts
    # waiting again, and says so again.
    Message.objects.filter(pk=message.pk).update(error_code="", error_message="")
    frozen.move_to(wait_of(message).next_attempt_at, tick=False)
    with commit():
        run(message)
    assert len(waiting_events()) == 2


def test_the_database_cascades_a_message_deleted_by_code_that_doesnt_know_the_table(
    conversation, fake_graph
):
    from django.db import connection

    message = queue_text(conversation)
    fake_graph.fail("send_message", speed_limit())
    run(message)

    with connection.cursor() as cursor:  # no Django collector, as in the previous release
        cursor.execute("DELETE FROM inbox_message WHERE id = %s", [message.pk])

    assert not SendWait.objects.exists()


# --- Load: several hundred messages on one slowed number -----------------------------------------


class LoadSim:
    """A model of the production worker: one queue, two worker processes (``--concurrency 2``)
    and a fake clock. Each task is taken in order of when it is due and costs ``COST`` seconds of
    worker time; countdowns and ``delay`` put tasks on the queue instead of running them (as
    Redis and the worker's ETA timer do). Dispatch tasks are the real ``dispatch_message`` with
    its database work; the clock only moves by the modelled cost."""

    COST = 0.015

    def __init__(self, frozen, start: float) -> None:
        self.frozen = frozen
        self.queue: list = []
        self.seq = iter(range(10**9))
        self.workers = [start, start]
        self.last = start  # the clock never goes back
        self.runs: list[tuple[str, float, float]] = []  # (kind, due, started)

    def push(self, due: float, kind: str, payload=None) -> None:
        heapq.heappush(self.queue, (due, next(self.seq), kind, payload))

    def run(self, execute, until: float) -> None:
        while self.queue and self.queue[0][0] <= until:
            due, _, kind, payload = heapq.heappop(self.queue)
            worker = min(range(len(self.workers)), key=self.workers.__getitem__)
            started = max(due, self.workers[worker], self.last)
            self.last = started
            self.frozen.move_to(started, tick=False)
            execute(kind, payload)
            self.workers[worker] = started + self.COST
            self.runs.append((kind, due, started))

    def per_second(self, kind: str, since: float) -> int:
        """Most runs of ``kind`` started in any one-second window from ``since``."""
        times = sorted(started for k, _, started in self.runs if k == kind and started >= since)
        most, left = 0, 0
        for right, at in enumerate(times):
            while at - times[left] >= 1.0:
                left += 1
            most = max(most, right - left + 1)
        return most


def test_load_on_a_slowed_number_stays_bounded(
    workspace, contact, number, fake_graph, frozen, monkeypatch, django_capture_on_commit_callbacks
):
    from apps.inbox import tasks

    rate, queued_count, waiting_count = 5.0, 300, 30
    start = timezone.now().timestamp()
    bucket = limiter.MemoryTokenBucketLimiter(
        rate_per_second=80, burst=80, doubling_seconds=1e9
    )  # its clock is time.time, which the fake clock moves
    bucket.slowed[number.phone_number_id] = (rate, start)  # after a 130429: 5/s, burst 5
    sim = LoadSim(frozen, start)
    sent_at: list[float] = []
    original_send = fake_graph.send_message

    def send(phone_number_id, message):
        sent_at.append(time.time())
        return original_send(phone_number_id, message)

    def apply_async(args=None, kwargs=None, countdown=None, **options):
        sim.push(time.time() + float(countdown or 0), "dispatch", (args or [None])[0])

    monkeypatch.setattr(fake_graph, "send_message", send)
    monkeypatch.setattr(tasks.dispatch_message, "apply_async", apply_async)

    def execute(kind, payload):
        with django_capture_on_commit_callbacks(execute=True):
            if kind == "dispatch":
                tasks.dispatch_message.apply(args=[payload], throw=False)
            elif kind == "sweep":
                sweeps.append(tasks.dispatch_waiting())
            # "webhook": another task on the same queue; its work doesn't matter here.

    conversation = ConversationFactory(
        workspace=workspace, contact=contact, phone_number=number, window_open=True
    )
    queued = [queue_text(conversation, body=f"Offer {n}") for n in range(queued_count)]
    waiting = [queue_text(conversation, body=f"Waiting {n}") for n in range(waiting_count)]
    deadline = timezone.now() + timedelta(minutes=20)
    for n, message in enumerate(waiting):  # after an earlier 130429, due one a second
        due = timezone.now() + timedelta(seconds=10 + n)
        SendWait.objects.create(
            workspace=workspace,
            message=message,
            first_limited_at=timezone.now(),
            deadline=deadline,
            attempts=1,
            next_attempt_at=due,
        )
        Message.objects.filter(pk=message.pk).update(error_code="130429")
        sim.push(due.timestamp() + 0.5, "dispatch", str(message.pk))
    for message in queued:  # a campaign batch, dispatched together
        sim.push(start, "dispatch", str(message.pk))
    for tick in range(0, 120 * 4):
        sim.push(start + tick / 4, "webhook")
    sweeps: list[int] = []
    for tick in range(0, 120, 15):
        sim.push(start + tick, "sweep")

    with limiter.override_limiter(bucket):
        sim.run(execute, until=start + 600)

    total = queued_count + waiting_count
    assert Message.objects.filter(status=Message.Status.SENT).count() == total
    # Meta sees the slowed rate: the burst of 5, and the slots that fell due while the first 330
    # runs (about 2.5 s of worker time) were queued, then never more than about 5 a second.
    assert _most_in_a_second(sent_at) <= 5 + rate * 3 + 2
    assert _most_in_a_second([t for t in sent_at if t >= start + 4]) <= rate + 1
    # Each message runs about twice (queued, then at its slot), never polls.
    dispatch_runs = sum(1 for kind, _, _ in sim.runs if kind == "dispatch")
    assert dispatch_runs <= 2 * total + 10
    assert sim.per_second("dispatch", start + 4) <= 2 * rate + 3
    # Other tasks on the queue: delayed only by the first burst of 330 dispatches.
    delays = [(due, started - due) for kind, due, started in sim.runs if kind == "webhook"]
    assert max(delay for _, delay in delays) <= 3.0
    assert max(delay for due, delay in delays if due >= start + 4) <= 0.05
    # Waiting messages are sent before their deadline, and the sweep started no second chain.
    for message in waiting:
        message.refresh_from_db()
        assert message.status == Message.Status.SENT and message.sent_at <= deadline
    assert sweeps and sum(sweeps) == 0
    assert max(sent_at) - start == pytest.approx(total / rate, abs=3)


def _most_in_a_second(times: list[float]) -> int:
    times = sorted(times)
    most, left = 0, 0
    for right, at in enumerate(times):
        while at - times[left] >= 1.0:
            left += 1
        most = max(most, right - left + 1)
    return most
