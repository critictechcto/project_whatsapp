"""Read-only admin for API keys and requests. The key hash is never shown; the key itself is
never stored."""

from django.contrib import admin

from .models import ApiKey, ApiRequest


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ("name", "prefix", "workspace", "created_at", "last_used_at", "cancelled_at")
    list_filter = ("cancelled_at",)
    search_fields = ("name", "prefix", "workspace__name")
    fields = (
        "workspace",
        "name",
        "prefix",
        "created_by",
        "created_at",
        "last_used_at",
        "cancelled_at",
        "cancelled_by",
    )
    readonly_fields = fields

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        # Keys are cancelled in the dashboard; accepted requests hold references and evidence.
        return False


@admin.register(ApiRequest)
class ApiRequestAdmin(admin.ModelAdmin):
    list_display = (
        "reference",
        "workspace",
        "outcome",
        "error_code",
        "template_name",
        "created_at",
    )
    list_filter = ("outcome",)
    search_fields = ("reference", "workspace__name")
    exclude = ("body_hash",)
    readonly_fields = (
        "workspace",
        "api_key",
        "key_name",
        "reference",
        "outcome",
        "error_code",
        "error_message",
        "phone_e164",
        "template_name",
        "template_language",
        "template_category",
        "contact",
        "message",
        "marketing_permission",
        "permission_at",
    )

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        # Keys are cancelled in the dashboard; accepted requests hold references and evidence.
        return False
