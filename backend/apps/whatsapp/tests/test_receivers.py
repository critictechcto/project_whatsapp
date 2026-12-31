import uuid

import pytest

from apps.whatsapp.factories import PhoneNumberFactory, WhatsAppBusinessAccountFactory
from apps.whatsapp.models import WhatsAppBusinessAccount
from common.events import (
    AccountUpdate,
    BusinessCapabilityUpdate,
    PhoneNumberQualityUpdate,
    account_updated,
    business_capability_updated,
    emit,
    phone_number_quality_updated,
)

pytestmark = pytest.mark.django_db

Status = WhatsAppBusinessAccount.Status


# --- Phone number quality ----------------------------------------------------------------------


@pytest.fixture
def phone(workspace):
    return PhoneNumberFactory(
        waba__workspace=workspace,
        display_phone_number="+91 98000 41207",
        messaging_limit_tier="TIER_1K",
        quality_rating="GREEN",
    )


def quality_event(phone, **overrides):
    fields = {
        "workspace_id": phone.workspace_id,
        "waba_id": phone.waba.waba_id,
        "display_phone_number": "919800041207",
        "event": "DOWNGRADE",
        "max_daily_conversations_per_business": "TIER_10K",
        **overrides,
    }
    return PhoneNumberQualityUpdate(**fields)


def test_quality_update_refreshes_from_meta(phone, fake_graph, django_capture_on_commit_callbacks):
    fake_graph.add_phone_number(
        phone.waba.waba_id,
        phone.phone_number_id,
        quality_rating="YELLOW",
        messaging_limit_tier="TIER_10K",
    )

    for _ in range(2):
        with django_capture_on_commit_callbacks(execute=True):
            assert emit(phone_number_quality_updated, quality_event(phone)) == []

    phone.refresh_from_db()
    assert phone.quality_rating == "YELLOW"
    assert phone.messaging_limit_tier == "TIER_10K"
    assert len(fake_graph.calls_to("get_phone_number")) == 2


def test_quality_update_sets_tier_even_if_refresh_fails(
    phone, fake_graph, django_capture_on_commit_callbacks
):
    # The fake has no such number, so the refresh fails with a non-retryable error.
    with django_capture_on_commit_callbacks(execute=True):
        assert emit(phone_number_quality_updated, quality_event(phone)) == []

    phone.refresh_from_db()
    assert phone.messaging_limit_tier == "TIER_10K"
    assert phone.messaging_limit_updated_at is not None
    assert phone.last_error


def test_quality_update_never_reads_current_limit(
    phone, fake_graph, django_capture_on_commit_callbacks
):
    # On THROUGHPUT_UPGRADE Meta's ``current_limit`` is the throughput level, not the limit.
    event = quality_event(
        phone,
        event="THROUGHPUT_UPGRADE",
        current_limit="TIER_UNLIMITED",
        max_daily_conversations_per_business=None,
    )
    with django_capture_on_commit_callbacks(execute=True):
        assert emit(phone_number_quality_updated, event) == []

    phone.refresh_from_db()
    assert phone.messaging_limit_tier == "TIER_1K"


@pytest.mark.parametrize(
    ("raw", "tier"),
    [
        ("2000", "TIER_2K"),
        ("-1", "TIER_UNLIMITED"),
        ("TIER_100K", "TIER_100K"),
        ("250", "TIER_250"),
    ],
)
def test_quality_update_reads_the_portfolio_limit(phone, fake_graph, raw, tier):
    event = quality_event(phone, max_daily_conversations_per_business=raw)

    assert emit(phone_number_quality_updated, event) == []

    phone.refresh_from_db()
    assert phone.messaging_limit_tier == tier


# --- Business capability (portfolio messaging limit) ------------------------------------------


def capability_event(waba, **fields):
    return BusinessCapabilityUpdate(workspace_id=waba.workspace_id, waba_id=waba.waba_id, **fields)


def test_capability_update_sets_the_tier_on_every_number_of_the_portfolio(workspace):
    first = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="777")
    second = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="777")
    elsewhere = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="888")

    event = capability_event(first.waba, max_daily_conversations_per_business="TIER_10K")
    assert emit(business_capability_updated, event) == []

    for phone, tier in ((first, "TIER_10K"), (second, "TIER_10K"), (elsewhere, "TIER_1K")):
        phone.refresh_from_db()
        assert phone.messaging_limit_tier == tier


def test_capability_update_never_touches_another_workspace(workspace, other_workspace):
    ours = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="777")
    theirs = PhoneNumberFactory(waba__workspace=other_workspace, waba__business_id="777")

    event = capability_event(ours.waba, max_daily_conversations_per_business="-1")
    assert emit(business_capability_updated, event) == []

    ours.refresh_from_db()
    theirs.refresh_from_db()
    assert ours.messaging_limit_tier == "TIER_UNLIMITED"
    assert theirs.messaging_limit_tier == "TIER_1K"


def test_capability_update_without_a_portfolio_id_sets_only_that_account(workspace):
    ours = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="")
    other = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="")

    event = capability_event(ours.waba, max_daily_conversation_per_phone="2000")
    assert emit(business_capability_updated, event) == []

    ours.refresh_from_db()
    other.refresh_from_db()
    assert (ours.messaging_limit_tier, other.messaging_limit_tier) == ("TIER_2K", "TIER_1K")


@pytest.mark.parametrize("raw", [None, "", "TIER_NOT_SET", "lots", "0", "tier_2k; drop"])
def test_capability_update_ignores_unknown_values(workspace, raw):
    phone = PhoneNumberFactory(waba__workspace=workspace)

    event = capability_event(phone.waba, max_daily_conversations_per_business=raw)
    assert emit(business_capability_updated, event) == []

    phone.refresh_from_db()
    assert phone.messaging_limit_tier == "TIER_1K"


def test_capability_update_for_another_workspaces_account_is_ignored(workspace, other_workspace):
    phone = PhoneNumberFactory(waba__workspace=workspace)
    event = BusinessCapabilityUpdate(
        workspace_id=other_workspace.pk,
        waba_id=phone.waba.waba_id,
        max_daily_conversations_per_business="TIER_10K",
    )

    assert emit(business_capability_updated, event) == []

    phone.refresh_from_db()
    assert phone.messaging_limit_tier == "TIER_1K"


@pytest.mark.parametrize(
    "overrides",
    [
        {"workspace_id": uuid.uuid4()},
        {"waba_id": "999"},
        {"display_phone_number": "919999999999"},
        {"display_phone_number": ""},
    ],
)
def test_quality_update_ignores_unknown_numbers(phone, fake_graph, overrides):
    assert emit(phone_number_quality_updated, quality_event(phone, **overrides)) == []

    phone.refresh_from_db()
    assert phone.messaging_limit_tier == "TIER_1K"
    assert fake_graph.calls == []


def test_quality_update_requires_matching_waba_workspace(phone, other_workspace, fake_graph):
    event = quality_event(phone, workspace_id=other_workspace.pk)

    assert emit(phone_number_quality_updated, event) == []
    assert fake_graph.calls == []


# --- Account updates -----------------------------------------------------------------------------


@pytest.fixture
def waba(workspace):
    return WhatsAppBusinessAccountFactory(workspace=workspace)


def account_event(waba, event, **payload):
    return AccountUpdate(
        workspace_id=waba.workspace_id, waba_id=waba.waba_id, event=event, payload=payload
    )


@pytest.mark.parametrize(
    ("event", "payload", "status"),
    [
        ("DISABLED_UPDATE", {"ban_info": {"waba_ban_state": "DISABLE"}}, Status.DISABLED),
        (
            "DISABLED_UPDATE",
            {"ban_info": {"waba_ban_state": "SCHEDULE_FOR_DISABLE"}},
            Status.RESTRICTED,
        ),
        ("DISABLED_UPDATE", {}, Status.DISABLED),
        ("ACCOUNT_VIOLATION", {"violation_info": {"violation_type": "SCAM"}}, Status.RESTRICTED),
        (
            "ACCOUNT_RESTRICTION",
            {"restriction_info": [{"restriction_type": "RESTRICTED_ADD_PHONE_NUMBER_ACTION"}]},
            Status.RESTRICTED,
        ),
    ],
)
def test_account_update_maps_status(waba, event, payload, status):
    assert emit(account_updated, account_event(waba, event, **payload)) == []

    waba.refresh_from_db()
    assert waba.status == status
    assert event in waba.last_error


def test_account_violation_note_includes_type(waba):
    emit(
        account_updated,
        account_event(waba, "ACCOUNT_VIOLATION", violation_info={"violation_type": "SCAM"}),
    )

    waba.refresh_from_db()
    assert "SCAM" in waba.last_error


def test_partner_removed_clears_token_and_default(waba):
    phone = PhoneNumberFactory(waba=waba, is_default=True)

    emit(account_updated, account_event(waba, "PARTNER_REMOVED"))

    waba.refresh_from_db()
    phone.refresh_from_db()
    assert waba.status == Status.DISCONNECTED
    assert waba.access_token == ""
    assert "Reconnect required" in waba.last_error
    assert phone.is_default is False


def test_reinstate_restores_active(waba):
    emit(
        account_updated,
        account_event(waba, "DISABLED_UPDATE", ban_info={"waba_ban_state": "DISABLE"}),
    )
    emit(
        account_updated,
        account_event(waba, "DISABLED_UPDATE", value={"ban_info": {"waba_ban_state": "REINSTATE"}}),
    )

    waba.refresh_from_db()
    assert waba.status == Status.ACTIVE


def test_account_update_is_idempotent(waba):
    event = account_event(waba, "DISABLED_UPDATE", ban_info={"waba_ban_state": "DISABLE"})
    emit(account_updated, event)
    waba.refresh_from_db()
    first_update = waba.updated_at

    emit(account_updated, event)

    waba.refresh_from_db()
    assert waba.updated_at == first_update
    assert waba.status == Status.DISABLED


@pytest.mark.parametrize("event", ["VERIFIED_ACCOUNT", "BUSINESS_VERIFICATION_STATUS_UPDATE"])
def test_good_news_is_not_shown_as_a_problem(waba, event):
    before = waba.updated_at

    emit(account_updated, account_event(waba, event))

    waba.refresh_from_db()
    assert waba.status == Status.ACTIVE
    assert waba.last_error == ""
    assert waba.updated_at == before


def test_good_news_leaves_a_real_problem_alone(waba):
    emit(account_updated, account_event(waba, "ACCOUNT_VIOLATION"))

    emit(account_updated, account_event(waba, "VERIFIED_ACCOUNT"))

    waba.refresh_from_db()
    assert waba.status == Status.RESTRICTED
    assert "ACCOUNT_VIOLATION" in waba.last_error


def test_reinstate_clears_the_problem(waba):
    emit(
        account_updated,
        account_event(waba, "DISABLED_UPDATE", ban_info={"waba_ban_state": "DISABLE"}),
    )
    emit(
        account_updated,
        account_event(waba, "DISABLED_UPDATE", ban_info={"waba_ban_state": "REINSTATE"}),
    )

    waba.refresh_from_db()
    assert waba.status == Status.ACTIVE
    assert waba.last_error == ""


def test_lifted_restriction_clears_the_problem(waba):
    restriction = [{"restriction_type": "RESTRICTED_ADD_PHONE_NUMBER_ACTION"}]
    emit(account_updated, account_event(waba, "ACCOUNT_RESTRICTION", restriction_info=restriction))
    emit(account_updated, account_event(waba, "ACCOUNT_RESTRICTION", restriction_info=[]))

    waba.refresh_from_db()
    assert waba.status == Status.ACTIVE
    assert waba.last_error == ""


def test_recovery_keeps_a_setup_error(workspace):
    waba = WhatsAppBusinessAccountFactory(
        workspace=workspace,
        status=Status.DISABLED,
        onboarding_status=WhatsAppBusinessAccount.OnboardingStatus.FAILED,
        last_error="Two-step verification PIN incorrect.",
    )

    emit(
        account_updated,
        account_event(waba, "DISABLED_UPDATE", ban_info={"waba_ban_state": "REINSTATE"}),
    )

    waba.refresh_from_db()
    assert waba.status == Status.PENDING
    assert waba.last_error == "Two-step verification PIN incorrect."


def test_account_update_ignores_unknown_events_and_accounts(waba, other_workspace):
    emit(account_updated, account_event(waba, "SOMETHING_NEW"))
    emit(
        account_updated,
        AccountUpdate(
            workspace_id=other_workspace.pk, waba_id=waba.waba_id, event="PARTNER_REMOVED"
        ),
    )
    emit(
        account_updated,
        AccountUpdate(workspace_id=waba.workspace_id, waba_id="nope", event="PARTNER_REMOVED"),
    )

    waba.refresh_from_db()
    assert waba.status == Status.ACTIVE
    assert waba.last_error == ""
    assert waba.access_token


def test_disconnected_account_stays_disconnected(waba):
    WhatsAppBusinessAccount.objects.filter(pk=waba.pk).update(status=Status.DISCONNECTED)

    emit(
        account_updated,
        account_event(waba, "DISABLED_UPDATE", ban_info={"waba_ban_state": "REINSTATE"}),
    )

    waba.refresh_from_db()
    assert waba.status == Status.DISCONNECTED


def test_capability_update_reads_the_numbers_again(
    workspace, fake_graph, django_capture_on_commit_callbacks
):
    phone = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="777")
    fake_graph.add_phone_number(
        phone.waba.waba_id,
        phone.phone_number_id,
        whatsapp_business_manager_messaging_limit="TIER_10K",
    )
    event = capability_event(phone.waba, max_daily_conversations_per_business="UNLIMITED")

    with django_capture_on_commit_callbacks(execute=True):
        assert emit(business_capability_updated, event) == []

    phone.refresh_from_db()
    assert len(fake_graph.calls_to("get_phone_number")) == 1
    assert phone.messaging_limit_tier == "TIER_10K"  # Meta's answer to the re-sync wins


def test_capability_update_older_than_the_stored_tier_is_skipped(workspace):
    from datetime import timedelta

    from django.utils import timezone

    now = timezone.now()
    phone = PhoneNumberFactory(
        waba__workspace=workspace,
        messaging_limit_tier="TIER_10K",
        messaging_limit_updated_at=now,
    )
    stale = capability_event(
        phone.waba,
        max_daily_conversations_per_business="TIER_2K",
        occurred_at=now - timedelta(minutes=5),
    )
    fresh = capability_event(
        phone.waba,
        max_daily_conversations_per_business="TIER_100K",
        occurred_at=now + timedelta(seconds=1),
    )

    assert emit(business_capability_updated, stale) == []
    phone.refresh_from_db()
    assert phone.messaging_limit_tier == "TIER_10K"

    assert emit(business_capability_updated, fresh) == []
    phone.refresh_from_db()
    assert phone.messaging_limit_tier == "TIER_100K"
    assert phone.messaging_limit_updated_at == now + timedelta(seconds=1)
