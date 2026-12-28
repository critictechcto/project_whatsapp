"""Which templates UpChatz can send (``send_problem``) and the offer code of copy-code buttons."""

import pytest
from rest_framework.exceptions import ValidationError

from apps.message_templates import services, validators
from apps.message_templates.factories import MessageTemplateFactory
from apps.message_templates.models import MessageTemplate

from .conftest import flatten

pytestmark = pytest.mark.django_db

Status = MessageTemplate.Status
BODY = {"type": "BODY", "text": "Big sale this week."}


def approved(*components, category="MARKETING"):
    return MessageTemplateFactory(
        status=Status.APPROVED, category=category, components=list(components)
    )


@pytest.mark.parametrize(
    ("components", "words"),
    [
        (
            [BODY, {"type": "CAROUSEL", "cards": [{"components": []}]}],
            "Carousel",
        ),
        (
            [
                {"type": "HEADER", "format": "IMAGE"},
                {"type": "LIMITED_TIME_OFFER", "limited_time_offer": {"has_expiration": True}},
                BODY,
                {"type": "BUTTONS", "buttons": [{"type": "COPY_CODE", "example": "SAVE10"}]},
            ],
            "Limited-time offer",
        ),
        (
            [BODY, {"type": "BUTTONS", "buttons": [{"type": "MPM", "text": "View items"}]}],
            "Multi-product",
        ),
        (
            [BODY, {"type": "BUTTONS", "buttons": [{"type": "CATALOG", "text": "View catalog"}]}],
            "Catalog",
        ),
        (
            [
                {"type": "HEADER", "format": "PRODUCT"},
                BODY,
                {"type": "BUTTONS", "buttons": [{"type": "SPM", "text": "View"}]},
            ],
            "product header",
        ),
        ([{"type": "HEADER", "format": "LOCATION"}, BODY], "location header"),
    ],
)
def test_unsupported_templates_have_a_reason(components, words):
    template = approved(*components)

    problem = services.send_problem(template)

    assert problem is not None
    assert words.lower() in problem.lower()
    assert "can't be sent from UpChatz" in problem


@pytest.mark.parametrize(
    "components",
    [
        [BODY],
        [{"type": "HEADER", "format": "IMAGE"}, BODY],
        [{"type": "HEADER", "format": "TEXT", "text": "Hi {{1}}"}, BODY],
        [{"type": "HEADER", "text": "No format given"}, BODY],
        [BODY, {"type": "BUTTONS", "buttons": [{"type": "COPY_CODE", "example": "SAVE10"}]}],
        [BODY, {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "Yes"}]}],
    ],
)
def test_supported_templates_have_no_problem(components):
    assert services.send_problem(approved(*components)) is None


def test_lowercase_types_from_meta_are_recognised():
    template = approved(BODY, {"type": "buttons", "buttons": [{"type": "mpm", "text": "View"}]})

    assert services.send_problem(template) is not None


def test_build_send_components_refuses_unsupported_templates():
    template = approved({"type": "HEADER", "format": "LOCATION"}, BODY)

    with pytest.raises(ValidationError) as exc_info:
        services.build_send_components(template, header_param={"latitude": 12.9, "longitude": 77.6})

    assert exc_info.value.detail["template_id"] == [services.LOCATION_HEADER_PROBLEM]


def test_copy_code_index():
    template = approved(
        BODY,
        {
            "type": "BUTTONS",
            "buttons": [
                {"type": "QUICK_REPLY", "text": "Stop"},
                {"type": "COPY_CODE", "example": "SAVE10"},
            ],
        },
    )

    assert services.copy_code_index(template) == 1
    assert services.copy_code_index(approved(BODY)) is None


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("DIWALI26", None),
        ("A" * 15, None),
        ("", "Enter the offer code."),
        ("   ", "Enter the offer code."),
        (None, "Enter the offer code."),
        ("A" * 16, "The offer code can have at most 15 characters."),
        ("SAVE 10", "The offer code can't contain spaces."),
        ("SAVE\n10", "The offer code can't contain spaces."),
    ],
)
def test_coupon_code_error(code, error):
    assert validators.coupon_code_error(code) == error


def test_build_send_components_checks_the_offer_code():
    template = approved(
        BODY, {"type": "BUTTONS", "buttons": [{"type": "COPY_CODE", "example": "SAVE10"}]}
    )

    with pytest.raises(ValidationError) as exc_info:
        services.build_send_components(template, button_params={0: "C" * 21})

    # Meta's coupon templates take up to 20 characters: a contact's own stored code may be longer
    # than the 15 a seller can type.
    assert flatten(exc_info.value.detail) == [
        "Button 0: The offer code can have at most 20 characters."
    ]
    assert services.build_send_components(template, button_params={0: "C" * 20})
    payload = services.build_send_components(template, button_params={0: "SAVE10"})
    assert payload["components"] == [
        {
            "type": "button",
            "sub_type": "copy_code",
            "index": "0",
            "parameters": [{"type": "coupon_code", "coupon_code": "SAVE10"}],
        }
    ]


def test_coupon_code_error_takes_the_send_limit():
    assert validators.coupon_code_error("C" * 18) == (
        "The offer code can have at most 15 characters."
    )
    assert validators.coupon_code_error("C" * 18, max_length=20) is None
