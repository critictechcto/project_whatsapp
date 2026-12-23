"""Money on paper for promo codes: GST on and off, the invoice row and PDF, and what renewal
emails say (docs/contracts/billing-promo-codes.md)."""

from datetime import timedelta

import pytest
from django.core import mail
from django.db import IntegrityError, connection, transaction

from apps.billing import invoice_pdf, promo_codes, services
from apps.billing.models import BillingOrder, BillingProfile, Invoice, Subscription
from apps.billing.tasks import send_renewal_reminder_email

from .helpers import (
    KARNATAKA_PROFILE,
    MAHARASHTRA_PROFILE,
    charge_prices_without_gst,
    make_promo,
    make_razorpay_prepaid_active,
    pay_order,
    set_monthly_charge,
    start_promo_order,
)

pytestmark = pytest.mark.django_db

CHECK = "/api/v1/billing/promo-codes/check/"
CHECKOUT = "/api/v1/billing/subscription/checkout/"
INVOICES = "/api/v1/billing/invoices/"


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
def profile(workspace):
    return BillingProfile.objects.create(workspace=workspace, **MAHARASHTRA_PROFILE)


@pytest.fixture
def gst_on(settings):
    """GST on, and a Complete month at 1,200.00 + 18%."""
    settings.BILLING_GST_ENABLED = True
    set_monthly_charge("complete", 141600)


def pdf_text(invoice) -> str:
    """The text drawn on the page, in order; the PDF is rendered uncompressed for this."""
    from reportlab import rl_config

    compression, ascii85 = rl_config.pageCompression, rl_config.useA85
    rl_config.pageCompression = rl_config.useA85 = 0
    try:
        content = invoice_pdf.render(invoice).decode("latin-1")
    finally:
        rl_config.pageCompression, rl_config.useA85 = compression, ascii85
    drawn = [line.rsplit(") Tj", 1)[0] for line in content.splitlines() if ") Tj" in line]
    text = " ".join(line.split("(", 1)[1] for line in drawn)
    return text.replace("\\(", "(").replace("\\)", ")")


@pytest.mark.parametrize(
    ("buyer", "taxes"),
    [(KARNATAKA_PROFILE, (9072, 9072, 0)), (MAHARASHTRA_PROFILE, (0, 0, 18144))],
    ids=["same state", "other state"],
)
def test_gst_is_added_to_the_discounted_price(auth_client, workspace, gst_on, buyer, taxes):
    BillingProfile.objects.create(workspace=workspace, **buyer)
    make_promo(percent_off=16)  # 120000 - 19200 = 100800
    body = {
        "plan_id": "complete",
        "interval": "monthly",
        "payment_mode": "one_time",
        "promo_code": "HELLO",
    }

    quote = auth_client().post(CHECK, {"code": "HELLO"}, format="json").json()
    session = auth_client().post(CHECKOUT, body, format="json").json()
    pay_order(session["order_id"])

    assert quote["plans"][-1] == {
        "plan_id": "complete",
        "list_price_paise": 120000,
        "discount_paise": 19200,
        "price_paise": 100800,
        "amount_paise": 100800 + sum(taxes),
    }
    assert session["amount_paise"] == 100800 + sum(taxes)
    assert session["description"] == (
        "Complete plan for one month: ₹1,008 + 18% GST with promo code HELLO"
    )
    invoice = Invoice.objects.get(workspace=workspace)
    assert (invoice.cgst_paise, invoice.sgst_paise, invoice.igst_paise) == taxes
    assert (invoice.list_price_paise, invoice.discount_paise, invoice.subtotal_paise) == (
        120000,
        19200,
        100800,
    )
    assert invoice.total_paise == session["amount_paise"]


@pytest.mark.parametrize("state", ["27", "29"])
def test_the_invoice_repeats_the_orders_amounts_for_odd_prices(settings, state):
    """``breakdown_for_total`` can be a paisa off; the order's own subtotal never is."""
    settings.BILLING_GST_ENABLED = True
    gst_args = {"buyer_state_code": state, "seller_state_code": "29", "rate_percent": 18}

    for price in range(100001, 100400, 7):
        quoted = promo_codes.discounted_price(price, 7, buyer_state_code=state)
        order = BillingOrder(
            list_price_paise=price,
            discount_paise=quoted.discount_paise,
            amount_paise=quoted.amount_paise,
        )
        amounts = promo_codes.invoice_amounts(order, gst_args=gst_args)

        assert amounts == promo_codes.InvoiceAmounts(quoted.gst, price, quoted.discount_paise)


@pytest.mark.parametrize("price", [100001, 120000, 149950, 99999, 104853])
@pytest.mark.parametrize(
    ("rate_before", "state_before", "rate_after", "state_after"),
    [(18, "27", 18, "29"), (18, "29", 18, "27"), (0, "27", 18, "27"), (18, "29", 0, "29")],
)
def test_the_invoice_adds_up_when_gst_changed_before_payment(
    settings, price, rate_before, state_before, rate_after, state_after
):
    settings.BILLING_GST_ENABLED = bool(rate_before)
    quoted = promo_codes.discounted_price(price, 7, buyer_state_code=state_before)
    order = BillingOrder(
        list_price_paise=price,
        discount_paise=quoted.discount_paise,
        amount_paise=quoted.amount_paise,
    )

    amounts = promo_codes.invoice_amounts(
        order,
        gst_args={
            "buyer_state_code": state_after,
            "seller_state_code": "29",
            "rate_percent": rate_after,
        },
    )

    assert amounts.gst.total_paise == quoted.amount_paise
    assert amounts.list_price_paise - amounts.discount_paise == amounts.gst.subtotal_paise
    assert amounts.discount_paise > 0
    if rate_before == rate_after:  # only the state changed: the customer's own prices stay
        assert (amounts.list_price_paise, amounts.discount_paise) == (price, order.discount_paise)
    if rate_after == 0:
        assert amounts.gst.tax_paise == 0


@pytest.mark.parametrize("gst_at_payment", [True, False])
def test_a_gst_change_before_payment_still_fulfils(workspace, profile, settings, gst_at_payment):
    settings.BILLING_GST_ENABLED = not gst_at_payment
    make_promo()
    order_id = start_promo_order(workspace)
    settings.BILLING_GST_ENABLED = gst_at_payment

    assert pay_order(order_id)

    invoice = Invoice.objects.get(workspace=workspace)
    assert invoice.total_paise == BillingOrder.objects.get(order_id=order_id).amount_paise
    assert bool(invoice.igst_paise) is gst_at_payment


def test_the_database_refuses_a_discount_that_does_not_add_up(workspace, profile):
    make_promo()
    pay_order(start_promo_order(workspace))

    for fields in ({"discount_paise": 1}, {"list_price_paise": None}, {"list_price_paise": 5}):
        with pytest.raises(IntegrityError), transaction.atomic():
            Invoice.objects.update(**fields)


def test_the_invoice_api_and_pdf_show_the_discount(auth_client, workspace, profile, gst_on):
    make_promo(percent_off=16)
    pay_order(start_promo_order(workspace))

    [row] = auth_client().get(INVOICES).json()["results"]
    text = pdf_text(Invoice.objects.get())

    assert (row["list_price_paise"], row["discount_paise"], row["promo_code"]) == (
        120000,
        19200,
        "HELLO",
    )
    position = 0
    for part in (
        "INR 1,200.00",
        "Discount (HELLO)",
        "- INR 192.00",
        "Subtotal",
        "INR 1,008.00",
        "IGST (18%)",
        "INR 181.44",
        "Total",
        "INR 1,189.44",
    ):
        assert part in text[position:], (part, text)
        position = text.index(part, position) + len(part)


def test_the_pdf_without_gst_shows_the_subtotal_too(workspace, profile):
    make_promo()
    pay_order(start_promo_order(workspace))

    text = pdf_text(Invoice.objects.get())

    for part in ("INR 1,999.00", "Discount (HELLO) - INR 299.85 Subtotal INR 1,699.15 Total"):
        assert part in text, text
    assert "No GST was charged" in text


def test_an_invoice_without_a_code_looks_as_before(auth_client, workspace, profile):
    pay_order(start_promo_order(workspace, code=""))

    [row] = auth_client().get(INVOICES).json()["results"]
    text = pdf_text(Invoice.objects.get())

    assert (row["list_price_paise"], row["discount_paise"], row["promo_code"]) == (None, 0, "")
    assert (row["subtotal_paise"], row["total_paise"]) == (199900, 199900)
    assert "INR 1,999.00 Total INR 1,999.00" in text
    assert "Discount" not in text


@pytest.mark.parametrize("table", ["billing_billingorder", "billing_invoice"])
def test_code_from_before_the_migration_can_still_insert(table):
    """During a deploy the old code doesn't name the new columns, so each must be nullable or
    have a database default."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s "
            "AND is_nullable = 'NO' AND column_default IS NULL",
            [table],
        )
        required = {name for (name,) in cursor.fetchall()}

    assert required
    assert required.isdisjoint(
        {"promo_code", "promo_code_id", "discount_percent", "list_price_paise", "discount_paise"}
    )


def test_renewal_reminders_never_mention_a_price_or_the_code(
    workspace, profile, django_capture_on_commit_callbacks
):
    make_promo()
    pay_order(start_promo_order(workspace))
    end = Subscription.objects.get(workspace=workspace).current_period_end

    with django_capture_on_commit_callbacks(execute=True):
        services.send_renewal_reminders(now=end - timedelta(days=7))

    assert mail.outbox
    for message in mail.outbox:
        html = "".join(str(alternative[0]) for alternative in message.alternatives)
        text = (message.subject + message.body + html).lower()
        assert not any(
            word in text for word in ("₹", "inr ", "promo", "discount", "hello", "1,699")
        )


def test_a_broker_outage_drops_no_other_reminder(
    workspace, user, profile, monkeypatch, django_capture_on_commit_callbacks
):
    end = make_razorpay_prepaid_active(workspace, days_left=30).current_period_end
    tried = []

    def delay(subscription_id, email, key):
        tried.append(email)
        raise ConnectionError("broker down")

    monkeypatch.setattr(send_renewal_reminder_email, "delay", delay)

    with django_capture_on_commit_callbacks(execute=True):
        assert services.send_renewal_reminders(now=end - timedelta(days=7)) == 1

    assert sorted(tried) == sorted([user.email, profile.email])
