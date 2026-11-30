"""Add the Seller / Marketer / Complete catalogue and retire Starter, Growth and Pro (2026-11-30).

A frozen copy of ``apps.billing.plans.DEFAULT_PLANS`` so later catalogue edits don't rewrite
history. Prices come from Razorpay plans, set in admin. The legacy plans stay (inactive), so
existing subscriptions and trials keep them; they leave the public list and checkout. They gain
the new ``campaigns`` feature, because every plan could send campaigns before it existed.
"""

from django.db import migrations

LEGACY_SLUGS = ("starter", "growth", "pro")
CAMPAIGNS = "campaigns"

_MARKETING = ["campaigns", "scheduled_campaigns", "keyword_automations"]

PLANS = {
    "seller": {
        "name": "Seller",
        "limits": {"whatsapp_numbers": 1, "members": 3, "contacts": None},
        "features": ["commerce", "analytics"],
        "sort_order": 10,
    },
    "marketer": {
        "name": "Marketer",
        "limits": {"whatsapp_numbers": 1, "members": 3, "contacts": None},
        "features": [*_MARKETING, "analytics"],
        "sort_order": 20,
    },
    "complete": {
        "name": "Complete",
        "limits": {"whatsapp_numbers": 2, "members": 5, "contacts": None},
        "features": ["commerce", *_MARKETING, "analytics"],
        "sort_order": 30,
    },
}

# Old sort orders, restored on reverse.
_LEGACY_SORT = {"starter": 10, "growth": 20, "pro": 30}


def forward(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    for slug, fields in PLANS.items():
        Plan.objects.get_or_create(
            slug=slug,
            defaults={
                **fields,
                "limits": dict(fields["limits"]),
                "features": list(fields["features"]),
                "is_active": True,
            },
        )
    # Keep the legacy rows out of the way of the new display order, and keep their subscribers
    # able to send campaigns (the new ``campaigns`` gate didn't exist when they subscribed).
    for offset, slug in enumerate(LEGACY_SLUGS):
        plan = Plan.objects.filter(slug=slug).first()
        if plan is None:
            continue
        features = list(plan.features or [])
        if CAMPAIGNS not in features:
            features.insert(0, CAMPAIGNS)
        plan.features = features
        plan.is_active = False
        plan.sort_order = 100 + offset
        plan.save(update_fields=["features", "is_active", "sort_order"])


def backward(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    Subscription = apps.get_model("billing", "Subscription")
    BillingOrder = apps.get_model("billing", "BillingOrder")
    for slug, sort_order in _LEGACY_SORT.items():
        plan = Plan.objects.filter(slug=slug).first()
        if plan is None:
            continue
        plan.features = [feature for feature in plan.features or [] if feature != CAMPAIGNS]
        plan.is_active = True
        plan.sort_order = sort_order
        plan.save(update_fields=["features", "is_active", "sort_order"])
    # New plans can be removed only while nothing points at them.
    for slug in PLANS:
        in_use = (
            Subscription.objects.filter(plan_id=slug).exists()
            or BillingOrder.objects.filter(plan_id=slug).exists()
        )
        if not in_use:
            Plan.objects.filter(slug=slug).delete()
        else:
            Plan.objects.filter(slug=slug).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [("billing", "0007_prices_from_razorpay_plans")]

    operations = [migrations.RunPython(forward, backward)]
