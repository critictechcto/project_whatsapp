from django.contrib import admin

from .models import Campaign, CampaignRecipient


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    list_display = ("name", "workspace", "status", "scheduled_at", "total_count", "created_at")
    list_filter = ("status",)
    search_fields = ("name", "workspace__name")
    raw_id_fields = ("workspace", "template", "phone_number", "attested_by", "created_by")
    # Set only by "Resend to failed contacts", within one workspace; never edited by staff.
    readonly_fields = ("id", "created_at", "updated_at", "resent_from", "resend_error_code")

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj is not None and obj.resent_from_id:
            # A resend's family ties these down (docs/contracts/campaign-resend.md).
            return (*fields, "status", "phone_number", "audience", "template")
        if obj is not None and obj.resends.exists():
            # A root's number and template are its resends' too.
            return (*fields, "phone_number", "template")
        return fields


@admin.register(CampaignRecipient)
class CampaignRecipientAdmin(admin.ModelAdmin):
    list_display = ("id", "campaign", "contact", "status", "skip_reason", "error_code")
    list_filter = ("status", "skip_reason")
    search_fields = ("contact__phone_e164", "campaign__name")
    raw_id_fields = ("workspace", "campaign", "contact", "message")
    readonly_fields = ("id", "created_at", "updated_at")
