"""Developer API Celery tasks."""

from celery import shared_task

from . import services


@shared_task(name="developer_api.prune_refused_requests")
def prune_refused_requests() -> int:
    """Delete refused requests older than ``services.REFUSED_RETENTION`` (accepted ones stay:
    they hold references and permission evidence)."""
    return services.prune_refused()
