"""Add the ``chatbot_flows`` feature (docs/contracts/flows.md) to Complete and the legacy Growth
and Pro plans. The final plans are decided before launch. Safe to re-run."""

from django.db import migrations

FEATURE = "chatbot_flows"
PLAN_SLUGS = ("complete", "growth", "pro")


def add_feature(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    for plan in Plan.objects.filter(slug__in=PLAN_SLUGS):
        features = list(plan.features or [])
        if FEATURE not in features:
            plan.features = [*features, FEATURE]
            plan.save(update_fields=["features"])


def remove_feature(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    for plan in Plan.objects.filter(slug__in=PLAN_SLUGS):
        features = [feature for feature in plan.features or [] if feature != FEATURE]
        if features != plan.features:
            plan.features = features
            plan.save(update_fields=["features"])


class Migration(migrations.Migration):
    dependencies = [("billing", "0009_marketer_first")]

    operations = [migrations.RunPython(add_feature, remove_feature)]
