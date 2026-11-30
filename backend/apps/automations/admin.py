from django.contrib import admin

from .models import (
    AutomationRule,
    AutomationRun,
    BusinessHours,
    Flow,
    FlowSession,
    FlowStepLog,
    FlowVersion,
)


@admin.register(AutomationRule)
class AutomationRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "workspace", "trigger", "is_active", "priority", "run_count")
    list_filter = ("trigger", "is_active")
    search_fields = ("name",)
    raw_id_fields = ("workspace", "phone_number")
    readonly_fields = ("run_count", "last_triggered_at", "created_at", "updated_at")


@admin.register(BusinessHours)
class BusinessHoursAdmin(admin.ModelAdmin):
    list_display = ("workspace", "enabled", "updated_at")
    raw_id_fields = ("workspace",)


@admin.register(AutomationRun)
class AutomationRunAdmin(admin.ModelAdmin):
    list_display = ("rule", "workspace", "status", "created_at")
    list_filter = ("status",)
    raw_id_fields = ("workspace", "rule", "conversation", "message")
    readonly_fields = ("action_results", "detail", "created_at", "updated_at")


class ReadOnlyAdmin(admin.ModelAdmin):
    """Published versions, sessions and step logs are written by the app only."""

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False


@admin.register(Flow)
class FlowAdmin(admin.ModelAdmin):
    list_display = ("name", "workspace", "status", "trigger", "priority", "run_count")
    list_filter = ("status", "trigger")
    search_fields = ("name",)
    raw_id_fields = ("workspace", "phone_number", "published_version")
    readonly_fields = (
        "published_version",
        "trigger",
        "keywords",
        "keyword_match",
        "run_count",
        "last_triggered_at",
        "created_at",
        "updated_at",
    )


@admin.register(FlowVersion)
class FlowVersionAdmin(ReadOnlyAdmin):
    list_display = ("flow", "number", "workspace", "published_by", "published_at")
    raw_id_fields = ("workspace", "flow", "published_by")


@admin.register(FlowSession)
class FlowSessionAdmin(ReadOnlyAdmin):
    list_display = (
        "flow",
        "workspace",
        "contact",
        "status",
        "source",
        "current_node",
        "created_at",
    )
    list_filter = ("status", "source")
    raw_id_fields = ("workspace", "flow", "version", "conversation", "contact")


@admin.register(FlowStepLog)
class FlowStepLogAdmin(ReadOnlyAdmin):
    list_display = ("session", "node_id", "node_type", "status", "created_at")
    list_filter = ("status", "node_type")
    raw_id_fields = ("workspace", "session", "message")
