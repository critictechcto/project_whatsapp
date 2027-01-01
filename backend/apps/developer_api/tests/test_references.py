import threading
from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from apps.developer_api import services
from apps.developer_api.models import ApiRequest
from apps.inbox.models import Message
from apps.message_templates.models import MessageTemplate

from .conftest import URL, error, key_client, payload

pytestmark = pytest.mark.django_db


def test_the_same_reference_and_body_returns_the_first_result(api, template):
    first = api.post(URL, payload(), format="json")
    again = api.post(URL, payload(), format="json")
    assert first.status_code == again.status_code == 202
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["replayed"] is True
    assert first.json()["replayed"] is False
    assert Message.objects.count() == 1
    assert ApiRequest.objects.filter(outcome="accepted").count() == 1
    replay = ApiRequest.objects.get(outcome="replayed")
    assert replay.message_id == ApiRequest.objects.get(outcome="accepted").message_id


def test_another_key_of_the_same_workspace_gets_the_replay_too(api, workspace, user, template):
    from apps.developer_api import keys

    other = keys.create_key(workspace, name="Shop", created_by=user)
    first = api.post(URL, payload(), format="json")
    again = key_client(other.secret).post(URL, payload(), format="json")
    assert again.json()["id"] == first.json()["id"]
    assert Message.objects.count() == 1


def test_the_same_reference_with_another_body_is_a_conflict(api, template):
    assert api.post(URL, payload(), format="json").status_code == 202
    response = api.post(URL, payload(values=["Ravi", "Example Store"]), format="json")
    assert response.status_code == 409
    assert error(response)["code"] == "reference_conflict"
    assert Message.objects.count() == 1


def test_a_refused_request_does_not_use_up_its_reference(api, template):
    MessageTemplate.objects.filter(pk=template.pk).update(status=MessageTemplate.Status.PENDING)
    refused = api.post(URL, payload(), format="json")
    assert refused.status_code == 409
    assert ApiRequest.objects.get().outcome == "refused"

    MessageTemplate.objects.filter(pk=template.pk).update(status=MessageTemplate.Status.APPROVED)
    accepted = api.post(URL, payload(), format="json")
    assert accepted.status_code == 202
    assert accepted.json()["replayed"] is False


def test_references_are_per_workspace(api, template, other_workspace, user):
    """Another workspace's accepted reference neither blocks nor replays here."""
    ApiRequest.objects.create(
        workspace=other_workspace,
        outcome="accepted",
        reference="user-1001-welcome",
        reference_hash=services.reference_hash(other_workspace.pk, "user-1001-welcome"),
        body_hash="x",
    )
    response = api.post(URL, payload(), format="json")
    assert response.status_code == 202
    assert response.json()["replayed"] is False


def test_a_stripped_reference_still_blocks_a_second_send(api, template):
    first = api.post(URL, payload(), format="json").json()
    ApiRequest.objects.filter(pk=first["id"]).update(created_at=timezone.now() - timedelta(days=91))
    result = services.prune()
    assert result["stripped"] == 1
    row = ApiRequest.objects.get(pk=first["id"])
    assert row.stripped and row.reference == "" and row.phone_masked == ""
    assert row.reference_hash and row.body_hash and row.message_id

    again = api.post(URL, payload(), format="json")
    assert again.status_code == 202
    body = again.json()
    assert body["replayed"] is True and body["id"] == first["id"]
    assert body["reference"] == "user-1001-welcome"
    assert body["message_id"] == first["message_id"]
    assert Message.objects.count() == 1

    conflict = api.post(URL, payload(values=["Other", "Value"]), format="json")
    assert error(conflict)["code"] == "reference_conflict"


def test_after_a_year_the_reference_is_new(api, template):
    first = api.post(URL, payload(), format="json").json()
    ApiRequest.objects.filter(pk=first["id"]).update(
        created_at=timezone.now() - timedelta(days=366)
    )
    services.prune()
    assert not ApiRequest.objects.filter(pk=first["id"]).exists()
    again = api.post(URL, payload(), format="json")
    assert again.status_code == 202
    assert again.json()["replayed"] is False
    assert Message.objects.count() == 2


def test_the_reference_is_stored_scrambled(api, workspace, template):
    api.post(URL, payload(), format="json")
    row = ApiRequest.objects.get()
    assert row.reference_hash == services.reference_hash(workspace.pk, "user-1001-welcome")
    assert "user-1001-welcome" not in row.reference_hash
    assert services.reference_hash(workspace.pk, "a") != services.reference_hash("other", "a")


@pytest.mark.django_db(transaction=True)
def test_concurrent_duplicates_send_once(workspace, user, template):
    from apps.developer_api import keys

    new = keys.create_key(workspace, name="Website", created_by=user)
    barrier = threading.Barrier(4)
    results = []

    def worker():
        try:
            barrier.wait()
            response = key_client(new.secret).post(URL, payload(), format="json")
            results.append((response.status_code, response.json()))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert [status for status, _ in results] == [202] * 4
    assert len({body["id"] for _, body in results}) == 1
    assert sum(1 for _, body in results if not body["replayed"]) == 1
    assert Message.objects.filter(source="api").count() == 1
    assert ApiRequest.objects.filter(outcome="accepted").count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_different_bodies_one_wins_the_rest_conflict(workspace, user, template):
    from apps.developer_api import keys

    new = keys.create_key(workspace, name="Website", created_by=user)
    barrier = threading.Barrier(3)
    results = []

    def worker(index):
        try:
            barrier.wait()
            body = payload(values=[f"Name {index}", "Store"])
            response = key_client(new.secret).post(URL, body, format="json")
            results.append(response.status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(results) == [202, 409, 409]
    assert Message.objects.filter(source="api").count() == 1
