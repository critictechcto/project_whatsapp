"""Resend to failed contacts (docs/contracts/campaign-resend.md).

A finished or cancelled campaign's failed recipients can be sent the campaign again in a NEW draft:
the same template, number and values (variable mapping, header file, offer code) for the failed
contacts that resending can help, as individual contacts (``audience.contact_ids``). Nothing is sent
here: the member reviews the draft and launches it, and the normal launch (``services.launch``)
checks the plan, consent, template, number and header file again. The source campaign and its
recipients are only read, never changed.

Who is left out (one reason each, in this order):

- ``opted_out``: the contact has opted out now;
- ``unconfirmed``: UpChatz couldn't confirm the message wasn't sent (``network_unknown``,
  ``invalid_response``), so it may have been delivered;
- ``cannot_help``: Meta's per-person codes where sending again gives the same error
  (:data:`CANNOT_HELP_CODES`);
- ``not_opted_in``: a marketing template and no recorded marketing opt-in;
- ``invalid``: the contact has no WhatsApp id;
- ``already_resent``: the contact is in an earlier resend of this campaign that sent it, is sending
  it, or is a draft not launched yet (:func:`_resent_contact_ids`);
- ``wait_24_hours``: Meta's per-user marketing limit (131049) less than 24 hours ago;
- ``over_limit``: more than :data:`MAX_RESEND_CONTACTS` contacts; the first ones by contact id
  are included, and a later resend picks up the rest.

Everyone else is included. Codes that need a fix first (:data:`FIX_FIRST`: payment, template,
values, account, number, connection, file, plan) are included with that note.

Double sends: creating takes a row lock on the source campaign, and an open draft already made
for the same source and code is returned instead of a second one. Contacts in any other resend of
the source (launched, or a draft) are left out as ``already_resent``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from django.db.models import Case, CharField, Count, Max, Q, QuerySet, Value, When
from django.utils import timezone

from apps.contacts.models import Contact
from apps.message_templates import services as template_services
from apps.message_templates.models import MessageTemplate
from common.exceptions import Conflict

from . import services
from .models import Campaign, CampaignRecipient

CampaignStatus = Campaign.Status
RecipientStatus = CampaignRecipient.Status

# Campaigns whose failed contacts can be resent: nothing is left to send.
RESENDABLE_STATUSES = frozenset(
    {CampaignStatus.COMPLETED, CampaignStatus.FAILED, CampaignStatus.CANCELLED}
)
# ``audience.contact_ids`` takes at most this many (``serializers.MAX_AUDIENCE_IDS``).
MAX_RESEND_CONTACTS = 5000
NAME_PREFIX = "Resend: "
# The dashboard's campaign name is at most 120 characters.
MAX_NAME_LENGTH = 120

MARKETING_LIMIT_WAIT = timedelta(hours=24)

# UpChatz couldn't confirm whether these went out (apps.inbox.tasks): they may have been delivered.
UNCONFIRMED_CODES = frozenset({"network_unknown", "invalid_response"})

# Meta's per-person codes where sending the same message again gives the same error. The help
# guide's "Can I resend? No" entries that no fix on the seller's side changes (failedMessages.ts).
CANNOT_HELP_CODES = frozenset(
    {
        "131026",  # not on WhatsApp, or can't get messages
        "131050",  # the customer stopped marketing messages from the business
        "130472",  # part of a Meta experiment
        "131021",  # sent to the business's own number
        "130497",  # the account can't message people in this country
        "1026",  # the customer's WhatsApp can't show this kind of message
    }
)

# Codes whose cause the seller fixes first; included with the note of their group.
FIX_PAYMENT = "payment"
FIX_TEMPLATE = "template"
FIX_VALUES = "values"
FIX_ACCOUNT = "account"
FIX_NUMBER = "number"
FIX_CONNECTION = "connection"
FIX_FILE = "file"
FIX_PLAN = "plan"
FIX_GROUPS = (
    FIX_PAYMENT,
    FIX_TEMPLATE,
    FIX_VALUES,
    FIX_ACCOUNT,
    FIX_NUMBER,
    FIX_CONNECTION,
    FIX_FILE,
    FIX_PLAN,
)
FIX_FIRST: dict[str, str] = {
    "131042": FIX_PAYMENT,
    **dict.fromkeys(
        ("132001", "132005", "132007", "132015", "132016", "131066", "template_not_approved"),
        FIX_TEMPLATE,
    ),
    **dict.fromkeys(
        (
            "132000",
            "132012",
            "131009",
            "131008",
            "100",
            "135000",
            "invalid_parameters",
            "invalid_offer_code",
        ),
        FIX_VALUES,
    ),
    **dict.fromkeys(("131031", "368", "131064", "131057"), FIX_ACCOUNT),
    **dict.fromkeys(
        ("131048", "133010", "131045", "33", "131037", "phone_number_not_registered"), FIX_NUMBER
    ),
    **dict.fromkeys(("190", "0", "10", "3", "131005", "whatsapp_not_connected"), FIX_CONNECTION),
    **dict.fromkeys(("131053", "media_unavailable", "header_file_missing"), FIX_FILE),
    **dict.fromkeys(("plan_ended", "trial_required", "feature_not_available"), FIX_PLAN),
}

INCLUDED = "included"
LEFT_OUT_OPTED_OUT = "opted_out"
LEFT_OUT_UNCONFIRMED = "unconfirmed"
LEFT_OUT_CANNOT_HELP = "cannot_help"
LEFT_OUT_NOT_OPTED_IN = "not_opted_in"
LEFT_OUT_INVALID = "invalid"
LEFT_OUT_ALREADY_RESENT = "already_resent"
LEFT_OUT_WAIT = "wait_24_hours"
LEFT_OUT_OVER_LIMIT = "over_limit"
LEFT_OUT_REASONS = (
    LEFT_OUT_OPTED_OUT,
    LEFT_OUT_UNCONFIRMED,
    LEFT_OUT_CANNOT_HELP,
    LEFT_OUT_NOT_OPTED_IN,
    LEFT_OUT_INVALID,
    LEFT_OUT_ALREADY_RESENT,
    LEFT_OUT_WAIT,
    LEFT_OUT_OVER_LIMIT,
)

# Recipient states of a launched resend that mean the contact got it or is getting it.
_RESENT_STATUSES = (
    RecipientStatus.PENDING,
    RecipientStatus.QUEUED,
    RecipientStatus.SENT,
    RecipientStatus.DELIVERED,
    RecipientStatus.READ,
)


class ResendNotAllowed(Conflict):
    default_code = "invalid_campaign_transition"
    default_detail = "Only finished or cancelled campaigns can be resent to failed contacts."


class NothingToResend(Conflict):
    default_code = "nothing_to_resend"
    default_detail = "No failed contact of this campaign can be sent it again right now."


class TemplateDeleted(Conflict):
    default_code = "template_not_approved"
    default_detail = (
        "This campaign's template was deleted, so it can't be resent. Create a new campaign."
    )


def fix_group(code: str) -> str:
    """The fix a failure with ``code`` needs before resending ("" when none is known)."""
    if code in FIX_FIRST:
        return FIX_FIRST[code]
    # Meta's permission codes 200-299 are a lost connection, like 190.
    if code.isdigit() and 200 <= int(code) <= 299:
        return FIX_CONNECTION
    return ""


def _check_source(source: Campaign) -> None:
    if source.status not in RESENDABLE_STATUSES:
        raise ResendNotAllowed()


def _resent_contact_ids(source: Campaign, *, exclude_pk=None) -> tuple[QuerySet, list[str]]:
    """Contacts in earlier resends of ``source``: a subquery over the recipients of its launched
    resends (pending, queued, sent, delivered or read), and the chosen contacts of its resends
    still in draft. Earlier resends are the campaigns whose ``resent_from`` is ``source``."""
    resends = Campaign.objects.filter(workspace_id=source.workspace_id, resent_from_id=source.pk)
    launched = (
        CampaignRecipient.objects.filter(
            workspace_id=source.workspace_id,
            campaign__in=resends.exclude(status=CampaignStatus.DRAFT),
            status__in=_RESENT_STATUSES,
        )
        .order_by()
        .values("contact_id")
    )
    drafts = resends.filter(status=CampaignStatus.DRAFT)
    if exclude_pk is not None:
        drafts = drafts.exclude(pk=exclude_pk)
    in_drafts: list[str] = []
    for audience in drafts.values_list("audience", flat=True):
        in_drafts.extend(str(pk) for pk in (audience or {}).get("contact_ids") or [])
    return launched, list(dict.fromkeys(in_drafts))


def _template_category(source: Campaign) -> str:
    if source.template is not None:
        return source.template.category
    return str((source.template_snapshot or {}).get("category") or "")


def _classified(
    source: Campaign, error_code: str | None, *, now: datetime, exclude_pk=None
) -> QuerySet:
    """The source's failed recipients (only ``error_code``'s when given), each with its
    ``bucket``: :data:`INCLUDED` or the reason it is left out. One query when evaluated.
    ``exclude_pk``: a resend draft whose contacts don't count as resent (the preview's own)."""
    launched, in_drafts = _resent_contact_ids(source, exclude_pk=exclude_pk)
    already = Q(contact_id__in=launched)
    if in_drafts:
        already |= Q(contact_id__in=in_drafts)
    marketing = _template_category(source) == MessageTemplate.Category.MARKETING
    whens = [
        When(
            contact__marketing_opt_in_status=Contact.OptInStatus.OPTED_OUT,
            then=Value(LEFT_OUT_OPTED_OUT),
        ),
        When(error_code__in=UNCONFIRMED_CODES, then=Value(LEFT_OUT_UNCONFIRMED)),
        When(error_code__in=CANNOT_HELP_CODES, then=Value(LEFT_OUT_CANNOT_HELP)),
    ]
    if marketing:
        whens.append(
            When(
                ~Q(contact__marketing_opt_in_status=Contact.OptInStatus.OPTED_IN),
                then=Value(LEFT_OUT_NOT_OPTED_IN),
            )
        )
    whens += [
        When(contact__wa_id="", then=Value(LEFT_OUT_INVALID)),
        When(already, then=Value(LEFT_OUT_ALREADY_RESENT)),
        When(
            error_code=services.MARKETING_LIMIT_ERROR,
            failed_at__gt=now - MARKETING_LIMIT_WAIT,
            then=Value(LEFT_OUT_WAIT),
        ),
        # Without a failure time, wait from the last change instead.
        When(
            error_code=services.MARKETING_LIMIT_ERROR,
            failed_at__isnull=True,
            updated_at__gt=now - MARKETING_LIMIT_WAIT,
            then=Value(LEFT_OUT_WAIT),
        ),
    ]
    queryset = CampaignRecipient.objects.filter(
        workspace_id=source.workspace_id,
        campaign_id=source.pk,
        status=RecipientStatus.FAILED,
    )
    if error_code is not None:
        queryset = queryset.filter(error_code=error_code)
    return queryset.annotate(
        bucket=Case(*whens, default=Value(INCLUDED), output_field=CharField())
    ).order_by()


def _existing_draft(source: Campaign, error_code: str | None) -> Campaign | None:
    return (
        Campaign.objects.filter(
            workspace_id=source.workspace_id,
            resent_from_id=source.pk,
            resend_error_code=error_code or "",
            status=CampaignStatus.DRAFT,
        )
        .order_by("-created_at")
        .first()
    )


def _template_problem(source: Campaign) -> str:
    """Why the template can't be sent now ("" when it can): the launch refuses it until fixed."""
    template = source.template
    if template is None:
        return TemplateDeleted.default_detail
    if template.status != MessageTemplate.Status.APPROVED:
        return "The template isn't approved by Meta now. Check its status in Templates."
    return template_services.send_problem(template) or ""


def preview(source: Campaign, error_code: str | None = None) -> dict[str, Any]:
    """Who a resend of ``source`` (one ``error_code``, or every failed contact) would include and
    leave out, counted by code and reason. A fixed number of queries, one aggregate."""
    _check_source(source)
    now = timezone.now()
    # The open draft for the same code: creating returns it, so its contacts count as in it.
    draft = _existing_draft(source, error_code)
    rows = list(
        _classified(source, error_code, now=now, exclude_pk=draft.pk if draft else None)
        .values("bucket", "error_code")
        .annotate(
            count=Count("pk"), last_failed_at=Max("failed_at"), last_updated=Max("updated_at")
        )
        .order_by("-count", "bucket", "error_code")
    )
    include = []
    leave_out = []
    for row in rows:
        if row["bucket"] == INCLUDED:
            include.append(
                {
                    "error_code": row["error_code"],
                    "count": row["count"],
                    "fix": fix_group(row["error_code"]),
                }
            )
        else:
            available_at = None
            if row["bucket"] == LEFT_OUT_WAIT:
                last = row["last_failed_at"] or row["last_updated"]
                available_at = last + MARKETING_LIMIT_WAIT if last else None
            leave_out.append(
                {
                    "reason": row["bucket"],
                    "error_code": row["error_code"],
                    "count": row["count"],
                    "available_at": available_at,
                }
            )
    included_total = sum(row["count"] for row in include)
    over_limit = max(0, included_total - MAX_RESEND_CONTACTS)
    if over_limit:
        leave_out.append(
            {
                "reason": LEFT_OUT_OVER_LIMIT,
                "error_code": "",
                "count": over_limit,
                "available_at": None,
            }
        )
    failed = sum(row["count"] for row in rows)
    included = included_total - over_limit
    return {
        "campaign_id": source.pk,
        "error_code": error_code,
        "failed": failed,
        "included": included,
        "left_out": failed - included,
        "include": include,
        "leave_out": leave_out,
        "template_problem": _template_problem(source),
        "header_file_missing": services.header_file_missing(source),
        "existing_draft_id": draft.pk if draft else None,
    }


def _draft_name(source: Campaign) -> str:
    return (NAME_PREFIX + source.name)[:MAX_NAME_LENGTH].strip()


def create_draft(
    source: Campaign, error_code: str | None = None, *, actor
) -> tuple[Campaign, bool]:
    """A new draft resending ``source`` to its included failed contacts, or the open draft made
    for the same source and code before. Returns ``(draft, created)``.

    The source's row lock makes double clicks and two members at once wait for each other; the
    second then finds the first one's draft."""
    services.require_campaigns(source.workspace)
    with transaction.atomic():
        source = (
            Campaign.objects.select_for_update(of=("self",))
            .select_related("workspace", "template", "phone_number")
            .get(pk=source.pk, workspace_id=source.workspace_id)
        )
        _check_source(source)
        if existing := _existing_draft(source, error_code):
            return existing, False
        if source.template is None:
            raise TemplateDeleted()
        contact_ids = [
            str(pk)
            for pk in _classified(source, error_code, now=timezone.now())
            .filter(bucket=INCLUDED)
            .order_by("contact_id")
            .values_list("contact_id", flat=True)[:MAX_RESEND_CONTACTS]
        ]
        if not contact_ids:
            raise NothingToResend()
        draft = Campaign.objects.create(
            workspace=source.workspace,
            status=CampaignStatus.DRAFT,
            name=_draft_name(source),
            template=source.template,
            template_snapshot=dict(source.template_snapshot or {}),
            phone_number=source.phone_number,
            audience={"tag_ids": [], "match": "any", "contact_ids": contact_ids},
            # The same values: body and button variables, the header file, the offer code.
            variable_mapping=_copy(source.variable_mapping or {}),
            created_by=actor,
            resent_from=source,
            resend_error_code=error_code or "",
        )
    return draft, True


def _copy(value):
    if isinstance(value, dict):
        return {key: _copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy(item) for item in value]
    return value
