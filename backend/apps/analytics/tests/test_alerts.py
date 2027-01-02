"""GET /api/v1/analytics/alerts/ and POST alerts/seen/ (``apps.analytics.alerts``)."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.analytics import alerts
from apps.analytics.models import AlertSeen
from apps.automations.factories import AutomationRuleFactory
from apps.billing import entitlements
from apps.campaigns import services as campaign_services
from apps.campaigns.factories import CampaignFactory, CampaignRecipientFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.catalog.factories import MetaCatalogFactory
from apps.catalog.models import MetaCatalog
from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate
from apps.payments.models import PaymentAccount
from apps.seller_alerts.factories import AlertMessageFactory, AlertRecipientFactory
from apps.seller_alerts.models import AlertMessage
from apps.whatsapp.factories import PhoneNumberFactory, WhatsAppBusinessAccountFactory
from apps.whatsapp.models import PhoneNumber, WhatsAppBusinessAccount
from common.roles import Role
from common.testing import make_api_client

from .helpers import backdate, url

pytestmark = pytest.mark.django_db

WabaStatus = WhatsAppBusinessAccount.Status


def now():
    return timezone.now()


def failed(phone, code, *, minutes_ago=10, **fields):
    """An outbound message from ``phone`` that Meta refused with ``code``."""
    conversation = ConversationFactory(workspace=phone.workspace, phone_number=phone)
    return MessageFactory(
        conversation=conversation,
        status="failed",
        error_code=code,
        wamid=None,
        failed_at=now() - timedelta(minutes=minutes_ago),
        **fields,
    )


def accepted(phone, *, minutes_ago=5, status="delivered", type="template", pricing="marketing"):
    """An outbound message from ``phone`` that Meta accepted (it has a wamid): by default a
    template Meta confirmed, with the pricing category its status webhook carries."""
    conversation = ConversationFactory(workspace=phone.workspace, phone_number=phone)
    return MessageFactory(
        conversation=conversation,
        status=status,
        type=type,
        pricing_category=pricing,
        sent_at=now() - timedelta(minutes=minutes_ago),
    )


def get_alerts(client) -> dict:
    response = client.get(url("alerts"))
    assert response.status_code == 200, response.content
    return response.json()


def kinds(body) -> list[str]:
    return [alert["kind"] for alert in body["alerts"]]


def only(body, kind) -> dict:
    matching = [alert for alert in body["alerts"] if alert["kind"] == kind]
    assert len(matching) == 1, body
    return matching[0]


@pytest.fixture
def phone(workspace):
    return PhoneNumberFactory(
        waba__workspace=workspace, waba__name="Sharma Sweets Demo", is_default=True
    )


@pytest.fixture
def client(auth_client):
    return auth_client()


# --- The payment rule (131042) ------------------------------------------------------------------


def test_payment_problem_shows_until_a_message_is_accepted_after_it(client, phone):
    failed(phone, "131042", minutes_ago=30)
    accepted(phone, minutes_ago=60)  # before the failure: doesn't clear it

    alert = only(get_alerts(client), "meta_payment")
    assert alert["level"] == "urgent"
    assert alert["area"] == "whatsapp"
    assert alert["code"] == "131042"
    assert alert["setup"] is False
    assert alert["subject"] == {
        "type": "waba",
        "id": str(phone.waba.pk),
        "name": "Sharma Sweets Demo",
    }
    assert alert["action_role"] == "admin"
    assert alert["key"] == f"meta_payment:{phone.waba.pk}"

    # A message Meta accepted afterwards, from any number of the same account, clears it.
    other_number = PhoneNumberFactory(waba=phone.waba)
    accepted(other_number, minutes_ago=1, status="sent")
    assert "meta_payment" not in kinds(get_alerts(client))

    # A newer failure brings it back.
    failed(phone, "131042", minutes_ago=0)
    assert "meta_payment" in kinds(get_alerts(client))


def test_payment_problem_is_per_account_with_two_accounts(client, workspace, phone):
    second = PhoneNumberFactory(waba__workspace=workspace, waba__name="Sharma Sweets Wholesale")
    failed(phone, "131042", minutes_ago=30)
    failed(second, "131042", minutes_ago=30)
    accepted(second, minutes_ago=1)  # only the second account is paying again

    body = get_alerts(client)

    assert body["whatsapp_account_count"] == 2
    alert = only(body, "meta_payment")
    assert alert["subject"]["id"] == str(phone.waba.pk)
    assert alert["subject"]["name"] == "Sharma Sweets Demo"

    failed(second, "131042", minutes_ago=0)
    names = {
        alert["subject"]["name"]
        for alert in get_alerts(client)["alerts"]
        if alert["kind"] == "meta_payment"
    }
    assert names == {"Sharma Sweets Demo", "Sharma Sweets Wholesale"}


def test_templates_in_flight_do_not_clear_a_payment_problem_reported_by_webhook(client, phone):
    # Meta reported 131042 in a status webhook while the campaign's next templates were only
    # accepted by the API (status sent, no webhook yet): the problem isn't shown to be fixed.
    failed(phone, "131042", minutes_ago=3)
    accepted(phone, minutes_ago=1, status="sent", pricing="")
    assert "meta_payment" in kinds(get_alerts(client))

    # Meta's own "sent" webhook (with the pricing category) confirms it.
    accepted(phone, minutes_ago=0, status="sent", pricing="marketing")
    assert "meta_payment" not in kinds(get_alerts(client))


def test_a_sent_template_without_a_failure_for_five_minutes_clears_it(client, phone):
    failed(phone, "131042", minutes_ago=20)
    accepted(phone, minutes_ago=10, status="sent", pricing="")

    assert "meta_payment" not in kinds(get_alerts(client))


def test_a_free_reply_does_not_clear_a_payment_problem(client, phone):
    failed(phone, "131042", minutes_ago=30)
    accepted(phone, minutes_ago=1, type="text", pricing="service")

    assert "meta_payment" in kinds(get_alerts(client))
    # Number-level problems still clear with any accepted message.
    failed(phone, "131048", minutes_ago=30)
    accepted(phone, minutes_ago=1, type="text", pricing="service")
    assert "number_limited" not in kinds(get_alerts(client))


def test_lost_access_from_before_a_reconnect_is_over(client, phone):
    failed(phone, "190", minutes_ago=30)
    WhatsAppBusinessAccount.objects.filter(pk=phone.waba.pk).update(
        subscribed_at=now() - timedelta(minutes=10)
    )
    assert "access_lost" not in kinds(get_alerts(client))

    failed(phone, "190", minutes_ago=1)  # after the reconnect
    assert "access_lost" in kinds(get_alerts(client))


def test_payment_issue_skips_disconnected_accounts_like_the_alerts(client, phone):
    failed(phone, "131042")
    assert alerts.payment_issue_active(phone.workspace) is True

    WhatsAppBusinessAccount.objects.filter(pk=phone.waba.pk).update(status=WabaStatus.DISCONNECTED)
    assert alerts.payment_issue_active(phone.workspace) is False
    assert "meta_payment" not in kinds(get_alerts(client))


def test_a_failure_outside_the_window_or_inbound_or_a_message_in_flight_is_no_alert(client, phone):
    old = failed(phone, "131042")
    backdate(old, now() - alerts.FAILURE_WINDOW - timedelta(days=1))
    # Queued or sending messages have no wamid yet: they neither raise nor clear anything.
    MessageFactory(
        conversation=ConversationFactory(workspace=phone.workspace, phone_number=phone),
        status="queued",
        wamid=None,
    )

    assert "meta_payment" not in kinds(get_alerts(client))


def test_single_failed_messages_are_not_alerts(client, phone):
    for code in ("131026", "131049", "131050", "130472", "131047", "130429"):
        failed(phone, code)

    assert kinds(get_alerts(client)) == []


def test_meta_spend_payment_issue_follows_the_same_rule(client, phone):
    failed(phone, "131042", minutes_ago=30)
    issue = client.get(url("meta-spend")).json()["payment_issue"]
    assert issue["active"] is True
    assert issue["failed_last_7_days"] == 1

    accepted(phone, minutes_ago=1)
    alerts_body = get_alerts(client)
    assert "meta_payment" not in kinds(alerts_body)
    assert alerts.payment_issue_active(phone.workspace) is False


# --- Other number- and account-level problems ----------------------------------------------------


def test_number_level_codes_clear_only_on_the_same_number(client, phone):
    failed(phone, "131048", minutes_ago=30)
    accepted(PhoneNumberFactory(waba=phone.waba), minutes_ago=1)  # another number of the account

    alert = only(get_alerts(client), "number_limited")
    assert alert["level"] == "attention"
    assert alert["subject"] == {
        "type": "phone_number",
        "id": str(phone.pk),
        "name": phone.display_phone_number,
    }

    accepted(phone, minutes_ago=1)
    assert "number_limited" not in kinds(get_alerts(client))


@pytest.mark.parametrize(
    ("code", "kind", "level"),
    [
        ("131031", "account_restricted", "urgent"),
        ("368", "account_restricted", "urgent"),
        ("131064", "template_category_limit", "attention"),
        ("133010", "number_not_registered", "urgent"),
        ("131045", "number_not_registered", "urgent"),
        ("131037", "display_name_not_approved", "urgent"),
        ("190", "access_lost", "urgent"),
    ],
)
def test_each_stopping_code_shows_and_clears(client, phone, code, kind, level):
    failed(phone, code, minutes_ago=30)

    alert = only(get_alerts(client), kind)
    assert alert["level"] == level
    assert alert["code"] == code

    accepted(phone, minutes_ago=1)
    assert kind not in kinds(get_alerts(client))


def test_access_lost_when_meta_no_longer_accepts_the_account(client, workspace, phone):
    WhatsAppBusinessAccount.objects.filter(pk=phone.waba.pk).update(
        status=WabaStatus.DISCONNECTED, last_error="Reconnect required", access_token=""
    )

    body = get_alerts(client)

    alert = only(body, "access_lost")
    assert alert["level"] == "urgent"
    assert alert["subject"]["id"] == str(phone.waba.pk)
    # Reconnecting is the step; no separate "connect a number" step.
    assert "whatsapp_not_connected" not in kinds(body)

    WhatsAppBusinessAccount.objects.filter(pk=phone.waba.pk).update(
        status=WabaStatus.ACTIVE, last_error="", access_token="EAAG-new"
    )
    assert "access_lost" not in kinds(get_alerts(client))


def test_an_account_the_seller_disconnected_is_a_setup_step_not_an_error(client, phone):
    WhatsAppBusinessAccount.objects.filter(pk=phone.waba.pk).update(
        status=WabaStatus.DISCONNECTED, last_error=""
    )
    failed(phone, "131042")  # its old failures don't count either

    body = get_alerts(client)

    assert kinds(body) == ["whatsapp_not_connected"]
    assert body["whatsapp_account_count"] == 0


def test_restricted_or_disabled_account(client, phone):
    for status in (WabaStatus.RESTRICTED, WabaStatus.DISABLED):
        WhatsAppBusinessAccount.objects.filter(pk=phone.waba.pk).update(status=status)
        alert = only(get_alerts(client), "account_restricted")
        assert alert["level"] == "urgent"

    WhatsAppBusinessAccount.objects.filter(pk=phone.waba.pk).update(status=WabaStatus.ACTIVE)
    assert kinds(get_alerts(client)) == []


def test_registration_failed_but_not_for_a_coexistence_number(client, phone):
    PhoneNumber.objects.filter(pk=phone.pk).update(
        registration_status=PhoneNumber.RegistrationStatus.FAILED
    )
    assert only(get_alerts(client), "number_not_registered")["level"] == "urgent"

    PhoneNumber.objects.filter(pk=phone.pk).update(is_coexistence=True)
    assert kinds(get_alerts(client)) == []

    PhoneNumber.objects.filter(pk=phone.pk).update(
        is_coexistence=False, registration_status=PhoneNumber.RegistrationStatus.REGISTERED
    )
    assert kinds(get_alerts(client)) == []


def test_setup_failed(client, phone):
    WhatsAppBusinessAccount.objects.filter(pk=phone.waba.pk).update(
        onboarding_status=WhatsAppBusinessAccount.OnboardingStatus.FAILED
    )
    assert only(get_alerts(client), "whatsapp_setup_failed")["level"] == "urgent"


@pytest.mark.parametrize(
    ("fields", "kind", "level"),
    [
        ({"quality_rating": "RED"}, "quality_low", "attention"),
        ({"meta_status": "FLAGGED"}, "quality_low", "attention"),
        ({"quality_rating": "YELLOW"}, "quality_medium", "info"),
        ({"name_status": "DECLINED"}, "display_name_declined", "attention"),
    ],
)
def test_stored_number_states(client, phone, fields, kind, level):
    PhoneNumber.objects.filter(pk=phone.pk).update(**fields)
    assert only(get_alerts(client), kind)["level"] == level

    PhoneNumber.objects.filter(pk=phone.pk).update(
        quality_rating="GREEN", meta_status="CONNECTED", name_status="APPROVED"
    )
    assert kinds(get_alerts(client)) == []


def test_no_number_is_a_setup_step(client, workspace):
    body = get_alerts(client)

    alert = only(body, "whatsapp_not_connected")
    assert alert["level"] == "info"
    assert alert["setup"] is True
    assert alert["subject"] is None
    assert body["whatsapp_account_count"] == 0

    PhoneNumberFactory(waba__workspace=workspace)
    assert kinds(get_alerts(client)) == []


# --- Campaigns -----------------------------------------------------------------------------------


def campaign(phone, **fields):
    if "template" not in fields:
        fields["template__waba"] = phone.waba
    return CampaignFactory(phone_number=phone, **fields)


def fail_recipients(campaign, code, count, *, minutes_ago=5):
    for _ in range(count):
        CampaignRecipientFactory(
            campaign=campaign,
            status=CampaignRecipient.Status.FAILED,
            error_code=code,
            failed_at=now() - timedelta(minutes=minutes_ago),
        )


def test_campaign_paused_by_a_problem(client, phone):
    paused = campaign(
        phone,
        name="Winter sale",
        status=Campaign.Status.PAUSED,
        paused_at=now(),
        last_error="Meta limited sending from this number (error 131048).",
        last_error_code="131048",
    )
    campaign(phone, status=Campaign.Status.PAUSED, paused_at=now())  # paused by hand: no alert

    alert = only(get_alerts(client), "campaign_paused")
    assert alert["level"] == "urgent"
    assert alert["area"] == "campaigns"
    assert alert["code"] == "131048"
    assert alert["subject"] == {"type": "campaign", "id": str(paused.pk), "name": "Winter sale"}

    Campaign.objects.filter(pk=paused.pk).update(status=Campaign.Status.RUNNING, last_error="")
    assert "campaign_paused" not in kinds(get_alerts(client))


@pytest.mark.parametrize("note_code", ["131049", "131048"])
def test_a_members_pause_after_a_note_is_not_a_problem(client, phone, note_code):
    # A note on a campaign that kept sending: Meta's per-user marketing limit, or a restriction's
    # note on a campaign with nothing left to send.
    note = (
        campaign_services.MARKETING_LIMIT_MESSAGE
        if note_code == "131049"
        else campaign_services.RESTRICTION_PAUSES[note_code].note
    )
    running = campaign(
        phone, status=Campaign.Status.RUNNING, last_error=note, last_error_code=note_code
    )

    campaign_services.pause(running)

    running.refresh_from_db()
    assert running.status == Campaign.Status.PAUSED
    assert running.last_error == note  # kept by the manual pause
    assert "campaign_paused" not in kinds(get_alerts(client))


def test_an_automatic_pause_is_a_problem(client, phone):
    running = campaign(phone, status=Campaign.Status.RUNNING)
    rule = campaign_services.RESTRICTION_PAUSES["131048"]

    campaign_services.set_paused(running, rule.pause_reason, code="131048")

    assert only(get_alerts(client), "campaign_paused")["code"] == "131048"


def test_a_paused_campaign_names_its_reason(client, phone):
    # UpChatz's own pause, with a fixed text and no Meta code: its UpChatz code names it.
    campaign(
        phone,
        status=Campaign.Status.PAUSED,
        paused_at=now(),
        last_error=campaign_services.BLOCKING_ERROR_MESSAGES["template_not_approved"],
    )

    assert only(get_alerts(client), "campaign_paused")["code"] == "template_not_approved"


def test_a_paused_campaign_without_a_known_reason_keeps_the_generic_wording(client, phone):
    campaign(
        phone,
        status=Campaign.Status.PAUSED,
        paused_at=now(),
        last_error="Paused automatically because the quality rating Meta reports dropped to Low.",
    )

    assert only(get_alerts(client), "campaign_paused")["code"] == ""


def test_campaigns_paused_by_an_account_problem_fold_into_its_alert(client, workspace, phone):
    failed(phone, "131042", minutes_ago=30)
    rule = campaign_services.RESTRICTION_PAUSES["131042"]
    first = campaign(phone, name="Pongal wishes", status=Campaign.Status.RUNNING)
    second = campaign(phone, name="Republic Day offer", status=Campaign.Status.RUNNING)
    for paused in (first, second):
        campaign_services.set_paused(paused, rule.pause_reason, code="131042")
    # On another account without a payment alert: it stays an alert of its own.
    other = campaign(PhoneNumberFactory(waba__workspace=workspace), status=Campaign.Status.RUNNING)
    campaign_services.set_paused(other, rule.pause_reason, code="131042")

    body = get_alerts(client)

    payment = only(body, "meta_payment")
    assert {item["name"] for item in payment["campaigns"]} == {
        "Pongal wishes",
        "Republic Day offer",
    }
    assert all(item["type"] == "campaign" for item in payment["campaigns"])
    paused = only(body, "campaign_paused")
    assert paused["subject"]["id"] == str(other.pk)
    assert paused["code"] == "131042"
    assert paused["campaigns"] == []
    assert body["alerts"][0]["kind"] == "meta_payment"  # the account problem first


def test_speed_limit_only_for_failures_of_the_last_hour(client, phone):
    paused = campaign(phone, status=Campaign.Status.PAUSED, failed_count=5)
    fail_recipients(paused, "130429", 3, minutes_ago=90)
    assert "campaign_speed_limit" not in kinds(get_alerts(client))

    fail_recipients(paused, "130429", 2, minutes_ago=10)
    assert only(get_alerts(client), "campaign_speed_limit")["count"] == 2


def test_speed_limit_only_while_a_campaign_is_running_or_paused(client, phone):
    running = campaign(phone, status=Campaign.Status.RUNNING, failed_count=3)
    fail_recipients(running, "130429", 3)

    alert = only(get_alerts(client), "campaign_speed_limit")
    assert alert["level"] == "attention"
    assert alert["code"] == "130429"
    assert alert["count"] == 3

    Campaign.objects.filter(pk=running.pk).update(
        status=Campaign.Status.COMPLETED, completed_at=now()
    )
    assert "campaign_speed_limit" not in kinds(get_alerts(client))


def finished(phone, *, failed=10, total=40, skipped=0, days_ago=1, **fields):
    done = campaign(
        phone,
        status=Campaign.Status.COMPLETED,
        completed_at=now() - timedelta(days=days_ago),
        total_count=total,
        skipped_count=skipped,
        failed_count=failed,
        **fields,
    )
    fail_recipients(done, "130429", failed - 1)
    fail_recipients(done, "131042", 1)
    return done


def test_finished_campaign_with_many_failures_until_its_page_is_opened(
    client, auth_client, user, workspace, phone
):
    done = finished(phone, failed=10, total=40, name="New year wishes")  # 25 % failed
    finished(phone, failed=9, total=20)  # fewer than 10 failures
    finished(phone, failed=10, total=60)  # under 20 % of those tried
    finished(phone, failed=30, total=40, days_ago=20)  # finished too long ago

    alert = only(get_alerts(client), "campaign_failures")
    assert alert["level"] == "attention"
    assert alert["count"] == 10
    assert alert["code"] == "130429"  # the most common reason
    assert alert["seen_key"] == f"campaign_failures:{done.pk}"
    assert alert["action_role"] == "viewer"

    response = client.post(url("alerts/seen"), {"key": alert["seen_key"]}, format="json")
    assert response.status_code == 204
    # Twice is fine.
    assert (
        client.post(url("alerts/seen"), {"key": alert["seen_key"]}, format="json").status_code
        == 204
    )
    assert AlertSeen.objects.filter(workspace=workspace, user=user).count() == 1
    assert "campaign_failures" not in kinds(get_alerts(client))
    # Only for the member who opened it.
    assert "campaign_failures" in kinds(get_alerts(auth_client(Role.VIEWER)))


def test_skipped_recipients_do_not_count_towards_the_share(client, phone):
    finished(phone, failed=10, total=100, skipped=60)  # 10 of 40 tried

    assert "campaign_failures" in kinds(get_alerts(client))


def test_campaign_alerts_need_the_campaigns_feature(client, phone, monkeypatch):
    campaign(phone, status=Campaign.Status.PAUSED, paused_at=now(), last_error="Paused.")
    finished(phone)
    real = entitlements.has_feature
    monkeypatch.setattr(
        entitlements,
        "has_feature",
        lambda ws, feature: False if feature == entitlements.CAMPAIGNS else real(ws, feature),
    )

    assert kinds(get_alerts(client)) == []


def test_seen_needs_a_campaign_of_this_workspace(client, phone, other_workspace):
    theirs = finished(PhoneNumberFactory(waba__workspace=other_workspace))
    for key in (
        f"campaign_failures:{theirs.pk}",
        "campaign_failures:6b0e2c4a-8d1f-4e3b-9a5c-000000000000",
    ):
        response = client.post(url("alerts/seen"), {"key": key}, format="json")
        assert response.status_code == 400, key
    assert not AlertSeen.objects.exists()


def test_the_workspace_part_is_cached_and_seen_stays_per_member(
    client, auth_client, phone, settings
):
    settings.ANALYTICS_ALERTS_CACHE_SECONDS = 30
    done = finished(phone)
    assert "campaign_failures" in kinds(get_alerts(client))

    PhoneNumber.objects.filter(pk=phone.pk).update(quality_rating="RED")
    assert "quality_low" not in kinds(get_alerts(client))  # served from the cache

    client.post(url("alerts/seen"), {"key": f"campaign_failures:{done.pk}"}, format="json")
    assert "campaign_failures" not in kinds(get_alerts(client))  # seen is read every time
    assert "campaign_failures" in kinds(get_alerts(auth_client(Role.VIEWER)))


def test_seen_needs_a_known_key(client):
    for key in ("", "meta_payment:abc", "campaign_failures:", "campaign_failures:x y", "x" * 200):
        response = client.post(url("alerts/seen"), {"key": key}, format="json")
        assert response.status_code == 400, key
    assert not AlertSeen.objects.exists()


# --- Order, roles, isolation, queries ------------------------------------------------------------


def test_most_urgent_first(client, phone):
    PhoneNumber.objects.filter(pk=phone.pk).update(quality_rating="YELLOW")
    failed(phone, "131048", minutes_ago=30)
    failed(phone, "131042", minutes_ago=30)
    campaign(phone, status=Campaign.Status.PAUSED, paused_at=now(), last_error="Paused.")

    assert kinds(get_alerts(client)) == [
        "meta_payment",
        "campaign_paused",
        "number_limited",
        "quality_medium",
    ]


@pytest.mark.parametrize("role", [Role.VIEWER, Role.AGENT, Role.ADMIN, Role.OWNER])
def test_every_member_can_read_and_mark_seen(auth_client, phone, role):
    done = finished(phone)
    client = auth_client(role)

    body = get_alerts(client)
    assert "campaign_failures" in kinds(body)
    response = client.post(
        url("alerts/seen"), {"key": f"campaign_failures:{done.pk}"}, format="json"
    )
    assert response.status_code == 204


def test_non_members_get_404(other_workspace, workspace):
    stranger = other_workspace.memberships.get().user
    client = make_api_client(stranger, workspace)

    assert client.get(url("alerts")).status_code == 404
    assert client.post(url("alerts/seen"), {"key": "campaign_failures:1"}).status_code == 404


def test_tenant_isolation(client, workspace, phone, other_workspace):
    theirs = PhoneNumberFactory(waba__workspace=other_workspace)
    failed(theirs, "131042")
    PhoneNumber.objects.filter(pk=theirs.pk).update(quality_rating="RED")
    campaign(theirs, status=Campaign.Status.PAUSED, paused_at=now(), last_error="Paused.")
    finished(theirs)
    WhatsAppBusinessAccountFactory(
        workspace=other_workspace, status=WabaStatus.DISCONNECTED, last_error="Reconnect required"
    )

    body = get_alerts(client)

    assert body["alerts"] == []
    assert body["whatsapp_account_count"] == 1
    # And the other way round: ours don't show there.
    failed(phone, "131048")
    theirs_body = get_alerts(
        make_api_client(other_workspace.memberships.get().user, other_workspace)
    )
    assert "number_limited" not in kinds(theirs_body)
    assert str(phone.pk) not in str(theirs_body)


def build(workspace, size: int) -> None:
    """``size`` accounts, each with two numbers and every kind of alert."""
    for index in range(size):
        number = PhoneNumberFactory(waba__workspace=workspace, quality_rating="RED")
        PhoneNumberFactory(
            waba=number.waba, registration_status=PhoneNumber.RegistrationStatus.FAILED
        )
        for code in ("131042", "131048", "131064", "133010"):
            failed(number, code, minutes_ago=30)
        accepted(number, minutes_ago=60)
        campaign(number, status=Campaign.Status.PAUSED, paused_at=now(), last_error="Paused.")
        running = campaign(number, status=Campaign.Status.RUNNING, failed_count=2)
        fail_recipients(running, "130429", 2)
        finished(number, name=f"Finished {index}")
        paused = MessageTemplateFactory(waba=number.waba, status=MessageTemplate.Status.PAUSED)
        campaign(number, template=paused, status=Campaign.Status.SCHEDULED)
        AutomationRuleFactory(
            workspace=workspace,
            actions=[{"type": "send_template", "config": {"template_id": str(paused.pk)}}],
        )
        MessageTemplateFactory(waba=number.waba, status=MessageTemplate.Status.REJECTED)
        MetaCatalogFactory(waba=number.waba, status=MetaCatalog.Status.ERROR)
        recipient = AlertRecipientFactory(workspace=workspace)
        for code in ("network_unknown", "131026"):
            AlertMessageFactory(
                recipient=recipient, status=AlertMessage.Status.FAILED, error_code=code, wamid=None
            )
    PaymentAccount.objects.get_or_create(
        workspace=workspace, defaults={"status": PaymentAccount.Status.INVALID}
    )


# User, membership and workspace lookups, then: failed messages, accepted messages, accounts,
# numbers, the plan, active campaigns, finished campaigns, their failed recipients, problem
# templates, the campaigns, rules and flows using them, the subscription, the failed order alerts
# and the newest of them, the payment account, Meta catalogs and seen keys.
MAX_QUERIES = 24


def test_query_count_is_bounded(client, workspace, django_assert_max_num_queries):
    build(workspace, 1)
    # The first request of a workspace creates its subscription row (billing.get_subscription):
    # a one-time cost, so it is left out of the comparison. The cache is off (conftest).
    get_alerts(client)
    with CaptureQueriesContext(connection) as small:
        small_body = get_alerts(client)
    build(workspace, 4)
    with django_assert_max_num_queries(MAX_QUERIES):
        body = get_alerts(client)

    assert len(body["alerts"]) > len(small_body["alerts"])
    with CaptureQueriesContext(connection) as large:
        get_alerts(client)
    assert len(large.captured_queries) == len(small.captured_queries)
