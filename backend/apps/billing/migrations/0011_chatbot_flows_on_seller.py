"""Chatbot flows (docs/contracts/flows.md) on Seller as well as Complete (decided 2026-11-30):
a seller's buyers get menus, questions and replies from a flow. Safe to re-run."""

from django.db import migrations

FEATURE = "chatbot_flows"
PLAN_SLUG = "seller"


def add_feature(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    for plan in Plan.objects.filter(slug=PLAN_SLUG):
        features = list(plan.features or [])
        if FEATURE not in features:
            plan.features = [*features, FEATURE]
            plan.save(update_fields=["features"])


def remove_feature(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    for plan in Plan.objects.filter(slug=PLAN_SLUG):
        features = [feature for feature in plan.features or [] if feature != FEATURE]
        if features != plan.features:
            plan.features = features
            plan.save(update_fields=["features"])


class Migration(migrations.Migration):
    dependencies = [("billing", "0010_add_chatbot_flows_feature")]

    operations = [migrations.RunPython(add_feature, remove_feature)]
