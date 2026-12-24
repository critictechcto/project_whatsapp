import pytest
from django.core.cache import cache

from apps.billing.cashfree import FakeCashfreeClient, override_cashfree_client
from apps.billing.plans import DEFAULT_PLANS, LEGACY_PLAN_SLUGS, ensure_default_plans
from apps.billing.razorpay import FakeRazorpayClient, override_razorpay_client

from .helpers import seed_razorpay_plans


@pytest.fixture(autouse=True)
def fake_razorpay(request):
    """Every billing test talks to the in-memory Razorpay; nothing reaches the network. With a
    database, a subscription charges the amount of the saved Razorpay plan (what a checkout
    snapshots), as Razorpay would."""
    fake = FakeRazorpayClient()
    if request.node.get_closest_marker("django_db") is not None:

        def saved_amount(plan_id):
            from apps.billing.models import RazorpayPlan

            saved = RazorpayPlan.objects.filter(pk=plan_id).values_list("amount_paise", flat=True)
            return saved[0] if saved else None

        fake.plan_amount_lookup = saved_amount
    with override_razorpay_client(fake):
        yield fake


@pytest.fixture(autouse=True)
def fake_cashfree():
    """Every billing test talks to the in-memory Cashfree; nothing reaches the network."""
    fake = FakeCashfreeClient()
    with override_cashfree_client(fake):
        yield fake


@pytest.fixture(autouse=True)
def _razorpay_plan_ids(settings):
    """Test Razorpay plan ids (``plan_test_<slug>_<interval>``) for the current plans and the
    retired ones (existing legacy subscriptions still map through them)."""
    slugs = (*(spec["slug"] for spec in DEFAULT_PLANS), *LEGACY_PLAN_SLUGS)
    settings.RAZORPAY_PLAN_IDS = {
        slug: {"monthly": f"plan_test_{slug}_monthly", "annual": f"plan_test_{slug}_annual"}
        for slug in slugs
    }


@pytest.fixture(autouse=True)
def _default_plans(request, _razorpay_plan_ids):
    """Transactional tests elsewhere flush the migration-seeded plans; restore them. Their
    Razorpay plans are saved as already fetched; tests about fetching delete the copies."""
    marker = request.node.get_closest_marker("django_db")
    if marker is None:
        return
    request.getfixturevalue("transactional_db" if marker.kwargs.get("transaction") else "db")
    ensure_default_plans()
    seed_razorpay_plans()


@pytest.fixture(autouse=True)
def _clear_cache():
    """Failed Razorpay plan fetches are cached; never carry them into another test."""
    cache.clear()
    yield
    cache.clear()
