"""Admin pages for promo codes, written for an owner who isn't technical: plain words, rupees and
India time. Imported by ``admin.py``."""

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.actions import delete_selected
from django.contrib.admin.utils import unquote
from django.contrib.admin.widgets import AdminIntegerFieldWidget
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join

from . import prices, promo_codes
from .invoices import INDIA_TZ, format_inr
from .models import (
    PROMO_PERCENT_MAX,
    PROMO_PERCENT_MESSAGE,
    PROMO_PERCENT_MIN,
    Plan,
    PromoCode,
    PromoRedemption,
    normalise_promo_code,
)
from .promo_codes import PromoStatus

NOT_SET = "-"
# Rows shown on a code's own page; "See all uses" leads to the rest.
RECENT_ROWS = 50
LOCKED_NOTE = (
    "This code has been used, or a customer has started paying with it. Its name and percentage "
    "can't be changed any more, and it can't be deleted. For another offer, create a new code "
    "instead and turn this one off."
)
NOT_DELETED_NOTE = (
    "Nothing was deleted. A code that has been used, or that a customer has started paying with, "
    "can only be turned off: {}."
)
PREVIEW_NOTE = (
    "The code lowers the first month only, for customers who pay once for a month. The following "
    "months cost the full price."
)
TURN_OFF_HELP = "Customers can't start a new payment with it. You can turn it on again later."
TURN_ON_HELP = "Customers can use it again, within its dates and limit."


def rupees(field: str, label: str):
    """An admin column showing the paise in ``field`` as rupees; "-" when there is nothing."""

    @admin.display(description=label, ordering=field)
    def column(self, obj) -> str:
        value = getattr(obj, field)
        return format_inr(value) if value else NOT_SET

    return column


def _table(headings: tuple[str, ...], rows: list[tuple]) -> str:
    head = format_html_join("", "<th>{}</th>", ((heading,) for heading in headings))
    body = format_html_join(
        "",
        "<tr>{}</tr>",
        ((format_html_join("", "<td>{}</td>", ((cell,) for cell in row)),) for row in rows),
    )
    return format_html("<table><thead><tr>{}</tr></thead><tbody>{}</tbody></table>", head, body)


def _payments_table(rows) -> str:
    """Redemptions or orders: both have the workspace, plan and the three amounts."""
    return _table(
        ("Workspace", "Plan", "Full price", "Discount", "Amount paid", "Date (India time)"),
        [
            (
                _workspace_name(row.workspace),
                row.plan.name,
                format_inr(row.list_price_paise),
                format_inr(row.discount_paise),
                format_inr(row.amount_paise),
                f"{paid_at.astimezone(INDIA_TZ):%d %b %Y, %H:%M}",
            )
            for row, paid_at in rows
        ],
    )


def _workspace_name(workspace) -> str:
    return workspace.name if workspace is not None else "(deleted)"


class PromoCodeTextField(forms.CharField):
    """Normalises before validating, so ``welcome`` is found to exist as ``WELCOME``."""

    def to_python(self, value):
        return normalise_promo_code(super().to_python(value))


class PlansField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj: Plan) -> str:
        return obj.name if obj.is_active else f"{obj.name} (not on sale)"


class PromoCodeForm(forms.ModelForm):
    percent_off = forms.IntegerField(
        min_value=PROMO_PERCENT_MIN,
        max_value=PROMO_PERCENT_MAX,
        widget=AdminIntegerFieldWidget,
        help_text=PromoCode._meta.get_field("percent_off").help_text,
        error_messages=dict.fromkeys(("invalid", "min_value", "max_value"), PROMO_PERCENT_MESSAGE),
    )
    plans = PlansField(
        queryset=Plan.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=PromoCode._meta.get_field("plans").help_text,
    )

    class Meta:
        model = PromoCode
        fields = (
            "code",
            "percent_off",
            "plans",
            "valid_from",
            "valid_until",
            "max_uses",
            "is_active",
            "note",
        )
        field_classes = {"code": PromoCodeTextField}

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if "plans" in self.fields:
            plans = Plan.objects.filter(is_active=True)
            if not self.instance._state.adding:
                chosen = self.instance.plans.values_list("pk", flat=True)
                plans = plans | Plan.objects.filter(pk__in=list(chosen))
            self.fields["plans"].queryset = plans.order_by("sort_order", "slug")
        if "max_uses" in self.fields:
            message = "Enter 1 or more, or leave it empty for no limit."
            self.fields["max_uses"].error_messages.update(invalid=message, min_value=message)

    def clean(self):
        cleaned = super().clean()
        starts, ends = cleaned.get("valid_from"), cleaned.get("valid_until")
        if starts and ends and ends <= starts:
            self.add_error("valid_until", "The end must be after the start.")
        self._check_minimum_amount(cleaned)
        return cleaned

    def _check_minimum_amount(self, cleaned: dict) -> None:
        # A used code's percentage is shown without a form field.
        percent = cleaned.get("percent_off") or self.instance.percent_off
        if not percent or "percent_off" in self.errors or "plans" in self.errors:
            return
        for row in promo_codes.preview(percent, cleaned.get("plans") or ()):
            if row.price is not None and not row.price.chargeable:
                self.add_error(
                    "percent_off" if "percent_off" in self.fields else "plans",
                    f"The first month of the {row.plan.name} plan would cost "
                    f"{format_inr(row.price.amount_paise)}. Razorpay can't take payments below "
                    f"{format_inr(promo_codes.MIN_AMOUNT_PAISE)}.",
                )


class PromoStatusFilter(admin.SimpleListFilter):
    title = "status"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return PromoStatus.choices

    def queryset(self, request, queryset):
        return queryset.filter(status=self.value()) if self.value() else queryset


@admin.register(PromoCode)
class PromoCodeAdmin(admin.ModelAdmin):
    form = PromoCodeForm
    list_display = ("code", "percent", "plan_names", "status", "uses", "valid_from", "valid_until")
    list_filter = (PromoStatusFilter, "plans")
    search_fields = ("code", "note")
    actions = ("turn_off", "turn_on")
    list_per_page = 50

    # --- What the page shows ---

    def get_queryset(self, request):
        return promo_codes.with_admin_state(super().get_queryset(request)).prefetch_related("plans")

    def get_object(self, request, object_id, from_field=None):
        obj = super().get_object(request, object_id, from_field)
        if obj is not None and request.method == "POST":
            # Wait for checkouts of this code, then look again: the first order locks its fields.
            # Django handles POSTs of the change and delete pages in a transaction.
            PromoCode.objects.select_for_update().filter(pk=obj.pk).first()
            obj = super().get_object(request, object_id, from_field)
        return obj

    def get_fieldsets(self, request, obj=None):
        the_code = {"fields": ("code", "percent_off", "plans")}
        if obj is not None and obj.is_locked:
            the_code["description"] = LOCKED_NOTE
        fieldsets = [
            ("The code", the_code),
            ("Dates and limit", {"fields": ("valid_from", "valid_until", "max_uses")}),
            ("On or off", {"fields": ("is_active",)}),
            ("For you", {"fields": ("note",)}),
        ]
        if obj is not None:
            fieldsets += [
                ("What customers pay", {"fields": ("price_preview",), "description": PREVIEW_NOTE}),
                ("Uses", {"fields": ("status", "uses", "recent_uses", "paid_not_counted")}),
            ]
        return fieldsets

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        shown = ("price_preview", "status", "uses", "recent_uses", "paid_not_counted")
        return ("code", "percent_off", *shown) if obj.is_locked else shown

    def has_delete_permission(self, request, obj=None) -> bool:
        if obj is not None and not getattr(obj, "is_deletable", True):
            return False
        return super().has_delete_permission(request, obj)

    # --- Columns and page sections ---

    @admin.display(description="Percent off", ordering="percent_off")
    def percent(self, obj: PromoCode) -> str:
        return f"{obj.percent_off}%"

    @admin.display(description="Plans")
    def plan_names(self, obj: PromoCode) -> str:
        return ", ".join(plan.name for plan in obj.plans.all()) or "All plans on sale"

    @admin.display(description="Status", ordering="status")
    def status(self, obj: PromoCode) -> str:
        return PromoStatus(obj.status).label

    @admin.display(description="Uses", ordering="use_count")
    def uses(self, obj: PromoCode) -> str:
        if obj.max_uses is None:
            return f"{obj.use_count} (no limit)"
        return f"{obj.use_count} of {obj.max_uses}"

    @admin.display(description="First month")
    def price_preview(self, obj: PromoCode) -> str:
        # The saved values: after a form error ``obj`` carries what was typed.
        saved = PromoCode.objects.get(pk=obj.pk)
        rate = prices.gst_rate_percent()
        headings = ("Plan", "Full price", "Discount", "First month")
        if rate:
            headings += (f"First month with {rate}% GST",)
        rows = []
        for row in promo_codes.preview(saved.percent_off, saved.plans.all()):
            if row.price is None:
                cells = (row.plan.name, row.problem, NOT_SET, NOT_SET, NOT_SET)
            else:
                cells = (
                    row.plan.name,
                    format_inr(row.price.list_price_paise),
                    format_inr(row.price.discount_paise),
                    format_inr(row.price.subtotal_paise),
                    format_inr(row.price.amount_paise),
                )
            rows.append(cells[: len(headings)])
        if not rows:
            return "None of this code's plans is on sale, so nobody can use it now."
        return _table(headings, rows)

    @admin.display(description="Who used it")
    def recent_uses(self, obj: PromoCode) -> str:
        uses = PromoRedemption.objects.filter(promo_code=obj).select_related("workspace", "plan")
        rows = [(use, use.redeemed_at) for use in uses[:RECENT_ROWS]]
        if not rows:
            return "Nobody yet."
        return format_html(
            '{}<p><a href="{}?promo_code__id__exact={}">See all uses</a></p>',
            _payments_table(rows),
            reverse("admin:billing_promoredemption_changelist"),
            obj.pk,
        )

    @admin.display(description="Paid, but not counted")
    def paid_not_counted(self, obj: PromoCode) -> str:
        orders = (
            promo_codes.paid_without_use()
            .filter(promo_code=obj)
            .select_related("workspace", "plan")
            .order_by("-paid_at")
        )
        rows = [(order, order.paid_at) for order in orders[:RECENT_ROWS]]
        if not rows:
            return "None."
        return format_html(
            "{}<p>These customers paid an older reduced price after they had already used a promo "
            "code. They got the plan they paid for.</p>",
            _payments_table(rows),
        )

    # --- Saving: stay on the page, so the prices can be checked ---

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        extra = {"show_save_and_continue": False, **(extra_context or {})}
        if request.method == "POST":
            # Fetch missing prices now: the page saves while it holds the code's lock.
            promo_codes.load_prices()
        elif object_id is not None:
            obj = self.get_object(request, unquote(object_id))
            if obj is not None and self.has_change_permission(request, obj):
                extra.update(self._switch(obj))
        return super().changeform_view(request, object_id, form_url, extra)

    @staticmethod
    def _switch(obj: PromoCode) -> dict:
        name = "off" if obj.is_active else "on"
        return {
            "switch_url": reverse(f"admin:billing_promocode_turn_{name}", args=(obj.pk,)),
            "switch_label": f"Turn this code {name}",
            "switch_help": TURN_OFF_HELP if obj.is_active else TURN_ON_HELP,
        }

    def response_add(self, request, obj, post_url_continue=None):
        self._stay_on_page(request)
        return super().response_add(request, obj, post_url_continue)

    def response_change(self, request, obj):
        self._stay_on_page(request)
        return super().response_change(request, obj)

    @staticmethod
    def _stay_on_page(request) -> None:
        if "_addanother" not in request.POST:
            request.POST = request.POST.copy()
            request.POST["_continue"] = "1"

    # --- On and off ---

    def get_urls(self):
        def view(is_active: bool):
            def switch(request, object_id):
                return self._switch_view(request, object_id, is_active)

            return self.admin_site.admin_view(switch)

        return [
            path("<uuid:object_id>/turn-off/", view(False), name="billing_promocode_turn_off"),
            path("<uuid:object_id>/turn-on/", view(True), name="billing_promocode_turn_on"),
            *super().get_urls(),
        ]

    def _switch_view(self, request, object_id, is_active: bool):
        obj = PromoCode.objects.filter(pk=object_id).first()
        if obj is None:
            return self._get_obj_does_not_exist_redirect(request, self.opts, str(object_id))
        if not self.has_change_permission(request, obj):
            raise PermissionDenied
        if request.method == "POST":
            self._set_active(request, PromoCode.objects.filter(pk=obj.pk), is_active)
        return HttpResponseRedirect(reverse("admin:billing_promocode_change", args=(obj.pk,)))

    def _set_active(self, request, queryset, is_active: bool) -> None:
        name = "on" if is_active else "off"
        with transaction.atomic():
            codes = list(
                PromoCode.objects.select_for_update()
                .filter(pk__in=list(queryset.values_list("pk", flat=True)))
                .exclude(is_active=is_active)
                .order_by("pk")
            )
            for code in codes:
                code.is_active = is_active
                code.save(update_fields=["is_active", "updated_at"])
                self.log_change(request, code, f"Turned {name}.")
        if codes:
            text = f"Turned {name}: {', '.join(sorted(code.code for code in codes))}."
            if not is_active:
                text += " A customer who is already on the payment screen can still finish paying."
            self.message_user(request, text, messages.SUCCESS)
        else:
            self.message_user(request, f"Already {name}. Nothing changed.", messages.INFO)

    @admin.action(description="Turn off selected promo codes", permissions=("change",))
    def turn_off(self, request, queryset) -> None:
        self._set_active(request, queryset, False)

    @admin.action(description="Turn on selected promo codes", permissions=("change",))
    def turn_on(self, request, queryset) -> None:
        self._set_active(request, queryset, True)

    def get_actions(self, request):
        actions = super().get_actions(request)
        if "delete_selected" in actions:
            _, name, description = actions["delete_selected"]
            actions["delete_selected"] = (_delete_unused, name, description)
        return actions


def _delete_unused(modeladmin, request, queryset):
    """Django's bulk delete, refused with a clear message when a selected code must be kept."""
    kept = sorted(queryset.filter(is_deletable=False).values_list("code", flat=True))
    if kept:
        text = NOT_DELETED_NOTE.format(", ".join(kept))
        modeladmin.message_user(request, text, messages.ERROR)
        return None
    return delete_selected(modeladmin, request, queryset)


@admin.register(PromoRedemption)
class PromoRedemptionAdmin(admin.ModelAdmin):
    """View only: uses are written when a payment is confirmed."""

    list_display = (
        "workspace_name",
        "promo_code",
        "plan",
        "full_price",
        "discount",
        "amount_paid",
        "redeemed_at",
    )
    list_filter = (("promo_code", admin.RelatedOnlyFieldListFilter), "plan")
    list_select_related = ("workspace", "promo_code", "plan")
    search_fields = ("promo_code__code", "workspace__name", "billing_order__order_id")
    date_hierarchy = "redeemed_at"
    fields = (*list_display, "billing_order")
    full_price = rupees("list_price_paise", "Full price")
    discount = rupees("discount_paise", "Discount")
    amount_paid = rupees("amount_paise", "Amount paid")

    @admin.display(description="Workspace", ordering="workspace__name")
    def workspace_name(self, obj: PromoRedemption) -> str:
        return _workspace_name(obj.workspace)

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
