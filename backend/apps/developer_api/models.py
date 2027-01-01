"""Developer API: workspace API keys and the log of send requests made with them.

docs/contracts/developer-api.md. Keys are stored only as a SHA-256 hash (``keys.py``); the full
key is shown once, when it is created.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from common.models import TenantScopedModel


class ApiKey(TenantScopedModel):
    """A workspace's secret key for the public API. Cancelled keys stay for the activity list."""

    name = models.CharField(max_length=80)
    # ``upc_live_`` and the first characters of the secret, shown so people can tell keys apart.
    prefix = models.CharField(max_length=32)
    # SHA-256 (hex) of the full key. Never the key itself.
    key_hash = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    last_used_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta(TenantScopedModel.Meta):
        verbose_name = "API key"
        indexes = [
            models.Index(fields=["workspace", "cancelled_at"], name="devapi_key_ws_cancelled_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.prefix}…)"

    @property
    def is_active(self) -> bool:
        return self.cancelled_at is None


class ApiRequest(TenantScopedModel):
    """One send request made with an API key: accepted (it holds its reference and the queued
    message) or refused (logged with the reason; it never reserves the reference)."""

    class Outcome(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        REFUSED = "refused", "Refused"

    api_key = models.ForeignKey(
        ApiKey, on_delete=models.SET_NULL, null=True, blank=True, related_name="requests"
    )
    key_name = models.CharField(max_length=80, blank=True)
    reference = models.CharField(max_length=100, blank=True)
    # SHA-256 of the validated request fields: the same reference with another body is a 409.
    body_hash = models.CharField(max_length=64, blank=True)
    outcome = models.CharField(max_length=16, choices=Outcome.choices)
    error_code = models.CharField(max_length=64, blank=True)
    error_message = models.CharField(max_length=500, blank=True)
    phone_e164 = models.CharField(max_length=16, blank=True)
    template_name = models.CharField(max_length=512, blank=True)
    template_language = models.CharField(max_length=16, blank=True)
    template_category = models.CharField(max_length=32, blank=True)
    contact = models.ForeignKey(
        "contacts.Contact", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    message = models.ForeignKey(
        "inbox.Message", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    marketing_permission = models.BooleanField(default=False)
    # When the client told us the person gave WhatsApp permission (the request time): the
    # evidence of a general permission, which the marketing-only consent model doesn't hold.
    permission_at = models.DateTimeField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        verbose_name = "API request"
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "reference"],
                condition=Q(outcome="accepted"),
                name="devapi_request_unique_accepted_reference",
            ),
        ]
        indexes = [
            # The activity list, and the rate limits' fallback count when the cache is down.
            models.Index(fields=["workspace", "created_at"], name="devapi_req_ws_created_idx"),
            models.Index(fields=["api_key", "created_at"], name="devapi_req_key_created_idx"),
        ]

    def __str__(self) -> str:
        return f"API request {self.reference or self.pk} ({self.outcome})"
