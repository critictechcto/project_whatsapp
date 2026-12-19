import logging

import pytest
from django.urls import include, path

from common.admin_path import admin_mount_path


def _view(request): ...


ROUTES = [
    path("api/v1/", include([])),
    path("pay/return/<uuid:link>/", _view),
    path("healthz/", _view),
]
PRIVATE = "admin/x7Kq-planted_9"


@pytest.mark.parametrize("raw", [PRIVATE, f"/{PRIVATE}/", "  //admin//x7Kq-planted_9//  "])
@pytest.mark.parametrize("private", [True, False])
def test_usable_path_is_normalised(raw, private, caplog):
    assert admin_mount_path(raw, private=private, urlpatterns=ROUTES) == f"{PRIVATE}/"
    assert not caplog.records


def test_default_path_is_for_development_only(caplog):
    assert admin_mount_path("admin/", private=False, urlpatterns=ROUTES) == "admin/"
    assert not caplog.records
    for raw in ("", "  ", "/", "admin", "admin/", "/Admin//"):
        caplog.clear()
        assert admin_mount_path(raw, private=True, urlpatterns=ROUTES) is None
        (record,) = caplog.records
        assert record.levelno == logging.WARNING
        assert "The Django admin is off" in record.getMessage()


@pytest.mark.parametrize(
    "raw",
    [
        "admin/planted?x=1",
        "admin/planted value",
        "admin/<planted>",
        "admin/../planted",
        '"admin/planted"',
        "https://app.upchatz.test/admin/planted",
        "admin/plant%65d",
        "admin/plantéd",
        "admin/planted" + "x" * 200,
        # Overlaps: inside another route, or around it.
        "api/v1/planted",
        "api",
        "pay",
        "pay/return/planted",
        "healthz",
        "static/planted",
        "ws/planted",
    ],
)
def test_unusable_path_leaves_the_admin_out_without_logging_it(raw, caplog):
    assert admin_mount_path(raw, private=True, urlpatterns=ROUTES) is None
    (record,) = caplog.records
    assert "The Django admin is off" in record.getMessage()
    assert "plant" not in record.getMessage()


def test_sibling_of_an_existing_route_is_fine():
    assert admin_mount_path("api/private", private=True, urlpatterns=ROUTES) == "api/private/"
