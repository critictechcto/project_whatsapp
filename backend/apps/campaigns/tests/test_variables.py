import pytest

from apps.campaigns import variables
from apps.contacts.models import Contact
from apps.message_templates.models import MessageTemplate

BUTTON_TEMPLATE = [
    {"type": "HEADER", "format": "TEXT", "text": "Hello {{1}}"},
    {"type": "BODY", "text": "Hi {{1}}, the sale ends {{2}}."},
    {
        "type": "BUTTONS",
        "buttons": [
            {"type": "URL", "text": "Shop", "url": "https://shop.example.in/{{1}}"},
            {"type": "QUICK_REPLY", "text": "Stop promotions"},
            {"type": "PHONE_NUMBER", "text": "Call us", "phone_number": "+919800000000"},
            {"type": "COPY_CODE", "example": "SAVE10"},
        ],
    },
]


def source(value="x", kind="static", fallback=""):
    return {"source": kind, "value": value, "fallback": fallback}


def template(components, category=MessageTemplate.Category.MARKETING):
    return MessageTemplate(name="t", language="en", category=category, components=components)


def test_template_slots():
    slots = variables.template_slots(template(BUTTON_TEMPLATE))

    assert slots.body == 2
    assert slots.header == variables.HEADER_TEXT
    assert slots.buttons == {0: True, 1: False, 3: True}


def test_mapping_errors_report_missing_and_extra_values():
    mapping = {"body": [source()], "header": None, "buttons": {"2": source(), "1": source()}}

    errors = variables.mapping_errors(template(BUTTON_TEMPLATE), mapping)

    assert set(errors) == {"body", "header", "buttons"}
    assert "Button 2 takes no variable." in errors["buttons"]
    assert "Map a value for button 0." in errors["buttons"]
    assert "Map a value for button 3." in errors["buttons"]


def test_complete_mapping_has_no_errors():
    mapping = {
        "body": [source(), source()],
        "header": source(),
        "buttons": {"0": source(), "3": source()},
    }

    assert variables.mapping_errors(template(BUTTON_TEMPLATE), mapping) == {}


def test_header_rules():
    no_variable = template([{"type": "BODY", "text": "Sale is live."}])
    location = template(
        [{"type": "HEADER", "format": "LOCATION"}, {"type": "BODY", "text": "Visit us."}]
    )
    mapping = {"body": [], "header": source(), "buttons": {}}

    assert "header" in variables.mapping_errors(no_variable, mapping)
    assert "location" in variables.mapping_errors(location, mapping)["header"][0]


def test_blank_value_errors():
    mapping = {
        "header": source(""),
        "body": [source("name", "contact_field"), source(" "), source("", "attribute")],
        "buttons": {"0": source(""), "3": source("SAVE10")},
    }

    assert variables.blank_value_errors(mapping) == {
        "header": ["Fill in the header value."],
        "body": ["Fill in variable {{2}}.", "Fill in variable {{3}}."],
        "buttons": ["Fill in the value for button 0."],
    }
    assert variables.blank_value_errors({"header": None, "body": [source()], "buttons": {}}) == {}


def test_media_header_value_is_sent_as_a_link():
    image = template(
        [{"type": "HEADER", "format": "IMAGE"}, {"type": "BODY", "text": "Hi {{1}}, new arrivals."}]
    )
    params = {"body": ["Asha"], "header": "https://cdn.example.in/p.jpg", "buttons": {"0": "X"}}

    content = variables.template_content(image, params)

    assert content.header_param == {"link": "https://cdn.example.in/p.jpg"}
    assert content.body_params == ("Asha",)
    assert content.button_params == {0: "X"}


def test_authentication_templates_take_one_body_value():
    otp = template(
        [{"type": "BODY", "add_security_recommendation": True}],
        category=MessageTemplate.Category.AUTHENTICATION,
    )

    assert variables.template_slots(otp).body == 1


def test_resolve_value_uses_fallbacks_and_collapses_whitespace():
    contact = Contact(
        name="  Asha \n Rao ",
        phone_e164="+919812345678",
        email="",
        attributes={"city": "Pune", "tier": 3, "meta": {"a": 1}, "blank": "  "},
    )

    assert variables.resolve_value(source("name", "contact_field"), contact) == "Asha Rao"
    assert variables.resolve_value(source("email", "contact_field", "n/a"), contact) == "n/a"
    assert variables.resolve_value(source("tier", "attribute"), contact) == "3"
    assert variables.resolve_value(source("meta", "attribute", "none"), contact) == "none"
    assert variables.resolve_value(source("blank", "attribute"), contact) == ""
    assert variables.resolve_value(source("missing", "attribute"), contact) == ""
    assert variables.resolve_value(source("Diwali\tsale"), contact) == "Diwali sale"


def test_resolve_params_is_none_when_a_value_is_empty():
    contact = Contact(name="Asha", attributes={})
    mapping = {"body": [source("name", "contact_field")], "header": None, "buttons": {}}

    assert variables.resolve_params(mapping, contact) == {
        "body": ["Asha"],
        "header": None,
        "buttons": {},
    }
    mapping["buttons"] = {"0": source("code", "attribute")}
    assert variables.resolve_params(mapping, contact) is None


# --- Uploaded header files ------------------------------------------------------------------

IMAGE_TEMPLATE = [
    {"type": "HEADER", "format": "IMAGE"},
    {"type": "BODY", "text": "Hi {{1}}, new arrivals."},
]
ASSET_ID = "7d6f1c2a-3b4e-4f5a-8b6c-9d0e1f2a3b4c"


def test_media_source_maps_a_file_to_a_media_header():
    mapping = {"body": [source()], "header": source(ASSET_ID, "media"), "buttons": {}}

    assert variables.mapping_errors(template(IMAGE_TEMPLATE), mapping) == {}
    assert variables.header_media_id(mapping) == ASSET_ID


def test_media_header_without_a_file_is_explained():
    mapping = {"body": [source()], "header": None, "buttons": {}}

    assert variables.mapping_errors(template(IMAGE_TEMPLATE), mapping) == {
        "header": ["Add the picture, video or document for the header."]
    }


def test_only_media_headers_take_a_file():
    mapping = {
        "body": [source(), source()],
        "header": source(ASSET_ID, "media"),
        "buttons": {"0": source(), "3": source()},
    }

    assert variables.mapping_errors(template(BUTTON_TEMPLATE), mapping)["header"] == [
        "Only picture, video or document headers take a file."
    ]


def test_blank_media_source_asks_for_the_file():
    mapping = {"header": source("", "media"), "body": [], "buttons": {}}

    assert variables.blank_value_errors(mapping) == {
        "header": ["Add the picture, video or document for the header."]
    }


def test_resolve_params_leaves_the_file_out_of_each_recipient():
    contact = Contact(name="Asha", attributes={})
    mapping = {"body": [source("name", "contact_field")], "header": source(ASSET_ID, "media")}

    assert variables.resolve_params(mapping, contact) == {
        "body": ["Asha"],
        "header": None,
        "buttons": {},
    }


def test_template_content_passes_the_file():
    asset = object()

    content = variables.template_content(
        template(IMAGE_TEMPLATE), {"body": ["Asha"], "header": None}, header_media=asset
    )

    assert content.header_media is asset
    assert content.header_param is None


def test_attribute_keys_match_without_regard_to_case():
    # CSV imports store headers in lower case; campaigns saved "City" before the key picker.
    contact = Contact(attributes={"city": "Pune"})

    assert variables.resolve_value(source("City", "attribute", "your city"), contact) == "Pune"
    assert variables.resolve_value(source(" CITY ", "attribute"), contact) == "Pune"


COPY_CODE_TEMPLATE = [
    {"type": "BODY", "text": "Our sale is live."},
    {"type": "BUTTONS", "buttons": [{"type": "COPY_CODE", "example": "SAVE10"}]},
]


def test_template_slots_name_the_offer_code_button():
    assert variables.template_slots(template(COPY_CODE_TEMPLATE)).copy_code == 0
    assert variables.template_slots(template(BUTTON_TEMPLATE)).copy_code == 3


@pytest.mark.parametrize(
    ("code_source", "problem"),
    [
        (source("DIWALI26"), None),
        (source(""), None),  # a draft may leave it blank; launching asks for it
        (source("SAVE 10"), "The offer code can't contain spaces."),
        (source("A" * 16), None),  # Meta takes up to 20; the wizard caps typing at 15
        (source("A" * 21), "The offer code can have at most 20 characters."),
        # Each contact's own code, checked per recipient when sent.
        (source("coupon", "attribute", "WELCOME10"), None),
        (source("email", "contact_field", "WELCOME10"), None),
    ],
)
def test_offer_code_is_checked_when_fixed(code_source, problem):
    mapping = {"body": [], "header": None, "buttons": {"0": code_source}}

    errors = variables.mapping_errors(template(COPY_CODE_TEMPLATE), mapping)

    assert errors == ({"buttons": [problem]} if problem else {})


def test_offer_code_is_sent_as_the_coupon_code():
    params = variables.resolve_params(
        {"body": [], "header": None, "buttons": {"0": source("DIWALI26")}}, Contact(attributes={})
    )

    content = variables.template_content(template(COPY_CODE_TEMPLATE), params)

    assert content.button_params == {0: "DIWALI26"}


def test_unsupported_header_names_the_reason():
    product = template([{"type": "HEADER", "format": "PRODUCT"}, {"type": "BODY", "text": "Hi"}])

    errors = variables.mapping_errors(product, {"body": [], "header": None, "buttons": {}})

    assert errors["header"] == ["Templates with a product header can't be sent from UpChatz yet."]
