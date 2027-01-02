"""Resend to failed contacts (docs/contracts/campaign-resend.md).

A finished or cancelled campaign's failed contacts can be sent the campaign again in a NEW draft:
the same template, number and values (variable mapping, header file, offer code) for the failed
contacts that resending can help, as individual contacts (``audience.contact_ids``). Nothing is sent
here: the member reviews the draft and launches it, and the normal launch (``services.launch``)
checks the plan, consent, template, number and header file again, and these rules again
(:func:`recheck_for_launch`). The campaigns' recipients are only read, never changed.

**The family.** A resend's ``resent_from`` always names the ROOT, the original campaign, never an
intermediate resend. Resending from a resend's page works on its root's family: the root plus every
campaign whose ``resent_from`` is the root. Each contact is judged by its ATTEMPTS in the family's
launched campaigns (its recipient rows, except skipped ones that never reached the inbox): it can
be included only when EVERY attempt is a definite failure (``resend_rules.definite_failure``), and
its LATEST attempt's code and failure time decide the rules below.

Who is left out (one reason each, in this order):

- ``already_resent``: the latest attempt is a resend that sent it or is sending it (pending,
  queued, sent, delivered, read, or skipped after reaching the inbox), or the contact is in another
  open resend draft of the family;
- ``opted_out``: the contact has opted out now;
- ``unconfirmed``: no structured answer from Meta for the latest or an older attempt, so it may
  have been delivered (:data:`resend_rules.UNCONFIRMED_CODES`);
- ``no_longer_failed``: another attempt isn't a definite failure (delivered, for example late, or
  still pending, queued or waiting); at launch, start and resume also a contact whose latest
  attempt is no longer failed;
- ``cannot_help``: Meta's per-person codes where sending again gives the same error;
- ``not_opted_in``: a marketing template and no recorded marketing opt-in;
- ``invalid``: the contact has no WhatsApp id;
- ``wait_24_hours``: Meta's per-user marketing limit (131049) less than 24 hours ago;
- ``over_limit``: more than :data:`MAX_RESEND_CONTACTS` contacts; the first ones by contact id
  are included, and a later resend picks up the rest;
- ``contact_deleted`` (only when launching): the contact was deleted, or a stored id is malformed.

Double sends: creating, launching, starting and resuming a resend take a row lock on the root, so
they run one at a time per family; an open draft already made for the same root and code is
returned instead of a second one. Each send batch and each message's dispatch check the family
again (:func:`batch_skips`, :func:`check_at_dispatch`).
"""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime
from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.db.models import (
    Case,
    CharField,
    Count,
    Exists,
    Max,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.db.models.expressions import RawSQL
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.contacts.models import Contact
from apps.inbox import sending
from apps.message_templates import services as template_services
from apps.message_templates.models import MessageTemplate
from common.exceptions import Conflict

from . import services
from .models import Campaign, CampaignRecipient
from .resend_rules import (
    CANNOT_HELP_CODES,
    FIX_GROUPS,
    MARKETING_LIMIT_ERROR,
    MARKETING_LIMIT_WAIT,
    UNCONFIRMED_CODES,
    UUID_SQL_PATTERN,
    definite_failure,
    fix_group,
    is_uuid,
)

__all__ = ["FIX_GROUPS", "LEFT_OUT_REASONS", "create_draft", "preview", "recheck_for_launch"]

CampaignStatus = Campaign.Status
RecipientStatus = CampaignRecipient.Status

# Campaigns whose failed contacts can be resent: nothing is left to send.
RESENDABLE_STATUSES = frozenset(
    {CampaignStatus.COMPLETED, CampaignStatus.FAILED, CampaignStatus.CANCELLED}
)
# ``resent_from`` never changes after creation; dispatch checks cache it this long.
RESENT_FROM_CACHE_SECONDS = 24 * 60 * 60
# ``audience.contact_ids`` takes at most this many (``serializers.MAX_AUDIENCE_IDS``).
MAX_RESEND_CONTACTS = 5000
NAME_PREFIX = "Resend: "
# The dashboard's campaign name is at most 120 characters.
MAX_NAME_LENGTH = 120

INCLUDED = "included"
LEFT_OUT_OPTED_OUT = "opted_out"
LEFT_OUT_UNCONFIRMED = "unconfirmed"
LEFT_OUT_CANNOT_HELP = "cannot_help"
LEFT_OUT_NOT_OPTED_IN = "not_opted_in"
LEFT_OUT_INVALID = "invalid"
LEFT_OUT_ALREADY_RESENT = "already_resent"
LEFT_OUT_WAIT = "wait_24_hours"
LEFT_OUT_OVER_LIMIT = "over_limit"
LEFT_OUT_NO_LONGER_FAILED = "no_longer_failed"
LEFT_OUT_CONTACT_DELETED = "contact_deleted"
LEFT_OUT_REASONS = (
    LEFT_OUT_OPTED_OUT,
    LEFT_OUT_UNCONFIRMED,
    LEFT_OUT_CANNOT_HELP,
    LEFT_OUT_NOT_OPTED_IN,
    LEFT_OUT_INVALID,
    LEFT_OUT_ALREADY_RESENT,
    LEFT_OUT_WAIT,
    LEFT_OUT_OVER_LIMIT,
    LEFT_OUT_NO_LONGER_FAILED,
    LEFT_OUT_CONTACT_DELETED,
)
# A skipped recipient row that was handed to the inbox before it was skipped is an attempt: it may
# have gone out, so it is never a definite failure. Today such rows come from a dispatch policy
# skip (``services.apply_delivery_update`` turns a queued message's opt-out failure into skipped,
# keeping ``queued_at``); once the speed-limit-retry branch is merged, Cancel also skips messages
# still queued.
_EVER_QUEUED_SKIP = Q(status=RecipientStatus.SKIPPED) & (
    Q(queued_at__isnull=False) | Q(message__isnull=False)
)
# Skip reasons a resend's batch writes for a contact that no longer qualifies: ``SkipReason``'s own
# where one fits, else the left-out reason itself (at most 32 characters). Those aren't among
# ``SkipReason``'s choices (adding them would migrate the recipients table); the dashboard explains
# each one (recipientText.ts).
BATCH_SKIP_REASONS = {
    LEFT_OUT_OPTED_OUT: CampaignRecipient.SkipReason.OPTED_OUT,
    LEFT_OUT_NOT_OPTED_IN: CampaignRecipient.SkipReason.NOT_OPTED_IN,
    LEFT_OUT_INVALID: CampaignRecipient.SkipReason.INVALID,
}

# Latest attempts in a resend that mean the contact got it or is getting it.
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


class ResendNumberDisconnected(Conflict):
    default_code = "resend_number_disconnected"
    default_detail = (
        "This campaign's number is no longer connected. Connect this number again, or start a "
        "new campaign."
    )


def number_disconnected(campaign: Campaign) -> bool:
    """A resend stays on its family's number: whether that number can't send now (its WhatsApp
    Business Account isn't connected, or the number isn't registered)."""
    try:
        sending.check_phone_number(campaign.phone_number)
    except sending.SendPolicyError:
        return True
    return False


def check_number(campaign: Campaign) -> None:
    """Refuse clearly when a resend's number is disconnected (``resend_number_disconnected``)."""
    if number_disconnected(campaign):
        raise ResendNumberDisconnected()


class TemplateDeleted(Conflict):
    default_code = "template_not_approved"
    default_detail = (
        "This campaign's template was deleted, so it can't be resent. Create a new campaign."
    )


def _check_source(campaign: Campaign) -> None:
    if campaign.status not in RESENDABLE_STATUSES:
        raise ResendNotAllowed()


def _root_id(campaign: Campaign):
    """The family's root: the original campaign (a resend names it in ``resent_from``)."""
    return campaign.resent_from_id or campaign.pk


def _launched_family(root: Campaign, *, exclude_pk=None) -> QuerySet:
    family = (
        Campaign.objects.filter(workspace_id=root.workspace_id)
        .filter(Q(pk=root.pk) | Q(resent_from_id=root.pk))
        .exclude(status=CampaignStatus.DRAFT)
    )
    if exclude_pk is not None:
        family = family.exclude(pk=exclude_pk)
    return family.values("pk")


def _open_draft_contacts(root: Campaign, *, exclude_pk=None) -> RawSQL:
    """A subquery of the contacts chosen in the family's open resend drafts (their
    ``audience.contact_ids`` JSON), except ``exclude_pk``'s."""
    sql = (
        "SELECT (ids.value)::uuid "  # noqa: S608 - the table name is ours; values are params
        f"FROM {Campaign._meta.db_table} AS draft "
        "CROSS JOIN LATERAL jsonb_array_elements_text("
        "CASE WHEN jsonb_typeof(draft.audience -> 'contact_ids') = 'array' "
        "THEN draft.audience -> 'contact_ids' ELSE '[]'::jsonb END"
        ") AS ids(value) "
        "WHERE draft.workspace_id = %s AND draft.resent_from_id = %s AND draft.status = %s "
        "AND ids.value ~ %s"
    )
    params: list[Any] = [root.workspace_id, root.pk, CampaignStatus.DRAFT, UUID_SQL_PATTERN]
    if exclude_pk is not None:
        sql += " AND draft.id <> %s"
        params.append(exclude_pk)
    return RawSQL(sql, params)  # noqa: S611 - fixed SQL; every value is a parameter


def _template_category(root: Campaign) -> str:
    if root.template is not None:
        return root.template.category
    return str((root.template_snapshot or {}).get("category") or "")


def _classified(
    root: Campaign, error_code: str | None, *, now: datetime, exclude_pk=None
) -> QuerySet:
    """One row per contact of the family whose latest attempt failed (only with ``error_code``
    when given) or went out in a resend, each with its ``bucket``: :data:`INCLUDED` or the reason
    it is left out. A contact is included only when EVERY attempt of the family is a definite
    failure (``resend_rules.definite_failure``) and the rules pass for its latest attempt's code
    and time. One query when evaluated. ``exclude_pk``: the resend being checked (a draft,
    or a scheduled resend with its own pending recipients), whose own contacts and recipients
    don't count as another resend."""
    # Attempts: every row but a skipped one that never reached the inbox.
    attempts = CampaignRecipient.objects.filter(
        Q(_EVER_QUEUED_SKIP) | ~Q(status=RecipientStatus.SKIPPED),
        workspace_id=root.workspace_id,
        campaign_id__in=_launched_family(root, exclude_pk=exclude_pk),
    )
    latest = (
        attempts.filter(contact_id=OuterRef("contact_id"))
        .order_by("-created_at", "-pk")
        .values("pk")[:1]
    )
    # A contact who never failed has only a non-failed row in the root: not a candidate.
    candidates = attempts.filter(
        Q(status=RecipientStatus.FAILED)
        | (
            (Q(status__in=_RESENT_STATUSES) | _EVER_QUEUED_SKIP)
            & Q(campaign_id__in=_resends_of(root, exclude_pk=exclude_pk))
        )
    )
    if error_code is not None:
        candidates = candidates.filter(status=RecipientStatus.FAILED, error_code=error_code)
    others = attempts.filter(contact_id=OuterRef("contact_id"))
    # Every attempt must be a definite failure; an older unconfirmed one may have been delivered.
    not_all_definite = Exists(others.exclude(definite_failure()))
    older_unconfirmed = Exists(
        others.filter(status=RecipientStatus.FAILED, error_code__in=UNCONFIRMED_CODES)
    )
    marketing = _template_category(root) == MessageTemplate.Category.MARKETING
    whens = [
        When(~Q(status=RecipientStatus.FAILED), then=Value(LEFT_OUT_ALREADY_RESENT)),
        When(
            contact__marketing_opt_in_status=Contact.OptInStatus.OPTED_OUT,
            then=Value(LEFT_OUT_OPTED_OUT),
        ),
        When(error_code__in=UNCONFIRMED_CODES, then=Value(LEFT_OUT_UNCONFIRMED)),
        When(older_unconfirmed, then=Value(LEFT_OUT_UNCONFIRMED)),
        When(not_all_definite, then=Value(LEFT_OUT_NO_LONGER_FAILED)),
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
        When(
            contact_id__in=_open_draft_contacts(root, exclude_pk=exclude_pk),
            then=Value(LEFT_OUT_ALREADY_RESENT),
        ),
        When(
            error_code=MARKETING_LIMIT_ERROR,
            failed_at__gt=now - MARKETING_LIMIT_WAIT,
            then=Value(LEFT_OUT_WAIT),
        ),
        # Without a failure time, wait from the last change instead.
        When(
            error_code=MARKETING_LIMIT_ERROR,
            failed_at__isnull=True,
            updated_at__gt=now - MARKETING_LIMIT_WAIT,
            then=Value(LEFT_OUT_WAIT),
        ),
    ]
    return (
        candidates.filter(pk=Subquery(latest))
        .annotate(bucket=Case(*whens, default=Value(INCLUDED), output_field=CharField()))
        .order_by()
    )


def _resends_of(root: Campaign, *, exclude_pk=None) -> QuerySet:
    resends = Campaign.objects.filter(workspace_id=root.workspace_id, resent_from_id=root.pk)
    if exclude_pk is not None:
        resends = resends.exclude(pk=exclude_pk)
    return resends.values("pk")


def _existing_draft(root: Campaign, error_code: str | None) -> Campaign | None:
    return (
        Campaign.objects.filter(
            workspace_id=root.workspace_id,
            resent_from_id=root.pk,
            resend_error_code=error_code or "",
            status=CampaignStatus.DRAFT,
        )
        .order_by("-created_at")
        .first()
    )


def _template_problem(root: Campaign) -> str:
    """Why the template can't be sent now ("" when it can): the launch refuses it until fixed."""
    template = root.template
    if template is None:
        return TemplateDeleted.default_detail
    if template.status != MessageTemplate.Status.APPROVED:
        return "The template isn't approved by Meta now. Check its status in Templates."
    return template_services.send_problem(template) or ""


def _root(campaign: Campaign) -> Campaign:
    root_id = _root_id(campaign)
    if root_id == campaign.pk:
        return campaign
    return (
        Campaign.objects.select_related("template", "phone_number__waba")
        .filter(workspace_id=campaign.workspace_id)
        .get(pk=root_id)
    )


def preview(campaign: Campaign, error_code: str | None = None) -> dict[str, Any]:
    """Who a resend from ``campaign``'s page (its family; one ``error_code``, or every failed
    contact) would include and leave out, counted by code and reason. A fixed number of queries,
    one aggregate."""
    _check_source(campaign)
    root = _root(campaign)
    now = timezone.now()
    # The open draft for the same code: creating returns it, so its contacts count as in it.
    draft = _existing_draft(root, error_code)
    rows = list(
        _classified(root, error_code, now=now, exclude_pk=draft.pk if draft else None)
        .values("bucket", "error_code")
        .annotate(count=Count("pk"), last_failed_at=Max(Coalesce("failed_at", "updated_at")))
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
                last = row["last_failed_at"]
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
        "campaign_id": campaign.pk,
        "root_campaign_id": root.pk,
        "error_code": error_code,
        "failed": failed,
        "included": included,
        "left_out": failed - included,
        "include": include,
        "leave_out": leave_out,
        "template_problem": _template_problem(root),
        # The draft takes its values and header file from the campaign the member started from.
        "header_file_missing": services.header_file_missing(campaign),
        "number_disconnected": number_disconnected(root),
        "existing_draft_id": draft.pk if draft else None,
    }


def resend_counts(campaign: Campaign) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """For the failure reasons of ``campaign``'s page: per latest-attempt code of its family, how
    many a resend of that code would include now (as :func:`preview` counts it) and, for 131049,
    when the waiting ones can be resent; and the family's open drafts by code. Two queries."""
    root = _root(campaign)
    now = timezone.now()
    rows = (
        _classified(root, None, now=now)
        .filter(bucket__in=(INCLUDED, LEFT_OUT_WAIT))
        .values("bucket", "error_code")
        .annotate(count=Count("pk"), last_failed_at=Max(Coalesce("failed_at", "updated_at")))
        .order_by()
    )
    counts: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = counts.setdefault(row["error_code"], {"count": 0, "available_at": None})
        if row["bucket"] == INCLUDED:
            entry["count"] = min(row["count"], MAX_RESEND_CONTACTS)
        else:
            last = row["last_failed_at"]
            later = last + MARKETING_LIMIT_WAIT if last else None
            entry["available_at"] = later if later and later > now else None
    # By code ("" for every failed contact), the newest winning like ``_existing_draft``.
    drafts = dict(
        Campaign.objects.filter(
            workspace_id=root.workspace_id, resent_from_id=root.pk, status=CampaignStatus.DRAFT
        )
        .order_by("created_at")
        .values_list("resend_error_code", "pk")
    )
    return counts, drafts


def _draft_name(root: Campaign) -> str:
    return (NAME_PREFIX + root.name)[:MAX_NAME_LENGTH].strip()


def _lock_root(workspace_id, root_id) -> Campaign:
    return (
        Campaign.objects.select_for_update(of=("self",))
        .select_related("workspace", "template", "phone_number__waba")
        .get(pk=root_id, workspace_id=workspace_id)
    )


def create_draft(
    campaign: Campaign, error_code: str | None = None, *, actor
) -> tuple[Campaign, bool]:
    """A new draft resending ``campaign``'s family to its included failed contacts, or the open
    draft made for the same root and code before. Returns ``(draft, created)``.

    The root's row lock makes double clicks and two members at once wait for each other; the
    second then finds the first one's draft."""
    services.require_campaigns(campaign.workspace)
    with transaction.atomic():
        root = _lock_root(campaign.workspace_id, _root_id(campaign))
        page = Campaign.objects.get(pk=campaign.pk, workspace_id=campaign.workspace_id)
        _check_source(page)
        if existing := _existing_draft(root, error_code):
            return existing, False
        if root.template is None:
            raise TemplateDeleted()
        check_number(root)
        contact_ids = [
            str(pk)
            for pk in _classified(root, error_code, now=timezone.now())
            .filter(bucket=INCLUDED)
            .order_by("contact_id")
            .values_list("contact_id", flat=True)[:MAX_RESEND_CONTACTS]
        ]
        if not contact_ids:
            raise NothingToResend()
        draft = Campaign.objects.create(
            workspace=root.workspace,
            status=CampaignStatus.DRAFT,
            name=_draft_name(root),
            # The family's template, always the original's.
            template=root.template,
            template_snapshot=dict(root.template_snapshot or {}),
            # The family's number too: a number deleted takes the whole family with it.
            phone_number=root.phone_number,
            audience={"tag_ids": [], "match": "any", "contact_ids": contact_ids},
            # The values, header file and offer code of the campaign the member started from, so
            # a resend's own fixes (such as a new header file) carry on.
            variable_mapping=_copy(page.variable_mapping or {}),
            created_by=actor,
            resent_from=root,
            resend_error_code=error_code or "",
        )
    return draft, True


NOBODY_LEFT = (
    "None of this resend's contacts can be sent it now: they got it in the meantime, opted out "
    "or can't be sent it again. Nothing was sent."
)


def _recheck(campaign: Campaign, chosen: list[str], *, now: datetime) -> tuple[list[str], Counter]:
    """Which of ``chosen`` (contact ids) ``campaign``, a resend, may still send to, under its
    root's row lock (taken here, after the caller's lock on the campaign): ``(keep, dropped)``."""
    root = _lock_root(campaign.workspace_id, campaign.resent_from_id)
    valid = [pk for pk in chosen if is_uuid(pk)]
    existing = {
        str(pk)
        for pk in Contact.objects.filter(
            workspace_id=campaign.workspace_id, pk__in=valid
        ).values_list("pk", flat=True)
    }
    buckets = {
        str(contact_id): bucket
        for contact_id, bucket in _classified(root, None, now=now, exclude_pk=campaign.pk)
        .filter(contact_id__in=existing)
        .values_list("contact_id", "bucket")
    }

    def reason(pk: str) -> str:
        if pk not in existing:
            return LEFT_OUT_CONTACT_DELETED
        return buckets.get(pk, LEFT_OUT_NO_LONGER_FAILED)

    keep = [pk for pk in chosen if reason(pk) == INCLUDED]
    dropped = Counter(reason(pk) for pk in chosen if reason(pk) != INCLUDED)
    return keep, dropped


def merge_dropped(current: dict | None, dropped: Counter) -> dict | None:
    """``resend_dropped`` with ``dropped`` added to what was dropped before (launch, edits,
    start): ``{"total", "reasons": [{"reason", "count"}]}``, None when nothing was dropped."""
    counts: Counter = Counter(
        {row["reason"]: row["count"] for row in (current or {}).get("reasons") or []}
    )
    counts.update(dropped)
    if not counts:
        return None
    return {
        "total": sum(counts.values()),
        "reasons": [
            {"reason": reason, "count": count}
            for reason, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ],
    }


def recheck_for_launch(campaign: Campaign, *, now: datetime) -> dict[str, Any] | None:
    """Apply the family rules again to a resend being launched, or a scheduled one whose
    recipients are made again after an edit (inside that transaction): keep only its chosen
    contacts that can still be included, in ``campaign.audience`` (not saved). Returns the new
    ``resend_dropped``. Raises :class:`NothingToResend` when none is left."""
    chosen = [str(pk) for pk in (campaign.audience or {}).get("contact_ids") or []]
    keep, dropped = _recheck(campaign, chosen, now=now)
    if not keep:
        raise NothingToResend(NOBODY_LEFT)
    campaign.audience = {"tag_ids": [], "match": "any", "contact_ids": keep}
    return merge_dropped(campaign.resend_dropped, dropped)


def recheck_at_start(campaign: Campaign, *, now: datetime) -> bool:
    """Apply the family rules again when a scheduled resend (locked by the caller) is due: its
    pending recipients that no longer qualify are removed and counted in ``resend_dropped``.
    When nobody is left, the campaign is cancelled without sending, with the reasons shown.
    Returns whether it can start. Saves the campaign when anything changed."""
    pending = [
        str(pk)
        for pk in CampaignRecipient.objects.filter(
            workspace_id=campaign.workspace_id,
            campaign_id=campaign.pk,
            status=RecipientStatus.PENDING,
        ).values_list("contact_id", flat=True)
    ]
    keep, dropped = _recheck(campaign, pending, now=now)
    audience = campaign.audience or {}
    chosen = [str(pk) for pk in audience.get("contact_ids") or []]
    # Deleted contacts took their recipient rows with them: drop them from the audience too.
    existing = {
        str(pk)
        for pk in Contact.objects.filter(
            workspace_id=campaign.workspace_id, pk__in=[pk for pk in chosen if is_uuid(pk)]
        ).values_list("pk", flat=True)
    }
    kept = set(keep)
    removed = {pk for pk in pending if pk not in kept}
    trimmed = [pk for pk in chosen if pk in existing and pk not in removed]
    if not dropped and trimmed == chosen:
        return True
    if removed:
        CampaignRecipient.objects.filter(
            campaign_id=campaign.pk, status=RecipientStatus.PENDING, contact_id__in=removed
        ).delete()
    campaign.audience = {**audience, "contact_ids": trimmed}
    campaign.resend_dropped = merge_dropped(campaign.resend_dropped, dropped)
    fields = ["audience", "resend_dropped", "updated_at"]
    if dropped and not keep:
        # A resumed resend's pause reason is over.
        campaign.last_error = ""
        campaign.last_error_code = ""
        fields += ["last_error", "last_error_code"]
    campaign.save(update_fields=fields)
    if dropped and not keep:
        # Nobody left: the normal cancel, so messages already handed on are handled as for any
        # cancelled campaign.
        services.cancel(campaign)
    services.recompute_stats(campaign.pk)
    # The caller may save the whole campaign next (resume): keep its counters current.
    campaign.refresh_from_db(fields=list(Campaign.STAT_FIELDS.values()))
    return bool(keep) or not pending


def _left_out(root_id, workspace_id, template, exclude_pk, contact_ids: list) -> dict:
    """``{contact_id: reason}`` for those of ``contact_ids`` a resend (``exclude_pk``) may no
    longer send to. One query; no lock on the family's rows. The root needs no query: the family's
    template is the resend's own."""
    if not contact_ids:
        return {}
    root = Campaign(pk=root_id, workspace_id=workspace_id, template=template)
    buckets = dict(
        _classified(root, None, now=timezone.now(), exclude_pk=exclude_pk)
        .filter(contact_id__in=contact_ids)
        .values_list("contact_id", "bucket")
    )
    left_out = {}
    for contact_id in contact_ids:
        bucket = buckets.get(contact_id, LEFT_OUT_NO_LONGER_FAILED)
        if bucket != INCLUDED:
            left_out[contact_id] = bucket
    return left_out


def batch_skips(campaign: Campaign, contact_ids: list) -> dict:
    """For a resend's send batch: the batch's contacts that no longer qualify (a late
    "delivered" since the launch, a family resend that reached them, an opt-out), mapped to the
    skip reason to record. Each message is checked once more at dispatch
    (:func:`check_at_dispatch`)."""
    left_out = _left_out(
        campaign.resent_from_id, campaign.workspace_id, campaign.template, campaign.pk, contact_ids
    )
    return {
        contact_id: BATCH_SKIP_REASONS.get(reason, reason)
        for contact_id, reason in left_out.items()
    }


class ResendNotNeeded(sending.SendPolicyError):
    """A resend's message whose contact no longer qualifies when it is dispatched. Its recipient
    becomes skipped (``no_longer_failed``, ``services.POLICY_SKIP_CODES``), never failed."""

    default_code = "resend_not_needed"
    default_detail = (
        "This customer got this campaign in the meantime or can't be sent it again, so the resend "
        "left them out."
    )


def _resent_from_id(campaign_id: str):
    """A campaign's ``resent_from`` ("" for none), cached: it never changes after creation."""
    key = f"campaigns:resent-from:{campaign_id}"
    cached = cache.get(key)
    if cached is None:
        value = Campaign.objects.filter(pk=campaign_id).values_list("resent_from_id", flat=True)
        root_id = next(iter(value), None)
        cached = str(root_id) if root_id else ""
        cache.set(key, cached, timeout=RESENT_FROM_CACHE_SECONDS)
    return cached or None


def check_at_dispatch(message) -> None:
    """``sending.register_dispatch_check`` for campaign messages: right before Meta is called, a
    resend's message goes out only if its contact still qualifies. One cached lookup for other
    campaigns; one query for a resend. Consent is left to the inbox's own check, which follows
    and records the proper reason."""
    try:
        campaign_id = str(uuid.UUID(str(message.source_ref)))
    except ValueError:
        return
    root_id = _resent_from_id(campaign_id)
    if root_id is None:
        return
    contact_id = message.conversation.contact_id
    left_out = _left_out(root_id, message.workspace_id, message.template, campaign_id, [contact_id])
    reason = left_out.get(contact_id)
    if reason and reason not in (LEFT_OUT_OPTED_OUT, LEFT_OUT_NOT_OPTED_IN):
        raise ResendNotNeeded()


def _copy(value):
    if isinstance(value, dict):
        return {key: _copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy(item) for item in value]
    return value
