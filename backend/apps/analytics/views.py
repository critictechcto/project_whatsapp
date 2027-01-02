"""Analytics reports (docs/contracts/analytics.md). Every endpoint is a GET open to any member."""

from django.core.cache import cache
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.billing import entitlements
from common.exceptions import FeatureNotAvailable
from common.roles import Role
from common.tenancy import WorkspaceScopedAPIView

from . import alerts, exports, meta_spend, reports
from .ranges import ReportRange, parse_range
from .schema_enums import REPORTS
from .serializers import (
    AlertSeenSerializer,
    AlertsSerializer,
    AnalyticsCampaignsSerializer,
    AnalyticsCommerceSerializer,
    AnalyticsMessagesSerializer,
    AnalyticsMetaSpendSerializer,
    AnalyticsOverviewSerializer,
    AnalyticsTeamSerializer,
    AnalyticsTemplatesSerializer,
)

CACHE_SECONDS = 60
CLOSED_RANGE_CACHE_SECONDS = 10 * 60

RANGE_PARAMETERS = [
    OpenApiParameter(
        "from",
        OpenApiTypes.DATE,
        description="First day (inclusive, workspace time zone). Defaults to `to` minus 29 days.",
    ),
    OpenApiParameter(
        "to",
        OpenApiTypes.DATE,
        description="Last day (inclusive, workspace time zone). Defaults to today.",
    ),
]
REPORT_DESCRIPTION = (
    "Dates are inclusive and read in the workspace time zone. Readable by every member; needs "
    "the plan's `analytics` feature."
)
ERROR_RESPONSES = {
    400: OpenApiResponse(description="`invalid`: bad range or report"),
    409: OpenApiResponse(description="`feature_not_available`: the plan lacks the feature"),
}

FEATURE_MESSAGES = {
    entitlements.ANALYTICS: "Analytics is not included in your plan. Upgrade your plan to use it.",
    entitlements.COMMERCE: (
        "Commerce analytics need the WhatsApp store, which your plan does not include."
    ),
    entitlements.CAMPAIGNS: (
        "Campaign analytics need campaigns, which your plan does not include."
    ),
}
FEATURE_NOTES = {
    entitlements.COMMERCE: " Also needs the `commerce` feature.",
    entitlements.CAMPAIGNS: " Also needs the `campaigns` feature.",
}


def feature_not_available(feature: str) -> FeatureNotAvailable:
    message = FEATURE_MESSAGES[feature]
    exc = FeatureNotAvailable(message)
    # The error envelope takes the message from default_detail and details from a dict detail.
    exc.default_detail = message
    exc.detail = {"feature": feature}
    return exc


class Report:
    """How to build, serialize and gate one report."""

    def __init__(self, name, serializer_class, build, *, feature: str | None = None):
        self.name = name
        self.serializer_class = serializer_class
        self.build = build
        self.feature = feature  # needed on top of ``analytics``


REPORT_REGISTRY = {
    "overview": Report("overview", AnalyticsOverviewSerializer, None),
    "messages": Report("messages", AnalyticsMessagesSerializer, reports.messages),
    "templates": Report("templates", AnalyticsTemplatesSerializer, reports.templates),
    "campaigns": Report(
        "campaigns",
        AnalyticsCampaignsSerializer,
        reports.campaigns,
        feature=entitlements.CAMPAIGNS,
    ),
    "team": Report("team", AnalyticsTeamSerializer, reports.team),
    "commerce": Report(
        "commerce",
        AnalyticsCommerceSerializer,
        reports.commerce,
        feature=entitlements.COMMERCE,
    ),
}


class AnalyticsView(WorkspaceScopedAPIView):
    read_role = Role.VIEWER
    filter_backends: list = []
    pagination_class = None
    # Checked on every request; ``None`` opens the endpoint to every plan.
    required_feature: str | None = entitlements.ANALYTICS

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if self.required_feature:
            self.require_feature(self.required_feature)

    def require_feature(self, feature: str) -> None:
        if not entitlements.has_feature(self.workspace, feature):
            raise feature_not_available(feature)

    def report_data(self, report: Report, rng: ReportRange) -> dict:
        """The serialized report, cached per workspace, report and range."""
        if report.feature:
            self.require_feature(report.feature)
        has_commerce = entitlements.has_feature(self.workspace, entitlements.COMMERCE)
        has_campaigns = entitlements.has_feature(self.workspace, entitlements.CAMPAIGNS)
        key = ":".join(
            [
                "analytics",
                "v1",
                str(self.workspace.pk),
                report.name,
                rng.from_date.isoformat(),
                rng.to_date.isoformat(),
                rng.zone.key,
                ("c" if has_commerce else "n") + ("k" if has_campaigns else "n"),
            ]
        )
        data = cache.get(key)
        if data is None:
            if report.name == "overview":
                raw = reports.overview(
                    self.workspace, rng, commerce=has_commerce, campaigns=has_campaigns
                )
            else:
                raw = report.build(self.workspace, rng)
            data = dict(report.serializer_class(raw).data)
            timeout = CLOSED_RANGE_CACHE_SECONDS if rng.is_closed else CACHE_SECONDS
            cache.set(key, data, timeout)
        return data


def report_view(report_name: str, summary: str) -> type[AnalyticsView]:
    report = REPORT_REGISTRY[report_name]

    class _ReportView(AnalyticsView):
        serializer_class = report.serializer_class

        @extend_schema(
            operation_id=f"analytics_{report_name}_retrieve",
            summary=summary,
            description=REPORT_DESCRIPTION + FEATURE_NOTES.get(report.feature, ""),
            parameters=RANGE_PARAMETERS,
            responses={200: report.serializer_class, **ERROR_RESPONSES},
        )
        def get(self, request):
            rng = parse_range(request.query_params, self.workspace)
            return Response(self.report_data(report, rng))

    _ReportView.__name__ = f"Analytics{report_name.title()}View"
    _ReportView.__qualname__ = _ReportView.__name__
    return _ReportView


OverviewView = report_view("overview", "Totals for the range and the previous period")
MessagesView = report_view("messages", "Daily message series and breakdowns")
TemplatesView = report_view("templates", "Template performance")
CampaignsView = report_view("campaigns", "Campaigns started in the range")
TeamView = report_view("team", "Per-member activity")
CommerceView = report_view("commerce", "Orders and revenue (needs the commerce feature)")


class MetaSpendView(AnalyticsView):
    """What Meta will likely bill the workspace's own WABA for one month."""

    serializer_class = AnalyticsMetaSpendSerializer
    required_feature = None  # every member of any workspace, to avoid surprise Meta bills

    @extend_schema(
        operation_id="analytics_meta_spend_retrieve",
        summary="Estimated Meta charges for a month",
        description=(
            "Readable by every member on any plan. An estimate only: Meta bills the workspace's "
            "own WABA."
        ),
        parameters=[
            OpenApiParameter(
                "month",
                OpenApiTypes.STR,
                description="Calendar month `YYYY-MM`. Defaults to the current month.",
            )
        ],
        responses={
            200: AnalyticsMetaSpendSerializer,
            400: OpenApiResponse(description="`invalid`: bad month"),
        },
    )
    def get(self, request):
        month = meta_spend.parse_month(request.query_params, self.workspace)
        key = ":".join(
            ["analytics", "v1", str(self.workspace.pk), "meta-spend", month.label, month.zone.key]
        )
        data = cache.get(key)
        if data is None:
            raw = meta_spend.meta_spend(self.workspace, month)
            data = dict(AnalyticsMetaSpendSerializer(raw).data)
            cache.set(key, data, CACHE_SECONDS)
        return Response(data)


class AlertsView(AnalyticsView):
    """The workspace's active problems, for the dashboard's banner, nav marks and alerts list."""

    serializer_class = AlertsSerializer
    required_feature = None  # every member on any plan

    @extend_schema(
        operation_id="analytics_alerts_retrieve",
        summary="Active workspace alerts",
        description=(
            "Problems UpChatz already knows about, most important first: computed on each request "
            "from stored state, with no Meta calls, so each one clears itself once resolved. "
            "Readable by every member on any plan; campaign alerts need the `campaigns` feature, "
            "store, catalog and order-alert alerts the `commerce` feature. "
            "Alerts with a `seen_key` last until the member opens their page."
        ),
        responses={200: AlertsSerializer},
    )
    def get(self, request):
        data = alerts.workspace_alerts(self.workspace, request.user)
        return Response(AlertsSerializer(data).data)


class AlertSeenView(AnalyticsView):
    """Records that the member opened the page of an alert with a ``seen_key``."""

    serializer_class = AlertSeenSerializer
    required_feature = None
    write_role = Role.VIEWER  # only the member's own record

    @extend_schema(
        operation_id="analytics_alerts_seen_create",
        summary="Mark an alert as seen",
        description="Idempotent. The alert stops showing for this member only.",
        request=AlertSeenSerializer,
        responses={204: None, 400: OpenApiResponse(description="`invalid`: unknown key")},
    )
    def post(self, request):
        body = AlertSeenSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        key = body.validated_data["key"]
        if not alerts.mark_seen(self.workspace, request.user, key):
            raise serializers.ValidationError({"key": ["Use the seen_key of an alert."]})
        return Response(status=204)


class ExportQuerySerializer(serializers.Serializer):
    report = serializers.ChoiceField(choices=REPORTS)


class ExportView(AnalyticsView):
    serializer_class = ExportQuerySerializer

    def perform_content_negotiation(self, request, force=False):
        # The file is a plain HttpResponse; an ``Accept: text/csv`` client must not get 406, and
        # errors still render as JSON.
        return super().perform_content_negotiation(request, force=True)

    @extend_schema(
        operation_id="analytics_export_retrieve",
        summary="Download a report as CSV",
        description=(
            "The rows of the matching report (the daily series for `messages` and `commerce`), "
            "with money in rupees. Same range and plan checks as that report."
        ),
        parameters=[
            OpenApiParameter("report", str, enum=list(REPORTS), required=True),
            *RANGE_PARAMETERS,
        ],
        responses={
            (200, "text/csv"): OpenApiResponse(OpenApiTypes.STR, description="CSV file"),
            **ERROR_RESPONSES,
        },
    )
    def get(self, request):
        query = ExportQuerySerializer(data={"report": request.query_params.get("report", "")})
        query.is_valid(raise_exception=True)
        report_name = query.validated_data["report"]
        rng = parse_range(request.query_params, self.workspace)
        data = self.report_data(REPORT_REGISTRY[report_name], rng)
        response = HttpResponse(
            exports.render_csv(report_name, data), content_type="text/csv; charset=utf-8"
        )
        response["Content-Disposition"] = (
            f'attachment; filename="{exports.filename(report_name, data)}"'
        )
        return response
