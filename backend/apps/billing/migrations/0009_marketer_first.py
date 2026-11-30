"""Show Marketer first on the plan cards: Marketer 10, Seller 20, Complete 30 (2026-11-30)."""

from django.db import migrations

ORDER = {"marketer": 10, "seller": 20, "complete": 30}
PREVIOUS = {"seller": 10, "marketer": 20, "complete": 30}


def _apply(apps, order):
    Plan = apps.get_model("billing", "Plan")
    for slug, sort_order in order.items():
        Plan.objects.filter(slug=slug).update(sort_order=sort_order)


def forward(apps, schema_editor):
    _apply(apps, ORDER)


def backward(apps, schema_editor):
    _apply(apps, PREVIOUS)


class Migration(migrations.Migration):
    dependencies = [("billing", "0008_seller_marketer_complete_plans")]

    operations = [migrations.RunPython(forward, backward)]
