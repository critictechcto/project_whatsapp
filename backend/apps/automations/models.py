"""Automations: rules that react to inbound WhatsApp messages, business hours and run history.

Rules are evaluated by :mod:`apps.automations.engine` for every inbound message (see
``receivers.py``). Each matched rule leaves one :class:`AutomationRun` per message; the
``(rule, message)`` constraint makes reprocessing a redelivered message a no-op.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from common.models import TenantScopedModel

from .business_hours import DEFAULT_TIME_ZONE
from .flows.spec import default_graph
from .schema_enums import (
    AUTOMATION_RUN_STATUSES,
    AUTOMATION_TRIGGERS,
    FLOW_LIVE_SESSION_STATUSES,
    FLOW_SESSION_SOURCES,
    FLOW_SESSION_STATUSES,
    FLOW_STATUSES,
    FLOW_STEP_STATUSES,
    FLOW_TRIGGERS,
    KEYWORD_MATCHES,
)


def _choices(values: tuple[str, ...]) -> list[tuple[str, str]]:
    # Labels equal values so drf-spectacular's enum name overrides (value, label) stay unambiguous.
    return [(value, value) for value in values]


class AutomationRule(TenantScopedModel):
    """A trigger plus 1-5 actions. Lower ``priority`` runs first; ties run oldest first.

    ``actions`` is a list of ``{"type": ..., "config": {...}}`` validated by the serializer.
    ``keywords`` are stored normalised (whitespace collapsed, casefolded).
    """

    class Trigger(models.TextChoices):
        KEYWORD = "keyword"
        FIRST_INBOUND = "first_inbound"
        NEW_CONTACT = "new_contact"
        OUTSIDE_BUSINESS_HOURS = "outside_business_hours"

    class KeywordMatch(models.TextChoices):
        EXACT = "exact"
        CONTAINS = "contains"

    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    trigger = models.CharField(max_length=32, choices=_choices(AUTOMATION_TRIGGERS))
    keywords = models.JSONField(default=list, blank=True)  # list[str]
    keyword_match = models.CharField(
        max_length=16, choices=_choices(KEYWORD_MATCHES), default=KeywordMatch.EXACT
    )
    # Null applies the rule to every number; deleting the number deletes rules scoped to it.
    phone_number = models.ForeignKey(
        "whatsapp.PhoneNumber",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="automation_rules",
    )
    actions = models.JSONField(default=list, blank=True)
    cooldown_minutes = models.PositiveIntegerField(default=0)
    priority = models.IntegerField(default=0)
    stop_processing = models.BooleanField(default=False)
    run_count = models.PositiveIntegerField(default=0)
    last_triggered_at = models.DateTimeField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        indexes = [
            models.Index(
                fields=["workspace", "is_active", "trigger", "priority"],
                name="automations_rule_lookup_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.trigger})"


class BusinessHours(TenantScopedModel):
    """One per workspace. ``schedule`` is a list of ``{"day": 0-6, "start": "HH:MM",
    "end": "HH:MM"}`` in the workspace time zone; ``end < start`` runs overnight."""

    enabled = models.BooleanField(default=False)
    schedule = models.JSONField(default=list, blank=True)

    class Meta(TenantScopedModel.Meta):
        verbose_name_plural = "business hours"
        constraints = [
            models.UniqueConstraint(
                fields=["workspace"], name="automations_one_business_hours_per_workspace"
            ),
        ]

    def __str__(self) -> str:
        return f"Business hours for {self.workspace_id}"

    @property
    def time_zone(self) -> str:
        """Schedules are read in the workspace time zone."""
        return self.workspace.time_zone or DEFAULT_TIME_ZONE


class AutomationRun(TenantScopedModel):
    """The outcome of one matched rule for one inbound message.

    ``action_results`` holds one entry per action: ``index``, ``type``, ``status``
    (``succeeded``, ``failed`` or ``not_run``) and optional ``code``, ``message`` and
    ``message_id`` (the outbound message a send action queued).
    """

    class Status(models.TextChoices):
        SUCCEEDED = "succeeded"
        SKIPPED = "skipped"
        FAILED = "failed"

    rule = models.ForeignKey(AutomationRule, on_delete=models.CASCADE, related_name="runs")
    conversation = models.ForeignKey(
        "inbox.Conversation", on_delete=models.CASCADE, related_name="automation_runs"
    )
    message = models.ForeignKey(
        "inbox.Message", on_delete=models.CASCADE, related_name="automation_runs"
    )
    status = models.CharField(max_length=16, choices=_choices(AUTOMATION_RUN_STATUSES))
    detail = models.TextField(blank=True)
    action_results = models.JSONField(default=list, blank=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "message"], name="automations_run_unique_rule_message"
            ),
        ]
        indexes = [
            models.Index(
                fields=["rule", "conversation", "created_at"],
                name="automations_run_cooldown_idx",
            ),
            models.Index(
                fields=["workspace", "status", "created_at"], name="automations_run_ws_status_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"Run of {self.rule_id} for message {self.message_id} ({self.status})"


# --- Chatbot flows (docs/contracts/flows.md) -----------------------------------------------------


class Flow(TenantScopedModel):
    """A multi-step chatbot drawn on the canvas. ``draft_graph`` is edited freely; publishing
    copies it into an immutable :class:`FlowVersion`. The published start trigger is copied into
    ``trigger``/``keywords``/``keyword_match`` so inbound matching never parses graphs."""

    class Status(models.TextChoices):
        DRAFT = "draft"
        ACTIVE = "active"
        PAUSED = "paused"

    name = models.CharField(max_length=120)
    status = models.CharField(max_length=16, choices=_choices(FLOW_STATUSES), default=Status.DRAFT)
    # Null applies the flow to every number; deleting the number deletes flows scoped to it.
    phone_number = models.ForeignKey(
        "whatsapp.PhoneNumber",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="automation_flows",
    )
    draft_graph = models.JSONField(default=default_graph)
    published_version = models.ForeignKey(
        "FlowVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    trigger = models.CharField(  # noqa: DJ001 - null until the first publish (contract)
        max_length=32, choices=_choices(FLOW_TRIGGERS), null=True, blank=True
    )
    keywords = models.JSONField(default=list, blank=True)
    keyword_match = models.CharField(
        max_length=16, choices=_choices(KEYWORD_MATCHES), default="exact"
    )
    priority = models.IntegerField(default=0)
    session_timeout_minutes = models.PositiveIntegerField(default=1440)
    run_count = models.PositiveIntegerField(default=0)
    last_triggered_at = models.DateTimeField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        indexes = [
            models.Index(
                fields=["workspace", "status", "trigger", "priority"],
                name="automations_flow_lookup_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.status})"


class FlowVersion(TenantScopedModel):
    """A published graph. Never changed after it is created; sessions keep their version."""

    flow = models.ForeignKey(Flow, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    graph = models.JSONField()
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    published_at = models.DateTimeField(default=timezone.now)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["flow", "number"], name="automations_flow_version_unique_number"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.flow_id} v{self.number}"


class FlowSession(TenantScopedModel):
    """One customer's way through one flow version. At most one live session per conversation."""

    class Status(models.TextChoices):
        ACTIVE = "active"
        WAITING_REPLY = "waiting_reply"
        WAITING_TIMER = "waiting_timer"
        COMPLETED = "completed"
        HANDED_OVER = "handed_over"
        EXPIRED = "expired"
        REPLACED = "replaced"
        FAILED = "failed"

    class Source(models.TextChoices):
        TRIGGER = "trigger"
        RULE = "rule"
        TEST = "test"
        FLOW = "flow"

    LIVE_STATUSES = FLOW_LIVE_SESSION_STATUSES

    flow = models.ForeignKey(Flow, on_delete=models.CASCADE, related_name="sessions")
    version = models.ForeignKey(FlowVersion, on_delete=models.CASCADE, related_name="sessions")
    conversation = models.ForeignKey(
        "inbox.Conversation", on_delete=models.CASCADE, related_name="flow_sessions"
    )
    contact = models.ForeignKey(
        "contacts.Contact", on_delete=models.CASCADE, related_name="flow_sessions"
    )
    status = models.CharField(
        max_length=16, choices=_choices(FLOW_SESSION_STATUSES), default=Status.ACTIVE
    )
    source = models.CharField(
        max_length=16, choices=_choices(FLOW_SESSION_SOURCES), default=Source.TRIGGER
    )
    current_node = models.CharField(max_length=40, blank=True)
    variables = models.JSONField(default=dict, blank=True)
    retries = models.PositiveSmallIntegerField(default=0)
    wait_until = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["conversation"],
                condition=models.Q(status__in=FLOW_LIVE_SESSION_STATUSES),
                name="automations_one_live_flow_session_per_conversation",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "wait_until"], name="automations_flow_wait_idx"),
            models.Index(fields=["status", "expires_at"], name="automations_flow_expiry_idx"),
            models.Index(
                fields=["workspace", "flow", "created_at"], name="automations_flow_sessions_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"Session {self.pk} of {self.flow_id} ({self.status})"

    @property
    def is_live(self) -> bool:
        return self.status in FLOW_LIVE_SESSION_STATUSES


class FlowStepLog(TenantScopedModel):
    """What happened at one node. Unique per (session, node, trigger_key) so a redelivered
    webhook or a repeated timer tick runs nothing twice."""

    class Status(models.TextChoices):
        SUCCEEDED = "succeeded"
        WAITING = "waiting"
        SKIPPED = "skipped"
        FAILED = "failed"

    session = models.ForeignKey(FlowSession, on_delete=models.CASCADE, related_name="steps")
    node_id = models.CharField(max_length=40)
    node_type = models.CharField(max_length=32)
    status = models.CharField(max_length=16, choices=_choices(FLOW_STEP_STATUSES))
    detail = models.TextField(blank=True)
    message = models.ForeignKey(
        "inbox.Message", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    trigger_key = models.CharField(max_length=128)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["session", "node_id", "trigger_key"],
                name="automations_flow_step_unique_trigger",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.session_id}:{self.node_id} ({self.status})"
