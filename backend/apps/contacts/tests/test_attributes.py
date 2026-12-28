"""Contact attribute keys for pickers, and the case-insensitive attribute lookup."""

import pytest
from django.urls import reverse

from apps.contacts import services
from apps.contacts.factories import ContactFactory
from common.roles import Role

pytestmark = pytest.mark.django_db

ATTRIBUTE_KEYS = reverse("contacts:contact-attribute-keys")


def test_attribute_keys_lists_each_key_once_sorted(auth_client, workspace, other_workspace):
    ContactFactory(workspace=workspace, attributes={"city": "Pune", "plan": "gold"})
    ContactFactory(workspace=workspace, attributes={"city": "Agra", "Order Id": "7"})
    ContactFactory(workspace=workspace, attributes={})
    ContactFactory(workspace=other_workspace, attributes={"secret": "x"})

    response = auth_client(Role.VIEWER).get(ATTRIBUTE_KEYS)

    assert response.status_code == 200, response.content
    assert response.json() == {"keys": ["city", "Order Id", "plan"]}


def test_attribute_keys_skip_attributes_that_are_not_objects(auth_client, workspace):
    ContactFactory(workspace=workspace, attributes=["not", "an", "object"])
    ContactFactory(workspace=workspace, attributes={"city": "Pune"})

    response = auth_client(Role.VIEWER).get(ATTRIBUTE_KEYS)

    assert response.json() == {"keys": ["city"]}


def test_attribute_keys_are_capped(workspace):
    ContactFactory(
        workspace=workspace,
        attributes={f"key{n:03d}": n for n in range(services.MAX_ATTRIBUTE_KEYS + 5)},
    )

    keys = services.attribute_keys(workspace)

    assert len(keys) == services.MAX_ATTRIBUTE_KEYS
    assert keys[0] == "key000"


@pytest.mark.parametrize(
    ("attributes", "key", "value"),
    [
        ({"city": "Pune"}, "city", "Pune"),
        ({"city": "Pune"}, "City", "Pune"),
        ({"city": "Pune"}, " CITY ", "Pune"),
        ({"City": "Agra", "city": "Pune"}, "City", "Agra"),  # an exact match wins
        ({"city": "Pune"}, "town", None),
        (None, "city", None),
        (["city"], "city", None),
    ],
)
def test_attribute_value(attributes, key, value):
    assert services.attribute_value(attributes, key) == value
