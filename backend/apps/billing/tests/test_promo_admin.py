"""The admin pages the owner uses to make promo codes and see their uses."""

import re
from datetime import datetime, timedelta
from html import unescape

import pytest
from django.contrib.admin.models import LogEntry
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags

from apps.accounts.factories import UserFactory
from apps.billing.invoices import INDIA_TZ
from apps.billing.models import (
    BillingOrder,
    Invoice,
    Plan,
    PromoCode,
    PromoHold,
    PromoRedemption,
    RazorpayPlan,
)
from apps.billing.razorpay import RazorpayError

from .helpers import (
    charge_prices_without_gst,
    make_promo,
    pay_order,
    paying_workspace,
    set_monthly_charge,
    start_promo_order,
)

pytestmark = pytest.mark.django_db

LIST = reverse("admin:billing_promocode_changelist")
ADD = reverse("admin:billing_promocode_add")
USES = reverse("admin:billing_promoredemption_changelist")
ORDERS = reverse("admin:billing_billingorder_changelist")
PERCENT_MESSAGE = "Enter a whole number from 1 to 90, without a percent sign."


@pytest.fixture(autouse=True)
def _pay_once_and_promo_codes_on(settings):
    """Pay once and promo codes are off for customers (billing-paid-trial.md); their kept code is
    tested with both switched back on."""
    settings.BILLING_PAY_ONCE_ENABLED = True
    settings.BILLING_PROMO_CODES_ENABLED = True


@pytest.fixture(autouse=True)
def _razorpay_without_gst(settings):
    charge_prices_without_gst(settings)


@pytest.fixture
def owner(client):
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    return client


def page(promo) -> str:
    return reverse("admin:billing_promocode_change", args=[promo.pk])


def form(**fields) -> dict:
    data = {
        "code": "WELCOME",
        "percent_off": "12",
        "valid_from_0": "",
        "valid_from_1": "",
        "valid_until_0": "",
        "valid_until_1": "",
        "max_uses": "",
        "is_active": "on",
        "note": "",
        "_save": "Save",
    }
    return {name: value for name, value in {**data, **fields}.items() if value is not None}


def text_of(response) -> str:
    assert response.status_code == 200, response.content
    spaced = response.content.decode().replace("<", " <")  # or table cells run together
    return re.sub(r"\s+", " ", unescape(strip_tags(spaced)))


def errors(response) -> dict:
    assert response.status_code == 200
    return dict(response.context["adminform"].form.errors)


# --- Making a code --------------------------------------------------------------------------


def test_the_menu_uses_plain_names(owner):
    text = text_of(owner.get(reverse("admin:app_list", args=["billing"])))

    assert "Promo codes" in text
    assert "Promo code uses" in text


def test_the_add_page_suggests_no_percentage_and_explains_itself(owner):
    response = owner.get(ADD)
    text = text_of(response)

    assert response.context["adminform"].form["percent_off"].value() is None
    for part in ("The code", "Dates and limit", "On or off", "Private note", "India time."):
        assert part in text
    assert "What customers pay" not in text
    # The only numbers about percentages are the allowed ends.
    assert set(re.findall(r"\d+(?= ?%)|(?<=from )\d+|(?<=to )\d+(?=,)", text)) == {"1", "90"}
    for jargon in ("paise", "slug", "FK", "regex"):
        assert jargon not in text
    content = response.content.decode()
    assert "style=" not in content.split('id="content-main"')[1]
    assert content.count("Growth") == 0  # only plans on sale


def test_saving_a_new_code_shows_the_resulting_prices(owner):
    response = owner.post(
        ADD,
        form(code=" welcome ", plans=["seller"], max_uses="50", note="Instagram"),
        follow=True,
    )

    promo = PromoCode.objects.get()
    assert response.redirect_chain[-1][0] == page(promo)
    assert (promo.code, promo.percent_off, promo.max_uses, promo.note) == (
        "WELCOME",
        12,
        50,
        "Instagram",
    )
    text = text_of(response)
    assert "Seller ₹1,499 ₹179.88 ₹1,319.12" in text
    assert "The following months cost the full price." in text
    assert "with 18% GST" not in text
    assert "0 of 50" in text
    assert "Nobody yet." in text


def test_the_preview_adds_gst_when_it_is_on(owner, settings):
    settings.BILLING_GST_ENABLED = True
    set_monthly_charge("complete", 141600)
    promo = make_promo(percent_off=16, plans=["complete"])

    text = text_of(owner.get(page(promo)))

    assert "First month with 18% GST" in text
    assert "Complete ₹1,200 ₹192 ₹1,008 ₹1,189.44" in text


def test_the_preview_is_refreshed_by_a_save(owner):
    promo = make_promo("WELCOME", plans=["seller"])

    response = owner.post(page(promo), form(percent_off="50", plans=["complete"]), follow=True)

    assert response.redirect_chain[-1][0] == page(promo)
    assert "Complete ₹1,999 ₹999.50 ₹999.50" in text_of(response)


def test_the_pages_work_while_razorpay_is_down(owner, fake_razorpay):
    RazorpayPlan.objects.filter(plan_id="seller").delete()
    Plan.objects.filter(slug="marketer").update(razorpay_plan_id_monthly="bad id")
    fake_razorpay.fail_with = RazorpayError("down", status_code=502)

    response = owner.post(ADD, form(), follow=True)
    text = text_of(response)

    assert "Seller Razorpay couldn't be reached. Reload in a minute." in text
    assert "Marketer This plan has no monthly price." in text
    assert "Complete ₹1,999" in text
    fake_razorpay.fail_with = None
    cache.clear()
    assert "Seller ₹1,499" in text_of(owner.get(page(PromoCode.objects.get())))


def test_a_code_for_retired_plans_says_nobody_can_use_it(owner):
    promo = make_promo(plans=["growth"])

    text = text_of(owner.get(page(promo)))

    assert "None of this code's plans is on sale" in text
    assert "Growth (not on sale)" in text


@pytest.mark.parametrize("typed", ["0", "91", "-5", "12.5", "12%", "ten"])
def test_only_whole_percentages_in_range_are_accepted(owner, typed):
    assert errors(owner.post(ADD, form(percent_off=typed))) == {"percent_off": [PERCENT_MESSAGE]}


def test_the_percentage_is_required(owner):
    assert list(errors(owner.post(ADD, form(percent_off="")))) == ["percent_off"]


@pytest.mark.parametrize("typed", ["welcome", "WELCOME", " Welcome "])
def test_an_existing_code_is_refused_in_any_case(owner, typed):
    make_promo("WELCOME")

    assert errors(owner.post(ADD, form(code=typed))) == {
        "code": ["You already have this promo code. Capital and small letters count as the same."]
    }


@pytest.mark.parametrize("typed", ["AB", "TWO WORDS", "10%"])
def test_a_malformed_code_is_explained(owner, typed):
    assert errors(owner.post(ADD, form(code=typed))) == {
        "code": ["Use 3 to 32 letters, numbers, - or _, without spaces."]
    }


@pytest.mark.parametrize("typed", ["0", "-1", "x"])
def test_the_limit_must_be_positive(owner, typed):
    assert errors(owner.post(ADD, form(max_uses=typed))) == {
        "max_uses": ["Enter 1 or more, or leave it empty for no limit."]
    }


@pytest.mark.parametrize("end", ["2027-01-10", "2027-01-09"])
def test_the_end_must_come_after_the_start(owner, end):
    data = form(
        valid_from_0="2027-01-10",
        valid_from_1="10:00",
        valid_until_0=end,
        valid_until_1="10:00",
    )

    assert errors(owner.post(ADD, data)) == {"valid_until": ["The end must be after the start."]}


def test_dates_are_india_time(owner):
    owner.post(ADD, form(valid_from_0="2027-01-10", valid_from_1="00:00"))

    start = PromoCode.objects.get().valid_from
    assert start == datetime(2027, 1, 10, tzinfo=INDIA_TZ)


def test_a_percentage_that_goes_below_one_rupee_is_refused(owner):
    set_monthly_charge("seller", 500)

    body = errors(owner.post(ADD, form(percent_off="90")))

    assert body == {
        "percent_off": [
            "The first month of the Seller plan would cost ₹0.50. Razorpay can't take payments "
            "below ₹1."
        ]
    }
    assert owner.post(ADD, form(percent_off="90", plans=["complete"])).status_code == 302


def test_a_wrong_value_on_a_saved_code_keeps_the_page_working(owner):
    promo = make_promo("WELCOME", plans=["seller"])

    response = owner.post(page(promo), form(percent_off="500"))

    assert errors(response) == {"percent_off": [PERCENT_MESSAGE]}
    assert "Seller ₹1,499 ₹224.85 ₹1,274.15" in text_of(response)


# --- Used codes -----------------------------------------------------------------------------


def _ordered(promo):
    start_promo_order(paying_workspace(), promo.code)
    PromoHold.objects.all().delete()


def _held(promo):
    PromoHold.objects.create(
        workspace=paying_workspace(),
        promo_code=promo,
        expires_at=timezone.now() + timedelta(minutes=5),
    )


def _used(promo):
    pay_order(start_promo_order(paying_workspace(), promo.code))


@pytest.mark.parametrize("touch", [_ordered, _held, _used])
def test_a_code_in_use_keeps_its_name_and_percentage(owner, touch):
    promo = make_promo("WELCOME")
    touch(promo)

    shown = owner.get(page(promo))
    owner.post(page(promo), form(code="OTHER", percent_off="90", max_uses="9", plans=["seller"]))

    text = text_of(shown)
    assert "create a new code instead" in text
    assert 'name="percent_off"' not in shown.content.decode()
    assert "deletelink" not in shown.content.decode()
    promo.refresh_from_db()
    assert (promo.code, promo.percent_off) == ("WELCOME", 15)
    assert (promo.max_uses, [plan.pk for plan in promo.plans.all()]) == (9, ["seller"])


@pytest.mark.parametrize("touch", [_ordered, _held, _used])
def test_a_code_in_use_cant_be_deleted(owner, touch):
    promo = make_promo("WELCOME")
    unused = make_promo("UNUSED")
    touch(promo)

    single = owner.post(reverse("admin:billing_promocode_delete", args=[promo.pk]), {"post": "yes"})
    bulk = owner.post(
        LIST,
        {"action": "delete_selected", "_selected_action": [promo.pk, unused.pk], "post": "yes"},
        follow=True,
    )

    assert single.status_code == 403
    assert "Nothing was deleted." in text_of(bulk)
    assert "can only be turned off: WELCOME." in text_of(bulk)
    assert PromoCode.objects.count() == 2


def test_an_unused_code_can_be_deleted(owner):
    promo = make_promo()
    second = make_promo("SECOND")

    assert "deletelink" in owner.get(page(promo)).content.decode()
    owner.post(reverse("admin:billing_promocode_delete", args=[promo.pk]), {"post": "yes"})
    owner.post(LIST, {"action": "delete_selected", "_selected_action": [second.pk], "post": "yes"})

    assert not PromoCode.objects.exists()


def test_a_dead_order_unlocks_the_fields_but_still_blocks_deleting(owner):
    promo = make_promo("WELCOME")
    _ordered(promo)
    BillingOrder.objects.update(status="failed")

    content = owner.get(page(promo)).content.decode()

    assert 'name="percent_off"' in content
    assert "deletelink" not in content


def test_the_only_plan_of_a_code_cant_be_deleted(owner):
    plan = Plan.objects.create(slug="special", name="Special")
    promo = make_promo(plans=["special"])
    url = reverse("admin:billing_plan_delete", args=[plan.pk])

    assert owner.post(url, {"post": "yes"}).status_code == 403
    promo.plans.clear()
    assert owner.post(url, {"post": "yes"}).status_code == 302


# --- On and off -----------------------------------------------------------------------------


def test_the_button_turns_a_code_off_and_on(owner):
    promo = make_promo("WELCOME")
    off = reverse("admin:billing_promocode_turn_off", args=[promo.pk])
    on = reverse("admin:billing_promocode_turn_on", args=[promo.pk])
    content = owner.get(page(promo)).content.decode()
    assert f'action="{off}"' in content
    assert 'value="Turn this code off"' in content

    owner.get(off)  # only a button press changes anything
    promo.refresh_from_db()
    assert promo.is_active is True

    response = owner.post(off, follow=True)
    promo.refresh_from_db()
    assert promo.is_active is False
    assert "Turned off: WELCOME." in text_of(response)
    assert 'value="Turn this code on"' in response.content.decode()
    assert LogEntry.objects.get().change_message == "Turned off."

    owner.post(on)
    promo.refresh_from_db()
    assert promo.is_active is True


def test_the_list_actions_turn_codes_off_and_on(owner):
    codes = [make_promo("ONE"), make_promo("TWO"), make_promo("THREE", is_active=False)]
    selected = {"_selected_action": [code.pk for code in codes]}

    off = owner.post(LIST, {"action": "turn_off", **selected}, follow=True)
    assert "Turned off: ONE, TWO." in text_of(off)
    assert not PromoCode.objects.filter(is_active=True).exists()
    again = owner.post(LIST, {"action": "turn_off", **selected}, follow=True)
    assert "Already off. Nothing changed." in text_of(again)

    owner.post(LIST, {"action": "turn_on", **selected})
    assert PromoCode.objects.filter(is_active=True).count() == 3


def test_the_button_needs_permission_and_an_existing_code(client, owner):
    promo = make_promo()
    off = reverse("admin:billing_promocode_turn_off", args=[promo.pk])
    gone = off.replace(str(promo.pk), "00000000-0000-0000-0000-000000000000")
    assert owner.post(gone).status_code == 302

    client.force_login(UserFactory(is_staff=True))
    assert client.post(off).status_code == 403
    client.logout()
    assert client.post(off).status_code == 302
    promo.refresh_from_db()
    assert promo.is_active is True


# --- The list -------------------------------------------------------------------------------


def test_the_list_shows_status_and_uses(owner):
    now = timezone.now()
    make_promo("ACTIVE1", max_uses=50)
    make_promo("LATER", valid_from=now + timedelta(days=1), plans=["seller", "complete"])
    make_promo("GONE", valid_until=now - timedelta(days=1))
    make_promo("OFF1", is_active=False, valid_until=now - timedelta(days=1))
    _used(make_promo("FULL", max_uses=1))
    _used(make_promo("FREE"))

    response = owner.get(LIST)
    rows = {
        promo.code: (
            response.context["cl"].model_admin.status(promo),
            response.context["cl"].model_admin.uses(promo),
            response.context["cl"].model_admin.plan_names(promo),
        )
        for promo in response.context["cl"].result_list
    }

    every = "All plans on sale"
    assert rows == {
        "ACTIVE1": ("Active", "0 of 50", every),
        "LATER": ("Scheduled", "0 (no limit)", "Seller, Complete"),
        "GONE": ("Expired", "0 (no limit)", every),
        "OFF1": ("Off", "0 (no limit)", every),
        "FULL": ("Used up", "1 of 1", every),
        "FREE": ("Active", "1 (no limit)", every),
    }
    for status, codes in {
        "active": {"ACTIVE1", "FREE"},
        "scheduled": {"LATER"},
        "expired": {"GONE"},
        "used_up": {"FULL"},
        "off": {"OFF1"},
    }.items():
        found = owner.get(LIST, {"status": status}).context["cl"].result_list
        assert {promo.code for promo in found} == codes
    found = owner.get(LIST, {"q": "later"}).context["cl"].result_list
    assert [promo.code for promo in found] == ["LATER"]


def test_the_list_takes_the_same_queries_for_any_number_of_codes(
    owner, django_assert_max_num_queries
):
    make_promo("CODE0", plans=["seller"])
    with CaptureQueriesContext(connection) as one:
        owner.get(LIST)
    for number in range(1, 12):
        make_promo(f"CODE{number}", plans=["seller", "complete"])

    with django_assert_max_num_queries(len(one)):
        assert owner.get(LIST).status_code == 200


# --- Uses, orders and invoices --------------------------------------------------------------


def test_uses_are_listed_in_rupees_and_cant_be_changed(owner):
    promo = make_promo("WELCOME")
    _used(promo)
    use = PromoRedemption.objects.get()
    PromoRedemption.objects.update(redeemed_at=datetime(2027, 1, 10, 1, 30, tzinfo=INDIA_TZ))
    detail = reverse("admin:billing_promoredemption_change", args=[use.pk])

    for url in (page(promo), USES):
        text = text_of(owner.get(url))
        for part in ("Blue Lotus Sarees", "Complete", "₹1,999", "₹299.85", "₹1,699.15"):
            assert part in text, (url, part)
    assert "10 Jan 2027, 01:30" in text_of(owner.get(page(promo)))
    assert "₹1,699.15" in text_of(owner.get(detail))
    assert owner.get(USES, {"promo_code__id__exact": promo.pk}).status_code == 200
    assert owner.get(reverse("admin:billing_promoredemption_add")).status_code == 403
    assert owner.post(detail, {"plan": "seller"}).status_code == 403
    delete = reverse("admin:billing_promoredemption_delete", args=[use.pk])
    assert owner.post(delete, {"post": "yes"}).status_code == 403


def test_a_use_of_a_deleted_workspace_is_still_shown(owner):
    promo = make_promo()
    workspace = paying_workspace()
    pay_order(start_promo_order(workspace))
    delete = reverse("admin:tenants_workspace_delete", args=[workspace.pk])

    assert owner.post(delete, {"post": "yes"}).status_code == 302

    assert "(deleted)" in text_of(owner.get(USES))
    assert "(deleted)" in text_of(owner.get(page(promo)))


def test_payments_that_did_not_count_as_a_use_are_visible(owner):
    promo = make_promo()
    workspace = paying_workspace()
    counted = start_promo_order(workspace, plan="seller")
    extra = start_promo_order(workspace, plan="complete")
    pay_order(counted)
    assert "Paid, but not counted: None." in text_of(owner.get(page(promo)))
    pay_order(extra)

    text = text_of(owner.get(page(promo)))
    assert "after they had already used a promo code" in text
    assert "1 (no limit)" in text
    found = owner.get(ORDERS, {"promo": "not_counted"}).context["cl"].result_list
    assert [order.order_id for order in found] == [extra]
    for order_id, answer in ((counted, "Counted as a use"), (extra, "not counted as a use")):
        order = BillingOrder.objects.get(order_id=order_id)
        detail = text_of(owner.get(reverse("admin:billing_billingorder_change", args=[order.pk])))
        assert answer in detail


def test_orders_and_invoices_show_the_code_and_prices_in_rupees(owner):
    promo = make_promo("WELCOME")
    _used(promo)
    pay_order(start_promo_order(paying_workspace("Plain Buyer"), code=""))
    order = BillingOrder.objects.get(promo_code=promo)
    invoice = Invoice.objects.get(promo_code="WELCOME")

    for url in (
        ORDERS,
        reverse("admin:billing_billingorder_change", args=[order.pk]),
        reverse("admin:billing_invoice_changelist"),
        reverse("admin:billing_invoice_change", args=[invoice.pk]),
    ):
        text = text_of(owner.get(url))
        for part in ("WELCOME", "₹1,999", "₹299.85", "₹1,699.15"):
            assert part in text, (url, part)
        assert "169915" not in text
    with_code = owner.get(ORDERS, {"promo": "yes"}).context["cl"].result_list
    without = owner.get(ORDERS, {"promo": "no"}).context["cl"].result_list
    assert ([row.pk for row in with_code], len(without)) == ([order.pk], 1)
    for name in ("billingorder", "invoice"):
        assert owner.get(reverse(f"admin:billing_{name}_add")).status_code == 200
