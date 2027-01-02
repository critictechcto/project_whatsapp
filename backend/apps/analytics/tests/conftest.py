import pytest
from django.core.cache import cache

from apps.inbox.factories import ConversationFactory

from .helpers import NOW


@pytest.fixture(autouse=True)
def _clear_report_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def frozen(time_machine):
    time_machine.move_to(NOW, tick=False)
    return NOW


@pytest.fixture
def client(frozen, auth_client):
    """The workspace owner, with the clock frozen on 2026-03-15 IST."""
    return auth_client()


@pytest.fixture
def conversation(workspace):
    return ConversationFactory(workspace=workspace)


@pytest.fixture(autouse=True)
def _verified_emails():
    """Users made by the factories have an unconfirmed email, which is an alert of its own
    (``email_not_verified``). Confirm every new user, so the alert tests see only what they set up;
    ``test_alerts_stage2`` unconfirms one where it checks that alert."""
    from django.contrib.auth import get_user_model
    from django.db.models.signals import post_save
    from django.utils import timezone

    user_model = get_user_model()

    def confirm(sender, instance, created, **kwargs):
        if created and instance.email_verified_at is None:
            instance.email_verified_at = timezone.now()
            user_model.objects.filter(pk=instance.pk).update(
                email_verified_at=instance.email_verified_at
            )

    post_save.connect(confirm, sender=user_model, weak=False, dispatch_uid="analytics-tests-verify")
    yield
    post_save.disconnect(sender=user_model, dispatch_uid="analytics-tests-verify")


@pytest.fixture(autouse=True)
def _alerts_uncached(settings):
    """The alert tests change data between requests; ``test_alerts`` checks the cache itself."""
    settings.ANALYTICS_ALERTS_CACHE_SECONDS = 0
