"""Two resend requests for the same campaign at the same moment, each on its own connection
(PostgreSQL): the source row lock makes one wait, and it returns the first one's draft."""

import threading

import pytest
from django.db import connection
from django.utils import timezone

from apps.billing import entitlements
from apps.campaigns import resend
from apps.campaigns.factories import CampaignFactory, CampaignRecipientFactory
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.contacts.factories import ContactFactory
from apps.contacts.models import Contact

pytestmark = pytest.mark.django_db(transaction=True)

ROUNDS = 3


def race(*calls) -> list:
    """Run the calls at the same moment, each on its own connection; results (or exceptions)."""
    barrier = threading.Barrier(len(calls))
    results: list = [None] * len(calls)

    def run(index, call):
        try:
            barrier.wait(timeout=10)
            results[index] = call()
        except Exception as exc:
            results[index] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=item) for item in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads)
    return results


def test_two_requests_at_once_make_one_draft(number, template, user, monkeypatch):
    # A transactional test may have flushed the seeded plans; the plan check is tested elsewhere.
    monkeypatch.setattr(entitlements, "has_feature", lambda workspace, feature: True)
    for _ in range(ROUNDS):
        source = CampaignFactory(
            phone_number=number,
            template=template,
            status=Campaign.Status.COMPLETED,
            completed_at=timezone.now(),
        )
        for _ in range(3):
            CampaignRecipientFactory(
                campaign=source,
                contact=ContactFactory(
                    workspace=source.workspace,
                    marketing_opt_in_status=Contact.OptInStatus.OPTED_IN,
                ),
                status=CampaignRecipient.Status.FAILED,
                error_code="130429",
            )

        def click(source=source):
            return resend.create_draft(source, None, actor=user)

        results = race(click, click, click)

        assert not [result for result in results if isinstance(result, Exception)], results
        assert sorted(created for _, created in results) == [False, False, True]
        assert len({draft.pk for draft, _ in results}) == 1
        assert Campaign.objects.filter(resent_from=source).count() == 1
