from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.factories import UserFactory
from apps.contacts.factories import ContactFactory
from apps.inbox.factories import ConversationFactory, MessageFactory
from apps.inbox.models import Message
from apps.whatsapp import usage
from apps.whatsapp.factories import PhoneNumberFactory
from apps.whatsapp.models import PhoneNumber, WhatsAppBusinessAccount
from common.roles import Role
from common.testing import make_api_client

pytestmark = pytest.mark.django_db

URL = reverse("whatsapp:messaging-limits")


@pytest.fixture
def phone(workspace):
    return PhoneNumberFactory(
        waba__workspace=workspace,
        waba__business_id="777",
        messaging_limit_tier="TIER_250",
        is_default=True,
    )


def conversation_for(phone, contact=None):
    contact = contact or ContactFactory(workspace=phone.workspace)
    return ConversationFactory(workspace=phone.workspace, contact=contact, phone_number=phone)


def template_sent(conversation, *, hours_ago, now=None, **fields):
    sent_at = (now or timezone.now()) - timedelta(hours=hours_ago)
    values = {"type": Message.Type.TEMPLATE, "source": Message.Source.CAMPAIGN, **fields}
    return MessageFactory(conversation=conversation, sent_at=sent_at, **values)


def inbound(conversation, *, hours_ago, now=None):
    message = MessageFactory(conversation=conversation, inbound=True)
    at = (now or timezone.now()) - timedelta(hours=hours_ago)
    Message.objects.filter(pk=message.pk).update(created_at=at, sent_at=at)
    return message


def report(workspace, now=None):
    return usage.build_report(workspace, now=now or timezone.now())


def only_portfolio(workspace, now=None):
    [portfolio] = report(workspace, now)["portfolios"]
    return portfolio


# --- The endpoint ------------------------------------------------------------------------------


def test_no_connected_number_returns_an_empty_list(auth_client):
    response = auth_client(Role.VIEWER).get(URL)

    assert response.status_code == 200
    assert response.json()["portfolios"] == []


def test_viewer_reads_the_estimate(auth_client, phone):
    template_sent(conversation_for(phone), hours_ago=2)

    response = auth_client(Role.VIEWER).get(URL)

    assert response.status_code == 200
    [portfolio] = response.json()["portfolios"]
    assert portfolio["key"] == "777"
    assert portfolio["business_id"] == "777"
    assert portfolio["limit_tier"] == "TIER_250"
    assert portfolio["limit"] == 250
    assert portfolio["limit_state"] == "known"
    assert (portfolio["used"], portfolio["remaining"], portfolio["level"]) == (1, 249, "ok")
    assert portfolio["next_frees_up_at"] is not None
    assert sum(bucket["count"] for bucket in portfolio["frees_up"]) == 1
    assert portfolio["numbers"] == [
        {
            "id": str(phone.pk),
            "display_phone_number": phone.display_phone_number,
            "verified_name": phone.verified_name,
        }
    ]


def test_non_members_get_404(phone):
    stranger = make_api_client(UserFactory(), phone.workspace)

    assert stranger.get(URL).status_code == 404


def test_anonymous_requests_are_refused(api_client):
    assert api_client.get(URL).status_code == 401


def test_answer_is_cached_for_a_minute(auth_client, phone):
    client = auth_client(Role.VIEWER)
    assert client.get(URL).json()["portfolios"][0]["used"] == 0

    template_sent(conversation_for(phone), hours_ago=1)

    assert client.get(URL).json()["portfolios"][0]["used"] == 0
    usage.forget(phone.workspace_id)
    assert client.get(URL).json()["portfolios"][0]["used"] == 1


# --- What counts as used -----------------------------------------------------------------------


def test_counts_each_customer_once(phone):
    conversation = conversation_for(phone)
    template_sent(conversation, hours_ago=5)
    template_sent(conversation, hours_ago=1)
    template_sent(conversation_for(phone), hours_ago=3)

    assert only_portfolio(phone.workspace)["used"] == 2


@pytest.mark.parametrize(
    "fields",
    [
        {"type": Message.Type.TEXT},
        {"status": Message.Status.FAILED},
        {"wamid": None, "status": Message.Status.QUEUED},
        {"direction": Message.Direction.INBOUND, "status": Message.Status.RECEIVED},
    ],
)
def test_ignores_messages_that_do_not_use_the_limit(phone, fields):
    template_sent(conversation_for(phone), hours_ago=1, **fields)

    assert only_portfolio(phone.workspace)["used"] == 0


def test_counts_delivered_and_read_templates(phone):
    template_sent(conversation_for(phone), hours_ago=1, status=Message.Status.DELIVERED)
    template_sent(conversation_for(phone), hours_ago=1, status=Message.Status.READ)

    assert only_portfolio(phone.workspace)["used"] == 2


def test_only_the_last_24_hours_count(phone):
    template_sent(conversation_for(phone), hours_ago=25)
    template_sent(conversation_for(phone), hours_ago=23)

    assert only_portfolio(phone.workspace)["used"] == 1


def test_a_reply_window_means_the_send_does_not_count(phone):
    now = timezone.now()
    open_window = conversation_for(phone)
    inbound(open_window, hours_ago=3, now=now)
    template_sent(open_window, hours_ago=2, now=now)
    old_reply = conversation_for(phone)
    inbound(old_reply, hours_ago=30, now=now)
    template_sent(old_reply, hours_ago=2, now=now)
    reply_after = conversation_for(phone)
    template_sent(reply_after, hours_ago=2, now=now)
    inbound(reply_after, hours_ago=1, now=now)

    assert only_portfolio(phone.workspace, now)["used"] == 2


def test_levels(workspace):
    phone = PhoneNumberFactory(waba__workspace=workspace, messaging_limit_tier="TIER_5")
    for _ in range(3):
        template_sent(conversation_for(phone), hours_ago=1)
    assert only_portfolio(workspace)["level"] == "ok"

    template_sent(conversation_for(phone), hours_ago=1)  # 4 of 5 = 80%
    portfolio = only_portfolio(workspace)
    assert (portfolio["level"], portfolio["remaining"]) == ("nearly_used", 1)

    template_sent(conversation_for(phone), hours_ago=1)
    template_sent(conversation_for(phone), hours_ago=1)
    portfolio = only_portfolio(workspace)
    assert (portfolio["used"], portfolio["remaining"], portfolio["level"]) == (6, 0, "used_up")


def test_unlimited(workspace):
    phone = PhoneNumberFactory(waba__workspace=workspace, messaging_limit_tier="TIER_UNLIMITED")
    template_sent(conversation_for(phone), hours_ago=1)

    portfolio = only_portfolio(workspace)
    assert portfolio["limit_state"] == "unlimited"
    assert (portfolio["limit"], portfolio["remaining"], portfolio["level"]) == (
        None,
        None,
        "unlimited",
    )
    assert portfolio["used"] == 1


@pytest.mark.parametrize("tier", ["", "TIER_NOT_SET", "SOMETHING"])
def test_unknown_limit(workspace, tier):
    PhoneNumberFactory(waba__workspace=workspace, messaging_limit_tier=tier)

    portfolio = only_portfolio(workspace)
    assert portfolio["limit_state"] == "unknown"
    assert (portfolio["limit_tier"], portfolio["limit"], portfolio["remaining"]) == (
        None,
        None,
        None,
    )
    assert portfolio["level"] == "unknown"


def test_the_most_recently_read_tier_wins(workspace):
    now = timezone.now()
    PhoneNumberFactory(
        waba__workspace=workspace,
        waba__business_id="777",
        messaging_limit_tier="TIER_250",
        messaging_limit_updated_at=now - timedelta(days=3),
    )
    PhoneNumberFactory(
        waba__workspace=workspace,
        waba__business_id="777",
        messaging_limit_tier="TIER_2K",
        messaging_limit_updated_at=now - timedelta(hours=1),
    )

    portfolio = only_portfolio(workspace, now)
    assert (portfolio["limit"], portfolio["limit_synced_at"]) == (2000, now - timedelta(hours=1))


# --- Portfolios --------------------------------------------------------------------------------


def test_numbers_of_one_portfolio_share_the_count(workspace, phone):
    second = PhoneNumberFactory(
        waba__workspace=workspace, waba__business_id="777", messaging_limit_tier="TIER_250"
    )
    contact = ContactFactory(workspace=workspace)
    template_sent(conversation_for(phone, contact), hours_ago=2)
    template_sent(conversation_for(second, contact), hours_ago=1)  # same customer: counted once
    template_sent(conversation_for(second), hours_ago=1)

    portfolio = only_portfolio(workspace)
    assert portfolio["used"] == 2
    assert {n["id"] for n in portfolio["numbers"]} == {phone.pk, second.pk}


def test_an_account_without_a_portfolio_id_stands_alone(workspace, phone):
    alone = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="")
    template_sent(conversation_for(alone), hours_ago=1)

    portfolios = {p["key"]: p for p in report(workspace)["portfolios"]}
    assert set(portfolios) == {"777", f"waba:{alone.waba_id}"}
    assert portfolios[f"waba:{alone.waba_id}"]["business_id"] is None
    assert portfolios[f"waba:{alone.waba_id}"]["used"] == 1
    assert portfolios["777"]["used"] == 0


def test_disconnected_accounts_and_deregistered_numbers_are_not_listed(workspace, phone):
    PhoneNumberFactory(
        waba__workspace=workspace, waba__status=WhatsAppBusinessAccount.Status.DISCONNECTED
    )
    gone = PhoneNumberFactory(
        waba=phone.waba, registration_status=PhoneNumber.RegistrationStatus.DEREGISTERED
    )
    template_sent(conversation_for(gone), hours_ago=1)  # still counts for the portfolio

    portfolio = only_portfolio(workspace)
    assert [n["id"] for n in portfolio["numbers"]] == [phone.pk]
    assert portfolio["used"] == 1


def test_only_disconnected_numbers_means_an_empty_list(workspace):
    PhoneNumberFactory(
        waba__workspace=workspace, waba__status=WhatsAppBusinessAccount.Status.DISCONNECTED
    )

    assert report(workspace)["portfolios"] == []


# --- Tenant isolation --------------------------------------------------------------------------


def test_another_workspace_on_the_same_portfolio_is_neither_counted_nor_revealed(
    auth_client, workspace, other_workspace, phone
):
    theirs = PhoneNumberFactory(
        waba__workspace=other_workspace, waba__business_id="777", messaging_limit_tier="TIER_250"
    )
    for _ in range(3):
        template_sent(conversation_for(theirs), hours_ago=1)
    template_sent(conversation_for(phone), hours_ago=1)

    response = auth_client(Role.VIEWER).get(URL)

    [portfolio] = response.json()["portfolios"]
    assert portfolio["used"] == 1
    assert [n["id"] for n in portfolio["numbers"]] == [str(phone.pk)]
    body = response.content.decode()
    assert str(theirs.pk) not in body
    assert theirs.display_phone_number not in body
    assert str(other_workspace.pk) not in body


# --- When room comes back ----------------------------------------------------------------------


def test_room_comes_back_24_hours_after_each_customers_latest_message(phone):
    now = timezone.now()
    early = conversation_for(phone)
    template_sent(early, hours_ago=23.5, now=now)
    later = conversation_for(phone)
    template_sent(later, hours_ago=23.8, now=now)
    template_sent(later, hours_ago=2, now=now)  # this customer's latest send counts

    portfolio = only_portfolio(phone.workspace, now)
    assert portfolio["next_frees_up_at"] == now + timedelta(minutes=30)
    assert portfolio["frees_up"] == [
        {"until": now + timedelta(hours=1), "count": 1},
        {"until": now + timedelta(hours=23), "count": 1},
    ]


def test_nothing_sent_means_nothing_frees_up(phone):
    portfolio = only_portfolio(phone.workspace)

    assert (portfolio["used"], portfolio["next_frees_up_at"], portfolio["frees_up"]) == (
        0,
        None,
        [],
    )


# --- Query count -------------------------------------------------------------------------------


@pytest.mark.parametrize("size", [2, 12])
def test_query_count_does_not_grow_with_messages(
    workspace, phone, django_assert_max_num_queries, size
):
    other = PhoneNumberFactory(waba__workspace=workspace, waba__business_id="")
    for index in range(size):
        conversation = conversation_for(phone if index % 2 else other)
        # A reply long before: more than 24 hours before every send, so it never opens a window.
        inbound(conversation, hours_ago=50)
        template_sent(conversation, hours_ago=index % 20 + 1)

    # One for the numbers, one aggregate per portfolio.
    with django_assert_max_num_queries(3):
        result = report(workspace)

    assert sum(p["used"] for p in result["portfolios"]) == size
