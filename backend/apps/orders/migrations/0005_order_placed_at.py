"""``Order.placed_at``: when the buyer placed the order (the first move out of checkout into a
placed status), as opposed to ``created_at`` (when checkout started). Existing orders get the time
of their first such status change from the timeline; orders without one stay NULL (treated as not
placed: no buyer update after the workspace's access ended). Only NULLs are filled, so it can run
again."""

from django.db import migrations, models
from django.db.models import OuterRef, Subquery

CHECKOUT = (
    "draft",
    "awaiting_confirmation",
    "awaiting_address",
    "awaiting_time",
    "awaiting_payment_method",
    "pending_payment",
)
PLACED = ("pending_payment", "requested", "confirmed", "needs_attention")


def backfill(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    OrderEvent = apps.get_model("orders", "OrderEvent")
    first_placed = (
        OrderEvent.objects.filter(
            order_id=OuterRef("pk"),
            type="status_changed",
            from_status__in=CHECKOUT,
            to_status__in=PLACED,
        )
        .order_by("created_at")
        .values("created_at")[:1]
    )
    Order.objects.filter(placed_at__isnull=True).exclude(
        status__in=[status for status in CHECKOUT if status != "pending_payment"]
    ).update(placed_at=Subquery(first_placed))


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0004_big_amounts"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="placed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
