import pytest

from apps.whatsapp import limits
from apps.whatsapp.factories import PhoneNumberFactory
from apps.whatsapp.services import apply_phone_data, sync_phone_number

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("raw", "tier"),
    [
        ("TIER_250", "TIER_250"),
        (" tier_2k ", "TIER_2K"),
        ("TIER_UNLIMITED", "TIER_UNLIMITED"),
        ("TIER_NOT_SET", ""),
        ("", ""),
        (None, ""),
        (250, ""),
        ("TIER-250", ""),
        ("TIER_" + "9" * 40, ""),
        ("<script>", ""),
    ],
)
def test_normalise_tier(raw, tier):
    assert limits.normalise_tier(raw) == tier


@pytest.mark.parametrize(
    ("raw", "tier"),
    [
        (250, "TIER_250"),
        (1000, "TIER_1K"),
        (2000, "TIER_2K"),
        (100000, "TIER_100K"),
        (-1, "TIER_UNLIMITED"),
        ("-1", "TIER_UNLIMITED"),
        ("10000", "TIER_10K"),
        ("TIER_10K", "TIER_10K"),
        (0, ""),
        (-5, ""),
        (True, ""),
        (None, ""),
        ("TIER_NOT_SET", ""),
        ("UNLIMITED", "TIER_UNLIMITED"),
        (" unlimited ", "TIER_UNLIMITED"),
    ],
)
def test_tier_from_limit_value(raw, tier):
    assert limits.tier_from_limit_value(raw) == tier


@pytest.mark.parametrize(
    ("tier", "state"),
    [
        ("TIER_250", ("known", 250)),
        ("TIER_2K", ("known", 2000)),
        ("TIER_100K", ("known", 100000)),
        ("TIER_UNLIMITED", ("unlimited", None)),
        ("TIER_NOT_SET", ("unknown", None)),
        ("", ("unknown", None)),
        ("TIER_SOMETHING", ("unknown", None)),
    ],
)
def test_tier_state(tier, state):
    assert limits.tier_state(tier) == state


@pytest.mark.parametrize(
    ("data", "tier"),
    [
        (
            {
                "whatsapp_business_manager_messaging_limit": "TIER_10K",
                "messaging_limit_tier": "TIER_1K",
            },
            "TIER_10K",
        ),
        ({"messaging_limit_tier": "TIER_2K"}, "TIER_2K"),
        (
            {
                "whatsapp_business_manager_messaging_limit": "TIER_NOT_SET",
                "messaging_limit_tier": "TIER_250",
            },
            "TIER_250",
        ),
        ({"whatsapp_business_manager_messaging_limit": "TIER_NOT_SET"}, ""),
        ({"whatsapp_business_manager_messaging_limit": {"odd": "shape"}}, ""),
    ],
)
def test_apply_phone_data_prefers_the_portfolio_limit(workspace, data, tier):
    phone = PhoneNumberFactory(waba__workspace=workspace, messaging_limit_tier="TIER_50")

    apply_phone_data(phone, data)

    assert phone.messaging_limit_tier == tier
    assert phone.messaging_limit_updated_at is not None


def test_apply_phone_data_without_limit_fields_keeps_the_tier(workspace):
    phone = PhoneNumberFactory(waba__workspace=workspace, messaging_limit_tier="TIER_2K")

    apply_phone_data(phone, {"verified_name": "Shop"})

    assert phone.messaging_limit_tier == "TIER_2K"
    assert phone.messaging_limit_updated_at is None


def test_sync_reads_the_portfolio_limit(workspace, fake_graph):
    phone = PhoneNumberFactory(waba__workspace=workspace, messaging_limit_tier="TIER_1K")
    fake_graph.add_phone_number(
        phone.waba.waba_id,
        phone.phone_number_id,
        messaging_limit_tier="TIER_1K",
        whatsapp_business_manager_messaging_limit="TIER_10K",
    )

    sync_phone_number(phone)

    phone.refresh_from_db()
    assert phone.messaging_limit_tier == "TIER_10K"
    assert phone.messaging_limit_updated_at is not None
