"""The default plan catalogue (names, limits, features). Prices come from Razorpay plans
(``apps.billing.prices``); the marketing copy in ``frontend/src/config/site.ts`` must match.

The data migration ``0008_seller_marketer_complete_plans`` seeds the same values;
:func:`ensure_default_plans` re-creates missing rows (for example after a transactional test
flushed the table) without overwriting plans an admin has edited.
"""

TRIAL_PLAN_SLUG = "complete"
TRIAL_DAYS = 14

# Plans split by what the business does (docs/contracts/billing-razorpay.md, "Plan catalogue"):
# Seller = the WhatsApp store, Marketer = campaigns and automations, Complete = both. The inbox,
# templates, contacts and welcome/away rules are on every plan. Contacts are unlimited (None).
# Migration 0008 seeds the same values and retires the legacy starter/growth/pro rows; 0009 puts
# Marketer first in the card order.
COMMERCE_FEATURE = "commerce"
ANALYTICS_FEATURE = "analytics"
CAMPAIGNS_FEATURE = "campaigns"
# Chatbot flows: on Seller and Complete (and legacy Growth/Pro); migrations 0010 and 0011 add it.
CHATBOT_FLOWS_FEATURE = "chatbot_flows"
_MARKETING_FEATURES = [CAMPAIGNS_FEATURE, "scheduled_campaigns", "keyword_automations"]
LEGACY_PLAN_SLUGS = ("starter", "growth", "pro")

DEFAULT_PLANS: tuple[dict, ...] = (
    {
        "slug": "marketer",
        "name": "Marketer",
        "limits": {"whatsapp_numbers": 1, "members": 3, "contacts": None},
        "features": [*_MARKETING_FEATURES, ANALYTICS_FEATURE],
        "sort_order": 10,
    },
    {
        "slug": "seller",
        "name": "Seller",
        "limits": {"whatsapp_numbers": 1, "members": 3, "contacts": None},
        "features": [COMMERCE_FEATURE, ANALYTICS_FEATURE, CHATBOT_FLOWS_FEATURE],
        "sort_order": 20,
    },
    {
        "slug": "complete",
        "name": "Complete",
        "limits": {"whatsapp_numbers": 2, "members": 5, "contacts": None},
        "features": [
            COMMERCE_FEATURE,
            *_MARKETING_FEATURES,
            ANALYTICS_FEATURE,
            CHATBOT_FLOWS_FEATURE,
        ],
        "sort_order": 30,
    },
)


# The retired plans as migrations 0002-0004 and 0008 leave them: inactive, sorted after the
# current plans, with ``campaigns`` kept for their existing subscribers. Only
# :func:`ensure_default_plans` uses this, to restore rows a flushed table lost.
_LEGACY_FULL_FEATURES = [
    CAMPAIGNS_FEATURE,
    "scheduled_campaigns",
    "keyword_automations",
    "api_access",
    COMMERCE_FEATURE,
    ANALYTICS_FEATURE,
    CHATBOT_FLOWS_FEATURE,
]
LEGACY_PLANS: tuple[dict, ...] = (
    {
        "slug": "starter",
        "name": "Starter",
        "limits": {"whatsapp_numbers": 1, "members": 2, "contacts": 5000},
        "features": [CAMPAIGNS_FEATURE, COMMERCE_FEATURE],
        "sort_order": 100,
    },
    {
        "slug": "growth",
        "name": "Growth",
        "limits": {"whatsapp_numbers": 2, "members": 5, "contacts": 25000},
        "features": _LEGACY_FULL_FEATURES,
        "sort_order": 101,
    },
    {
        "slug": "pro",
        "name": "Pro",
        "limits": {"whatsapp_numbers": 5, "members": 15, "contacts": 100000},
        "features": _LEGACY_FULL_FEATURES,
        "sort_order": 102,
    },
)


def plan_fields(spec: dict, *, is_active: bool = True) -> dict:
    """Model field values for a ``DEFAULT_PLANS`` entry (no prices: those come from Razorpay)."""
    return {
        "name": spec["name"],
        "limits": dict(spec["limits"]),
        "features": list(spec["features"]),
        "is_active": is_active,
        "sort_order": spec["sort_order"],
    }


def ensure_default_plans() -> None:
    """Create the current plans and the retired ones when missing; existing rows are kept as
    they are (an admin may have edited them)."""
    from .models import Plan

    for spec in DEFAULT_PLANS:
        Plan.objects.get_or_create(slug=spec["slug"], defaults=plan_fields(spec))
    for spec in LEGACY_PLANS:
        Plan.objects.get_or_create(slug=spec["slug"], defaults=plan_fields(spec, is_active=False))
