"""Developer API: workspace API keys and the log of send requests made with them.

docs/contracts/developer-api.md. Keys are stored only as a SHA-256 hash (``keys.py``); the full
key is shown once, when it is created.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from common.models import TenantScopedModel, UUIDTimeStampedModel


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
    # The IP of the last request (``client_ip``; empty when unknown), shown next to
    # ``last_used_at``.
    last_used_ip = models.CharField(max_length=45, blank=True)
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
    """The workspace's request log (docs/contracts/developer-api.md, "Request log").

    - ``accepted``: holds its reference (by ``reference_hash``) and links the queued message;
    - ``replayed``: the same reference and body again (links the first message);
    - ``refused``: logged with the reason; it never reserves the reference.

    Requests over a limit or made with a cancelled key are grouped: one row per key, minute
    (``window_start``), IP and error code, with a ``count``. After 90 days an accepted row is
    stripped to the hashes, the message link and its date (``stripped``) and kept 12 months so
    the reference still can't send twice; every other row is deleted. Never holds the key, the
    body, template values, the person's name or the full phone.
    """

    class Outcome(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        REPLAYED = "replayed", "Replayed"
        REFUSED = "refused", "Refused"

    api_key = models.ForeignKey(
        ApiKey, on_delete=models.SET_NULL, null=True, blank=True, related_name="requests"
    )
    key_name = models.CharField(max_length=80, blank=True)
    key_prefix = models.CharField(max_length=32, blank=True)
    # The id returned in ``X-Request-Id`` (single rows: also the row's id; grouped rows: the
    # latest request's).
    request_id = models.UUIDField(null=True, blank=True, db_index=True)
    reference = models.CharField(max_length=100, blank=True)
    # Keyed hashes (HMAC with the server's secret, per workspace): the reference, and the
    # validated request fields (the same reference with another body is a 409). They outlive
    # the readable details.
    reference_hash = models.CharField(max_length=64, blank=True)
    body_hash = models.CharField(max_length=64, blank=True)
    stripped = models.BooleanField(default=False)
    outcome = models.CharField(max_length=16, choices=Outcome.choices)
    error_code = models.CharField(max_length=64, blank=True)
    error_message = models.CharField(max_length=500, blank=True)
    # Only the masked number (``+9198******10``): the contact holds the full one.
    phone_masked = models.CharField(max_length=20, blank=True)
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
    # ``client_ip``; empty when the address is unknown.
    ip = models.CharField(max_length=45, blank=True)
    # The key had never been used from this IP before (never set for an unknown IP).
    new_ip = models.BooleanField(default=False)
    user_agent = models.CharField(max_length=200, blank=True)
    method = models.CharField(max_length=8, blank=True)
    path = models.CharField(max_length=200, blank=True)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    # Grouped rows: the minute they cover and how many requests they stand for.
    window_start = models.DateTimeField(null=True, blank=True)
    count = models.PositiveIntegerField(default=1)
    # When the client told us the person gave WhatsApp permission (the request time): the
    # evidence of a general permission, which the marketing-only consent model doesn't hold.
    permission_at = models.DateTimeField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        verbose_name = "API request"
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "reference_hash"],
                condition=Q(outcome="accepted"),
                name="devapi_request_unique_accepted_reference",
            ),
            models.UniqueConstraint(
                fields=["api_key", "window_start", "ip", "error_code"],
                condition=Q(window_start__isnull=False),
                name="devapi_request_unique_window",
            ),
        ]
        indexes = [
            # The activity list, and the rate limits' fallback count when the cache is down.
            models.Index(fields=["workspace", "created_at"], name="devapi_req_ws_created_idx"),
            models.Index(fields=["api_key", "created_at"], name="devapi_req_key_created_idx"),
            # The daily cap counts accepted requests of the last 24 hours.
            models.Index(
                fields=["workspace", "created_at"],
                condition=Q(outcome="accepted"),
                name="devapi_req_ws_accepted_idx",
            ),
            # "New IP address" and the IP filter.
            models.Index(fields=["api_key", "ip"], name="devapi_req_key_ip_idx"),
            models.Index(fields=["workspace", "ip"], name="devapi_req_ws_ip_idx"),
        ]

    def __str__(self) -> str:
        return f"API request {self.reference or self.pk} ({self.outcome})"


DEFAULT_DAILY_LIMIT = 1000
MAX_DAILY_LIMIT = 10000


class DeveloperApiSettings(TenantScopedModel):
    """One per workspace, created on first use: the cap on accepted requests per rolling 24
    hours (a damage limit for a stolen key). Its row is also the lock that makes the cap exact."""

    daily_limit = models.PositiveIntegerField(default=DEFAULT_DAILY_LIMIT)

    class Meta(TenantScopedModel.Meta):
        verbose_name = "developer API settings"
        verbose_name_plural = "developer API settings"
        constraints = [
            models.UniqueConstraint(fields=["workspace"], name="devapi_one_settings_per_workspace"),
            models.CheckConstraint(
                condition=Q(daily_limit__gte=1) & Q(daily_limit__lte=MAX_DAILY_LIMIT),
                name="devapi_daily_limit_range",
            ),
        ]

    def __str__(self) -> str:
        return f"Developer API settings for {self.workspace_id}"


class ApiAccessFailure(UUIDTimeStampedModel):
    """Platform-only log of requests without a usable key (Django admin, never shown to
    clients): one row per IP, minute and reason with a count (at most a few hundred IPs a
    minute; more fold into ip ``"other"``), so flooding can't fill the database. Nothing from
    the key is stored."""

    class Reason(models.TextChoices):
        MISSING_KEY = "missing_key", "No key"
        MALFORMED_KEY = "malformed_key", "Not an UpChatz key"
        UNKNOWN_KEY = "unknown_key", "Unknown key"
        INACTIVE_WORKSPACE = "inactive_workspace", "Workspace inactive"
        IP_BLOCKED = "ip_blocked", "Too many wrong keys from this IP"
        KEY_IN_WRONG_PLACE = "key_in_wrong_place", "Key in the URL or body"
        OTHER = "other", "Other"

    window_start = models.DateTimeField()
    ip = models.CharField(max_length=45, blank=True)
    reason = models.CharField(max_length=32, choices=Reason.choices)
    count = models.PositiveIntegerField(default=1)
    request_id = models.UUIDField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True)
    method = models.CharField(max_length=8, blank=True)
    path = models.CharField(max_length=200, blank=True)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta(UUIDTimeStampedModel.Meta):
        verbose_name = "API access failure"
        constraints = [
            models.UniqueConstraint(
                fields=["window_start", "ip", "reason"], name="devapi_failure_unique_window"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_reason_display()} from {self.ip or 'unknown IP'} x{self.count}"
