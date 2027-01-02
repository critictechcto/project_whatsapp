"""Estimated Meta charges for one calendar month (docs/contracts/analytics.md, "GET meta-spend/").

Meta bills each workspace's own WABA; UpChatz never bills these charges. The estimate counts the
workspace's outbound messages by WhatsApp number and the ``pricing_category``/``billable`` values
Meta sent in its status webhooks, priced with ``settings.WHATSAPP_RATE_CARD_INR``.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Count, F, Max, Q
from django.db.models.functions import Lower
from django.utils import timezone
from rest_framework import serializers

from apps.inbox.models import Message
from apps.whatsapp.models import PhoneNumber

from .alerts import payment_issue_active
from .ranges import local_midnight, workspace_zone

MAX_MONTHS_BACK = 12
# Meta's "Business eligibility payment issue": no valid payment method on the WABA
# (apps.whatsapp.client.errors maps it to PaymentRequiredError).
PAYMENT_ISSUE_ERROR_CODE = "131042"
PAYMENT_ISSUE_WINDOW = timedelta(days=7)
SERVICE = "service"
# Known categories first, in this order; anything else Meta sends follows alphabetically.
CATEGORY_ORDER = ("marketing", "utility", "authentication", SERVICE)

MONTH_PATTERN = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


@dataclass(frozen=True, slots=True)
class ReportMonth:
    year: int
    month: int
    zone: ZoneInfo

    @property
    def label(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    @property
    def start(self) -> datetime:
        """Aware start of the month in the workspace time zone (inclusive)."""
        return local_midnight(date(self.year, self.month, 1), self.zone)

    @property
    def end(self) -> datetime:
        """Aware start of the next month (exclusive)."""
        year, month = (self.year + 1, 1) if self.month == 12 else (self.year, self.month + 1)
        return local_midnight(date(year, month, 1), self.zone)


class MonthQuerySerializer(serializers.Serializer):
    """Validates ``month``. Needs ``zone`` in the context."""

    month = serializers.CharField(required=False)

    def validate_month(self, value: str) -> str:
        if not MONTH_PATTERN.match(value):
            raise serializers.ValidationError("Use a calendar month in the format YYYY-MM.")
        return value

    def validate(self, attrs):
        zone = self.context["zone"]
        today = timezone.now().astimezone(zone).date()
        if "month" not in attrs:
            return ReportMonth(today.year, today.month, zone)
        match = MONTH_PATTERN.match(attrs["month"])
        year, month = int(match.group(1)), int(match.group(2))
        months_back = (today.year * 12 + today.month) - (year * 12 + month)
        if months_back < 0:
            raise serializers.ValidationError({"month": ["The month can't be in the future."]})
        if months_back > MAX_MONTHS_BACK:
            raise serializers.ValidationError(
                {"month": [f"The month can be at most {MAX_MONTHS_BACK} months back."]}
            )
        return ReportMonth(year, month, zone)


def parse_month(query_params, workspace) -> ReportMonth:
    value = query_params.get("month")
    serializer = MonthQuerySerializer(
        data={"month": value} if value else {},
        context={"zone": workspace_zone(workspace)},
    )
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def rate_card() -> dict[str, Decimal]:
    """INR per message before GST, keyed by lower-case pricing category."""
    return {
        category.lower(): Decimal(str(value))
        for category, value in settings.WHATSAPP_RATE_CARD_INR.items()
    }


def estimate_paise(billable: int, rate: Decimal | None) -> int:
    """``billable`` messages at ``rate`` INR each, in paise rounded half up."""
    if rate is None or not billable:
        return 0
    return int((Decimal(billable) * rate * 100).quantize(Decimal(1), ROUND_HALF_UP))


def _category_key(category: str) -> tuple[int, str]:
    try:
        return (CATEGORY_ORDER.index(category), category)
    except ValueError:
        return (len(CATEGORY_ORDER), category)


def usage_rows(workspace, month: ReportMonth):
    """One row per (number, category): message, billable and unknown counts. One query."""
    return (
        Message.objects.filter(
            workspace=workspace,
            created_at__gte=month.start,
            created_at__lt=month.end,
            direction=Message.Direction.OUTBOUND,
        )
        .exclude(pricing_category="")
        .values(phone_id=F("conversation__phone_number_id"), category=Lower("pricing_category"))
        .annotate(
            messages=Count("pk"),
            billable_count=Count("pk", filter=Q(billable=True)),
            unknown_count=Count("pk", filter=Q(billable__isnull=True)),
        )
        .order_by()
    )


def payment_issue(workspace) -> dict:
    """Outbound messages Meta refused with 131042 in the last 7 days (one query), and whether the
    ``meta_payment`` alert is active (``alerts.payment_issue_active``, one or two queries)."""
    since = timezone.now() - PAYMENT_ISSUE_WINDOW
    totals = Message.objects.filter(
        workspace=workspace,
        direction=Message.Direction.OUTBOUND,
        status=Message.Status.FAILED,
        error_code=PAYMENT_ISSUE_ERROR_CODE,
        failed_at__gte=since,
    ).aggregate(count=Count("pk"), last=Max("failed_at"))
    return {
        "failed_last_7_days": totals["count"] or 0,
        "last_failed_at": totals["last"],
        "active": payment_issue_active(workspace),
    }


def meta_spend(workspace, month: ReportMonth) -> dict:
    rates = rate_card()
    free_service = settings.WHATSAPP_FREE_SERVICE_PER_NUMBER
    numbers = {
        row["id"]: {
            "phone_number_id": row["id"],
            "display_phone_number": row["display_phone_number"],
            "categories": [],
            "service_free_used": 0,
            "estimated_paise": 0,
        }
        for row in PhoneNumber.objects.filter(workspace=workspace)
        .order_by("-is_default", "created_at", "pk")
        .values("id", "display_phone_number")
    }
    for row in usage_rows(workspace, month):
        number = numbers.get(row["phone_id"])
        if number is None:  # not a number of this workspace any more
            continue
        estimated = estimate_paise(row["billable_count"], rates.get(row["category"]))
        number["categories"].append(
            {
                "category": row["category"],
                "messages": row["messages"],
                "billable": row["billable_count"],
                "unknown": row["unknown_count"],
                "estimated_paise": estimated,
            }
        )
        number["estimated_paise"] += estimated
        if row["category"] == SERVICE:
            number["service_free_used"] += row["messages"]
    for number in numbers.values():
        number["categories"].sort(key=lambda category: _category_key(category["category"]))
        number["service_free_used"] = min(number["service_free_used"], free_service)

    return {
        "month": month.label,
        "time_zone": month.zone.key,
        "rates_as_of": date.fromisoformat(str(settings.WHATSAPP_RATES_AS_OF)),
        "free_service_per_number": free_service,
        "rates": {category: str(rate) for category, rate in rates.items()},
        "numbers": list(numbers.values()),
        "total_estimated_paise": sum(number["estimated_paise"] for number in numbers.values()),
        "payment_issue": payment_issue(workspace),
    }
