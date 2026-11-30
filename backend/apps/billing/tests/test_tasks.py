"""Trial expiry, plan seeding, model enums and demo data."""

import importlib
from datetime import timedelta

import pytest
from celery.schedules import crontab
from django.apps import apps as django_apps
from django.utils import timezone

from apps.billing import demo, entitlements, services, tasks
from apps.billing.gst import is_valid_gstin
from apps.billing.models import BillingProfile, Invoice, Plan, Subscription
from apps.billing.plans import (
    DEFAULT_PLANS,
    LEGACY_PLAN_SLUGS,
    LEGACY_PLANS,
    ensure_default_plans,
    plan_fields,
)
from apps.billing.schedules import BEAT_SCHEDULE
from apps.billing.schema_enums import BILLING_INTERVALS, INVOICE_STATUSES, SUBSCRIPTION_STATUSES
from apps.billing.tests.helpers import legacy_plan
from apps.tenants.factories import WorkspaceFactory

CATALOGUE_MIGRATION = "apps.billing.migrations.0008_seller_marketer_complete_plans"

pytestmark = pytest.mark.django_db


def subscription_with(**fields) -> Subscription:
    subscription = services.get_subscription(WorkspaceFactory())
    Subscription.objects.filter(pk=subscription.pk).update(**fields)
    return subscription


def test_expire_trials_expires_only_ended_unpaid_trials():
    now = timezone.now()
    ended = subscription_with(trial_ends_at=now - timedelta(minutes=1), cancel_at_period_end=True)
    running = subscription_with(trial_ends_at=now + timedelta(days=1))
    abandoned_checkout = subscription_with(
        status="pending",
        razorpay_subscription_id="sub_abandoned",
        trial_ends_at=now - timedelta(hours=2),
    )
    paid = subscription_with(
        status="active",
        activated_at=now - timedelta(days=20),
        trial_ends_at=now - timedelta(days=10),
        current_period_end=now + timedelta(days=10),
    )
    retrying = subscription_with(
        status="pending",
        activated_at=now - timedelta(days=40),
        trial_ends_at=now - timedelta(days=30),
        current_period_end=now + timedelta(days=1),
    )

    assert tasks.expire_trials.apply().get() == 2

    statuses = dict(Subscription.objects.values_list("pk", "status"))
    assert statuses == {
        ended.pk: "expired",
        running.pk: "trialing",
        abandoned_checkout.pk: "expired",
        paid.pk: "active",
        retrying.pk: "pending",
    }
    assert Subscription.objects.get(pk=ended.pk).cancel_at_period_end is False
    assert tasks.expire_trials.apply().get() == 0


def test_a_new_trial_expires_after_14_days(workspace, time_machine):
    subscription = services.get_subscription(workspace)
    assert subscription.plan_id == "complete"
    assert entitlements.remaining_quota(workspace, entitlements.WHATSAPP_NUMBERS) == 2
    assert entitlements.remaining_quota(workspace, entitlements.CONTACTS) is None

    time_machine.move_to(subscription.trial_ends_at + timedelta(minutes=1))
    assert services.expire_trials() == 1

    entitlements.clear_cache(workspace)
    assert entitlements.remaining_quota(workspace, entitlements.WHATSAPP_NUMBERS) == 0
    assert entitlements.remaining_quota(workspace, entitlements.CONTACTS) == 0


def test_expire_trials_runs_hourly():
    entry = BEAT_SCHEDULE["billing.expire_trials"]

    assert entry["task"] == tasks.expire_trials.name == "billing.expire_trials"
    assert entry["schedule"] == crontab(minute=7)


def test_seeded_plans_are_priced_by_their_razorpay_plans():
    plans = {plan.slug: plan for plan in Plan.objects.filter(is_active=True)}

    assert not hasattr(plans["seller"], "monthly_price_paise")
    assert [
        (slug, plans[slug].price_paise("monthly"), plans[slug].price_paise("annual"))
        for slug in ("seller", "marketer", "complete")
    ] == [("seller", 149900, 1499000), ("marketer", 99900, 999000), ("complete", 199900, 1999000)]
    assert plans["complete"].limits == {"whatsapp_numbers": 2, "members": 5, "contacts": None}


def test_the_data_migration_seeds_the_default_catalogue():
    catalogue = importlib.import_module(CATALOGUE_MIGRATION)
    reorder = importlib.import_module("apps.billing.migrations.0009_marketer_first")
    flows = importlib.import_module("apps.billing.migrations.0010_add_chatbot_flows_feature")
    seller_flows = importlib.import_module("apps.billing.migrations.0011_chatbot_flows_on_seller")

    def features_after_0010(slug: str, features: list[str]) -> list[str]:
        if slug in flows.PLAN_SLUGS or slug == seller_flows.PLAN_SLUG:
            return [*features, flows.FEATURE]
        return list(features)

    migrated = {
        slug: {
            **fields,
            "features": features_after_0010(slug, fields["features"]),
            "is_active": True,
            "sort_order": reorder.ORDER[slug],
        }
        for slug, fields in catalogue.PLANS.items()
    }
    assert {spec["slug"]: plan_fields(spec) for spec in DEFAULT_PLANS} == migrated
    previous = {slug: fields["sort_order"] for slug, fields in catalogue.PLANS.items()}
    assert previous == reorder.PREVIOUS
    assert catalogue.LEGACY_SLUGS == LEGACY_PLAN_SLUGS


def test_the_legacy_specs_match_the_migrated_rows():
    seed = importlib.import_module("apps.billing.migrations.0002_seed_plans")
    commerce = importlib.import_module("apps.billing.migrations.0003_add_commerce_feature")
    analytics = importlib.import_module("apps.billing.migrations.0004_add_analytics_feature")
    catalogue = importlib.import_module(CATALOGUE_MIGRATION)
    flows = importlib.import_module("apps.billing.migrations.0010_add_chatbot_flows_feature")

    migrated = {}
    for offset, slug in enumerate(catalogue.LEGACY_SLUGS):
        fields = seed.PLANS[slug]
        features = commerce.with_commerce(fields["features"])
        if slug in analytics.PLAN_SLUGS:
            features = analytics.with_analytics(features)
        features = [catalogue.CAMPAIGNS, *features]
        if slug in flows.PLAN_SLUGS:
            features.append(flows.FEATURE)
        migrated[slug] = {
            "name": fields["name"],
            "limits": fields["limits"],
            "features": features,
            "is_active": False,
            "sort_order": 100 + offset,
        }
    assert {spec["slug"]: plan_fields(spec, is_active=False) for spec in LEGACY_PLANS} == migrated


def test_ensure_default_plans_restores_flushed_rows_without_overwriting():
    Plan.objects.filter(slug__in=["growth", "seller"]).delete()
    Plan.objects.filter(slug="pro").update(limits={"members": 50})

    ensure_default_plans()

    rows = {plan.slug: plan for plan in Plan.objects.all()}
    assert set(rows) >= {"seller", "marketer", "complete", *LEGACY_PLAN_SLUGS}
    assert (rows["growth"].is_active, rows["growth"].sort_order) == (False, 101)
    assert "campaigns" in rows["growth"].features
    assert rows["seller"].is_active
    assert rows["pro"].limits == {"members": 50}


def test_the_catalogue_migration_retires_the_legacy_plans_and_is_idempotent():
    catalogue = importlib.import_module(CATALOGUE_MIGRATION)
    for slug in LEGACY_PLAN_SLUGS:
        legacy_plan(slug)
    Plan.objects.filter(slug__in=LEGACY_PLAN_SLUGS).update(is_active=True)
    Plan.objects.filter(slug="growth").update(features=["commerce", "analytics"])
    Plan.objects.filter(slug="marketer").delete()

    catalogue.forward(django_apps, None)
    catalogue.forward(django_apps, None)

    rows = {plan.slug: plan for plan in Plan.objects.all()}
    assert [plan.slug for plan in Plan.objects.filter(is_active=True).order_by("sort_order")] == [
        "seller",
        "marketer",
        "complete",
    ]
    assert [(slug, rows[slug].is_active, rows[slug].sort_order) for slug in LEGACY_PLAN_SLUGS] == [
        ("starter", False, 100),
        ("growth", False, 101),
        ("pro", False, 102),
    ]
    assert rows["marketer"].limits == {"whatsapp_numbers": 1, "members": 3, "contacts": None}
    # Legacy subscribers keep sending campaigns now that campaigns are gated.
    assert rows["growth"].features == ["campaigns", "commerce", "analytics"]


def test_commerce_is_on_seller_and_complete_and_analytics_on_every_plan():
    features = dict(Plan.objects.filter(is_active=True).values_list("slug", "features"))

    assert sorted(features) == ["complete", "marketer", "seller"]
    assert sorted(slug for slug, found in features.items() if "commerce" in found) == [
        "complete",
        "seller",
    ]
    assert all("analytics" in found for found in features.values())
    assert "campaigns" not in features["seller"]
    assert sorted(slug for slug, found in features.items() if "chatbot_flows" in found) == [
        "complete",
        "seller",
    ]


def test_the_analytics_migration_is_idempotent():
    analytics = importlib.import_module("apps.billing.migrations.0004_add_analytics_feature")
    for slug in LEGACY_PLAN_SLUGS:
        legacy_plan(slug)
    Plan.objects.filter(slug="starter").update(features=["commerce"])
    Plan.objects.filter(slug="growth").update(features=["commerce"])

    analytics.add_analytics(django_apps, None)
    analytics.add_analytics(django_apps, None)

    features = dict(Plan.objects.values_list("slug", "features"))
    assert features["starter"] == ["commerce"]
    assert features["growth"] == ["commerce", "analytics"]
    assert features["pro"].count("analytics") == 1

    analytics.remove_analytics(django_apps, None)
    assert Plan.objects.get(slug="growth").features == ["commerce"]


def test_the_commerce_migration_is_idempotent():
    commerce = importlib.import_module("apps.billing.migrations.0003_add_commerce_feature")
    for slug in LEGACY_PLAN_SLUGS:
        legacy_plan(slug)
    Plan.objects.filter(slug="starter").update(features=[])
    Plan.objects.filter(slug="growth").update(features=["api_access"])

    commerce.add_commerce(django_apps, None)
    commerce.add_commerce(django_apps, None)

    features = dict(Plan.objects.values_list("slug", "features"))
    assert features["starter"] == ["commerce"]
    assert features["growth"] == ["api_access", "commerce"]
    assert features["pro"].count("commerce") == 1

    commerce.remove_commerce(django_apps, None)
    assert Plan.objects.get(slug="growth").features == ["api_access"]


def test_model_choices_match_the_contract_enums():
    assert tuple(Subscription.Status.values) == SUBSCRIPTION_STATUSES
    assert tuple(Subscription.Interval.values) == BILLING_INTERVALS
    assert tuple(Invoice.Status.values) == INVOICE_STATUSES


def test_demo_seed_is_idempotent(workspace):
    demo.seed(workspace)
    demo.seed(workspace)

    subscription = Subscription.objects.get(workspace=workspace)
    assert (subscription.status, subscription.plan_id) == ("trialing", "complete")
    profile = BillingProfile.objects.get(workspace=workspace)
    assert profile.is_complete
    assert is_valid_gstin(profile.gstin)
    assert profile.gstin[:2] == profile.state_code == "27"
    seeded = Invoice.objects.filter(workspace=workspace)
    assert seeded.count() == 2
    assert {invoice.status for invoice in seeded} == {"paid"}
    assert all(invoice.igst_paise > 0 for invoice in seeded)


def test_the_seller_chatbot_flows_migration_is_idempotent():
    migration = importlib.import_module("apps.billing.migrations.0011_chatbot_flows_on_seller")
    seller = Plan.objects.get(slug="seller")
    seller.features = ["commerce", "analytics"]
    seller.save(update_fields=["features"])

    migration.add_feature(django_apps, None)
    migration.add_feature(django_apps, None)
    seller.refresh_from_db()
    assert seller.features == ["commerce", "analytics", "chatbot_flows"]

    migration.remove_feature(django_apps, None)
    seller.refresh_from_db()
    assert seller.features == ["commerce", "analytics"]
