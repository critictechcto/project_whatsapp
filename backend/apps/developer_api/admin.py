"""Read-only admin for the developer API. Keys show no hash (the key itself is never stored);
the request logs are append-only: no add, change or delete."""

from django.contrib import admin

from .models import ApiAccessFailure, ApiKey, ApiRequest, DeveloperApiSettings


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        # Keys are cancelled in the dashboard; log rows go only through the daily clean-up.
        return False


@admin.register(ApiKey)
class ApiKeyAdmin(ReadOnlyAdmin):
    list_display = (
        "name",
        "prefix",
        "workspace",
        "created_at",
        "last_used_at",
        "last_used_ip",
        "cancelled_at",
    )
    list_filter = ("cancelled_at",)
    search_fields = ("name", "prefix", "workspace__name")
    fields = (
        "workspace",
        "name",
        "prefix",
        "created_by",
        "created_at",
        "last_used_at",
        "last_used_ip",
        "cancelled_at",
        "cancelled_by",
    )
    readonly_fields = fields


@admin.register(ApiRequest)
class ApiRequestAdmin(ReadOnlyAdmin):
    list_display = (
        "created_at",
        "workspace",
        "outcome",
        "error_code",
        "count",
        "ip",
        "key_prefix",
        "reference",
        "template_name",
    )
    list_filter = ("outcome", "stripped")
    search_fields = ("reference", "ip", "workspace__name")
    fields = (
        "id",
        "request_id",
        "created_at",
        "updated_at",
        "workspace",
        "api_key",
        "key_name",
        "key_prefix",
        "outcome",
        "error_code",
        "error_message",
        "ip",
        "new_ip",
        "user_agent",
        "method",
        "path",
        "http_status",
        "duration_ms",
        "window_start",
        "count",
        "reference",
        "phone_masked",
        "template_name",
        "template_language",
        "template_category",
        "contact",
        "message",
        "marketing_permission",
        "permission_at",
        "stripped",
    )
    readonly_fields = fields


@admin.register(ApiAccessFailure)
class ApiAccessFailureAdmin(ReadOnlyAdmin):
    """Platform only: requests without a usable key, one row per IP, minute and reason."""

    list_display = ("window_start", "ip", "reason", "count", "http_status", "path")
    list_filter = ("reason",)
    search_fields = ("ip",)
    fields = (
        "window_start",
        "ip",
        "reason",
        "count",
        "request_id",
        "method",
        "path",
        "http_status",
        "user_agent",
        "created_at",
        "updated_at",
    )
    readonly_fields = fields


@admin.register(DeveloperApiSettings)
class DeveloperApiSettingsAdmin(admin.ModelAdmin):
    list_display = ("workspace", "daily_limit", "updated_at")
    search_fields = ("workspace__name",)
    readonly_fields = ("workspace",)
