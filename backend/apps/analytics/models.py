from django.conf import settings
from django.db import models

from common.models import TenantScopedModel


class AlertSeen(TenantScopedModel):
    """A member opened the page of an alert that lasts only until it is seen (``alerts.py``), such
    as a finished campaign with many failures. ``key`` is the alert's ``seen_key``; ``created_at``
    is when it was first seen. Read and written only by the alerts endpoints."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=128)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user", "key"], name="analytics_alert_seen_unique"
            ),
        ]

    def __str__(self) -> str:
        return f"Alert {self.key} seen by {self.user_id}"
