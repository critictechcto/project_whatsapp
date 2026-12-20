from datetime import timedelta

import pytest
from celery import _state as celery_state
from django.utils import timezone

from apps.accounts.factories import UserFactory
from apps.payments.testing import fake_payments  # noqa: F401  (fixture for every app's tests)
from apps.tenants.factories import MembershipFactory, WorkspaceFactory
from apps.tenants.models import Membership
from apps.whatsapp.client import override_client
from apps.whatsapp.client.fake import FakeGraphClient
from common.roles import Role
from common.testing import make_api_client


@pytest.fixture(autouse=True)
def _celery_results_readable():
    """Tasks that ran in threads can leave Celery's "never wait for a result inside a
    task" flag on: it is global, and overlapping tasks restore it in the wrong order.
    The next test to call ``.get()`` would then fail."""
    celery_state._set_task_join_will_block(False)


@pytest.fixture
def api_client():
    """Unauthenticated client."""
    return make_api_client()


@pytest.fixture
def user(db):
    return UserFactory()


@pytest.fixture
def workspace(db, user):
    """Workspace owned by ``user``."""
    workspace = WorkspaceFactory(created_by=user)
    MembershipFactory(workspace=workspace, user=user, role=Role.OWNER)
    return workspace


@pytest.fixture
def other_workspace(db):
    """A workspace ``user`` does not belong to."""
    workspace = WorkspaceFactory()
    MembershipFactory(workspace=workspace, role=Role.OWNER)
    return workspace


@pytest.fixture
def auth_client(db, user, workspace):
    """Factory for JWT clients scoped to a workspace via X-Workspace-ID.

    - ``auth_client()`` → the ``user`` fixture, owner of ``workspace``
    - ``auth_client(Role.AGENT)`` → a new member of ``workspace`` with that role
    - ``auth_client(workspace=other_workspace)`` → a new owner of another workspace
    - ``auth_client(Role.ADMIN, user=some_user)`` → that user, given that role
    """
    default_user, default_workspace = user, workspace

    def make(role: str = Role.OWNER, *, user=None, workspace=None):
        workspace = workspace or default_workspace
        if user is None:
            is_default_owner = role == Role.OWNER and workspace == default_workspace
            user = default_user if is_default_owner else UserFactory()
        Membership.objects.update_or_create(workspace=workspace, user=user, defaults={"role": role})
        return make_api_client(user, workspace)

    return make


@pytest.fixture
def fake_graph():
    """Shared FakeGraphClient returned by every get_client() call during the test."""
    fake = FakeGraphClient()
    with override_client(fake):
        yield fake


@pytest.fixture
def email_verification_on(settings):
    """Accounts created in the test must confirm their email; make one older for an exempt one."""
    settings.EMAIL_VERIFICATION_REQUIRED_FROM = (timezone.now() - timedelta(days=1)).isoformat()
