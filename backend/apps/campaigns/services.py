"""Campaign operations shared by the API, Celery tasks and signal receivers.

State changes lock the campaign row. Stats counters change atomically with ``F()`` deltas in the
same transaction as the recipient status they reflect; ``recompute_stats`` rebuilds them from the
recipient rows when a campaign finishes.
"""

import logging
import uuid
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from functools import reduce
from operator import or_
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, F, Q, QuerySet, RestrictedError, Value
from django.db.models.functions import Greatest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.billing import entitlements
from apps.contacts.models import Contact, Tag
from apps.inbox import sending
from apps.inbox.models import MediaAsset
from apps.message_templates import services as template_services
from apps.message_templates.models import MessageTemplate
from apps.whatsapp.models import PhoneNumber
from common import realtime
from common.exceptions import Conflict, FeatureNotAvailable

from . import variables
from .models import Campaign, CampaignRecipient
from .resend_rules import can_resend_code, is_uuid

logger = logging.getLogger(__name__)

CampaignStatus = Campaign.Status
RecipientStatus = CampaignRecipient.Status
SkipReason = CampaignRecipient.SkipReason

PROGRESS_EVENT = "campaign.progress"
PROGRESS_THROTTLE_SECONDS = 3
REPLY_WINDOW = timedelta(hours=72)
MATERIALISE_CHUNK_SIZE = 1000
# Pause between batches; long ETAs are avoided so paused/cancelled campaigns stop promptly.
BATCH_COUNTDOWN_SECONDS = 2
# How long a scheduled batch blocks another from being scheduled if its task is lost.
BATCH_LOCK_GRACE_SECONDS = 120

MARKETING_LIMIT_ERROR = "131049"
MARKETING_LIMIT_MESSAGE = (
    "Meta held back some messages for those customers to keep engagement healthy, for example "
    "because of its per-user marketing limit (error 131049). This affects only those customers, "
    "so the campaign kept sending. Wait at least 24 hours before you message them again."
)


@dataclass(frozen=True)
class RestrictionPause:
    """A Meta error after which every later message from the same number (``number``) or
    WhatsApp Business Account (``account``) would fail too, so running campaigns pause instead
    of failing the rest of their audience. Meanings from Meta's error code reference."""

    scope: str  # "number" or "account"
    what: str
    todo: str
    # What to do, for the note on a campaign with nothing left to send (it can't be resumed);
    # ``todo`` when empty.
    note_todo: str = ""

    @property
    def pause_reason(self) -> str:
        return (
            f"{self.what} UpChatz paused the campaign so the customers not sent yet aren't "
            f"missed. {self.todo} Then resume the campaign."
        )

    @property
    def note(self) -> str:
        todo = self.note_todo or self.todo
        return f"{self.what} Some messages of this campaign were not delivered. {todo}"


_ACCOUNT_STATUS = "Check the account status in WhatsApp Manager."
# The whatsapp app checks the number with Meta and marks it failed when Meta confirms it isn't
# registered; the WhatsApp page then offers "Retry registration". Until then (or if Meta's data
# still shows it registered) the seller checks it at Meta and contacts us.
_CHECK_REGISTRATION = (
    "On the WhatsApp page, if the number shows Failed, open the menu next to it and choose Retry "
    "registration. If it still shows Registered, check it in WhatsApp Manager and contact "
    "UpChatz support; we'll help you get it sending again."
)
# Never per-person codes (131026, 130472, 131049, 131050, 131047) nor 130497 (the recipient's
# country): those fail one recipient and the campaign goes on.
RESTRICTION_PAUSES = {
    # "restrictions on how many messages can be sent from this phone number"
    "131048": RestrictionPause(
        "number",
        "Meta limited sending from this number (error 131048).",
        "Check the number's quality rating in WhatsApp Manager and wait for Meta to lift the "
        "limit.",
    ),
    # "this account has reached its messaging limit due to template classification violations"
    "131064": RestrictionPause(
        "account",
        "Meta limited your account's messages because some templates are in the wrong category "
        "(error 131064).",
        "Check that each template's category fits its content. Meta may lift the limit after a "
        "while.",
    ),
    # "restricted or disabled for violating a platform policy"
    "131031": RestrictionPause(
        "account",
        "Meta has restricted or locked this WhatsApp Business Account (error 131031).",
        _ACCOUNT_STATUS,
    ),
    "368": RestrictionPause(
        "account",
        "Meta has restricted this WhatsApp Business Account for a policy reason (error 368).",
        _ACCOUNT_STATUS,
    ),
    # "an error related to your payment method"
    "131042": RestrictionPause(
        "account",
        "Meta couldn't charge your payment method (error 131042).",
        "Fix the payment method at Meta, or add funds if you pay by UPI.",
    ),
    # "Phone number not registered on the WhatsApp Business Platform." UpChatz's own check
    # (sending.check_phone_number) stops sends from a number it knows isn't registered before
    # Meta is called, so Meta returns these only while UpChatz still has the number as registered.
    "133010": RestrictionPause(
        "number",
        "Meta says this number isn't registered on WhatsApp any more (error 133010).",
        _CHECK_REGISTRATION,
    ),
    # "Message failed to send due to a phone number registration error."
    "131045": RestrictionPause(
        "number",
        "Meta couldn't send from this number because of a problem with its registration "
        "(error 131045).",
        _CHECK_REGISTRATION,
    ),
    # "The 555 business phone number used to send the request does not have an approved display
    # name." Meta's 555 test numbers only; per number.
    "131037": RestrictionPause(
        "number",
        "Meta hasn't approved the display name of this test number, so it can't send yet "
        "(error 131037).",
        "Change the number's display name in WhatsApp Manager and wait for Meta to approve it.",
    ),
    # "Business Account is in maintenance mode", for example during a throughput upgrade. Final
    # at once on HTTP 4xx (like any unmapped code), so the campaign pauses before the next batches
    # are queued; retried first only under the HTTP 5xx rule.
    "131057": RestrictionPause(
        "account",
        "Meta is doing maintenance on this WhatsApp Business Account, for example raising its "
        "sending speed (error 131057).",
        "If Meta is still working on it when you resume, the campaign pauses again, so wait a "
        "while.",
        "Wait a while before you send to these customers again.",
    ),
}


def is_note(last_error: str, last_error_code: str) -> bool:
    """Whether ``last_error`` is a note on a campaign that kept sending rather than the reason of
    an automatic pause: Meta's per-user marketing limit (``MARKETING_LIMIT_MESSAGE``) or a
    restriction's note on a campaign with nothing left to send (``RestrictionPause.note``)."""
    if last_error_code == MARKETING_LIMIT_ERROR or last_error == MARKETING_LIMIT_MESSAGE:
        return True
    rule = RESTRICTION_PAUSES.get(last_error_code)
    return rule is not None and last_error == rule.note


# Dispatch-time policy failures that mean the contact should be skipped, not counted as failed.
POLICY_SKIP_CODES = {
    "contact_opted_out": SkipReason.OPTED_OUT,
    "marketing_opt_in_required": SkipReason.NOT_OPTED_IN,
    # A resend's contact that no longer qualified at dispatch (``resend.check_at_dispatch``).
    "resend_not_needed": "no_longer_failed",
}
# A running or due campaign when the workspace's access ended (billing-paid-trial.md, "When
# access ends"): paused, never failed, so it can be resumed on a new plan.
PLAN_ENDED_PAUSED = (
    "Your plan has ended, so sending was paused. Choose a plan to send the rest of this campaign."
)
TRIAL_REQUIRED_PAUSED = "Start your trial to send messages. Sending was paused."
# The uploaded header file of a picture, video or document header was deleted.
HEADER_FILE_MISSING_PAUSED = (
    "The header file was deleted, so sending was paused. Upload it again, then resume."
)
# UpChatz has the sending number as not registered (failed, pending or deregistered), for example
# right after Meta's 133010/131045 was confirmed: the same advice, true in each of those states.
NOT_REGISTERED_PAUSED = (
    "The sending number isn't registered for sending, so sending was paused. On the WhatsApp page, "
    "if the number shows Failed, open the menu next to it and choose Retry registration; if it "
    "shows Pending, wait for it to finish connecting. Otherwise contact UpChatz support. Then "
    "resume the campaign."
)
# Dispatch-time failures that stop the whole campaign.
BLOCKING_ERROR_MESSAGES = {
    "plan_ended": PLAN_ENDED_PAUSED,
    "trial_required": TRIAL_REQUIRED_PAUSED,
    "template_not_approved": "The template is no longer approved by Meta. Sending was paused.",
    "whatsapp_not_connected": "The WhatsApp Business Account must be reconnected. Sending was "
    "paused.",
    "phone_number_not_registered": NOT_REGISTERED_PAUSED,
}


def pause_code(last_error: str, last_error_code: str) -> str:
    """The code behind an automatic pause, for showing its reason: Meta's code when Meta caused it
    (``last_error_code``), else UpChatz's own code for a pause UpChatz made with a fixed text (plan,
    trial, template, connection, number, header file). "" when neither is known, for example a
    pause after a quality or template event whose text names the details itself."""
    if last_error_code:
        return last_error_code
    known = {
        PLAN_ENDED_PAUSED: "plan_ended",
        TRIAL_REQUIRED_PAUSED: "trial_required",
        HEADER_FILE_MISSING_PAUSED: "header_file_missing",
        **{message: code for code, message in BLOCKING_ERROR_MESSAGES.items()},
    }
    return known.get(last_error, "")


UNSET: Any = object()


# --- Errors -------------------------------------------------------------------------------------


class CampaignNotEditable(Conflict):
    default_code = "campaign_not_editable"
    default_detail = "Only draft and scheduled campaigns can be changed."


class InvalidCampaignTransition(Conflict):
    default_code = "invalid_campaign_transition"
    default_detail = "The campaign can't make that change in its current status."


class CampaignHasResends(Conflict):
    default_code = "campaign_has_resends"
    default_detail = (
        "This campaign has resends made from it, so it can't be deleted. Delete its resend "
        "drafts first."
    )


class ResendDraftLocked(Conflict):
    default_code = "resend_draft_locked"
    default_detail = (
        "This resend goes to the contacts chosen from its campaign, with the same template and "
        "number, so those can't change. Make a new campaign to send to others."
    )


CAMPAIGNS_NOT_AVAILABLE = (
    "Campaigns aren't included in your plan. Upgrade to Marketer or Complete to send campaigns."
)
SCHEDULING_NOT_AVAILABLE = "Scheduling campaigns isn't included in your plan. Upgrade to schedule."
SCHEDULED_START_BLOCKED = (
    "This campaign didn't start at its scheduled time because scheduled campaigns aren't "
    "included in your current plan. Resume it to send now, or upgrade to keep scheduling."
)
CAMPAIGNS_START_BLOCKED = (
    "This campaign didn't start at its scheduled time because campaigns aren't included in your "
    "current plan. Upgrade to Marketer or Complete to send it."
)


def feature_not_available(feature: str, message: str) -> FeatureNotAvailable:
    """409 ``feature_not_available`` with ``details: {"feature": feature}``."""
    exc = FeatureNotAvailable(message)
    # The error envelope takes the message from default_detail and details from a dict detail.
    exc.default_detail = message
    exc.detail = {"feature": feature}
    return exc


def require_campaigns(workspace) -> None:
    """Creating, launching and resuming campaigns need the plan's ``campaigns`` feature. Reading
    stays allowed, so a downgraded workspace still sees its history."""
    if not entitlements.has_feature(workspace, entitlements.CAMPAIGNS):
        raise feature_not_available(entitlements.CAMPAIGNS, CAMPAIGNS_NOT_AVAILABLE)


# --- Stats and realtime -------------------------------------------------------------------------

_STAT_BUCKETS: dict[str, tuple[str, ...]] = {
    RecipientStatus.PENDING: (),
    RecipientStatus.SKIPPED: ("skipped_count",),
    RecipientStatus.QUEUED: ("queued_count",),
    RecipientStatus.SENT: ("sent_count",),
    RecipientStatus.DELIVERED: ("sent_count", "delivered_count"),
    RecipientStatus.READ: ("sent_count", "delivered_count", "read_count"),
    RecipientStatus.FAILED: ("failed_count",),
}


def transition_delta(old: str, new: str) -> Counter:
    """Counter changes for one recipient moving from ``old`` to ``new``."""
    delta: Counter = Counter()
    for name in _STAT_BUCKETS[old]:
        delta[name] -= 1
    for name in _STAT_BUCKETS[new]:
        delta[name] += 1
    return delta


def apply_stats(campaign_id, delta: Mapping[str, int]) -> None:
    updates = {
        name: Greatest(F(name) + amount, Value(0)) for name, amount in delta.items() if amount
    }
    if updates:
        Campaign.objects.filter(pk=campaign_id).update(**updates, updated_at=timezone.now())


def failure_reasons(campaign: Campaign) -> dict[str, Any]:
    """How many of ``campaign``'s recipients failed with each error code, largest first. On a
    finished or cancelled campaign, also how many a resend of each code would include now, counted
    over its family exactly like the resend preview (``resend.resend_counts``), when 131049's
    waiting ones can be resent, and the family's open draft for the code. One aggregate over
    every failed recipient, on the ``(campaign, status)`` index, plus the resend counts."""
    from . import resend

    family: dict[str, dict[str, Any]] = {}
    drafts: dict[str, Any] = {}
    if campaign.status in resend.RESENDABLE_STATUSES:
        family, drafts = resend.resend_counts(campaign)
    rows = (
        CampaignRecipient.objects.filter(
            workspace_id=campaign.workspace_id,
            campaign_id=campaign.pk,
            status=RecipientStatus.FAILED,
        )
        .values("error_code")
        .annotate(count=Count("pk"))
        .order_by("-count", "error_code")
    )
    reasons = []
    for row in rows:
        code = row["error_code"]
        resend_count = family.get(code, {}).get("count", 0)
        available_at = family.get(code, {}).get("available_at")
        # The family's open draft for this code. Its draft for every failed contact only when it
        # can hold contacts of this code: nobody of it is left to resend now, the code can be
        # resent at all, and nobody is waiting on the 24 hours.
        draft_id = drafts.get(code)
        if draft_id is None and not resend_count and can_resend_code(code) and available_at is None:
            draft_id = drafts.get("")
        reasons.append(
            {
                "error_code": code,
                "count": row["count"],
                "resend_count": resend_count,
                "can_resend": bool(resend_count or draft_id),
                "resend_available_at": available_at,
                "resend_draft_id": draft_id,
            }
        )
    return {"total_failed": sum(row["count"] for row in reasons), "reasons": reasons}


def recompute_stats(campaign_id) -> None:
    """Rebuild every counter from the recipient rows."""
    rows = (
        CampaignRecipient.objects.filter(campaign_id=campaign_id)
        .values("status")
        .annotate(count=Count("pk"))
    )
    counts = {row["status"]: row["count"] for row in rows}
    read = counts.get(RecipientStatus.READ, 0)
    delivered = counts.get(RecipientStatus.DELIVERED, 0) + read
    replied = CampaignRecipient.objects.filter(
        campaign_id=campaign_id, replied_at__isnull=False
    ).count()
    Campaign.objects.filter(pk=campaign_id).update(
        total_count=sum(counts.values()),
        skipped_count=counts.get(RecipientStatus.SKIPPED, 0),
        queued_count=counts.get(RecipientStatus.QUEUED, 0),
        sent_count=counts.get(RecipientStatus.SENT, 0) + delivered,
        delivered_count=delivered,
        read_count=read,
        failed_count=counts.get(RecipientStatus.FAILED, 0),
        replied_count=replied,
        updated_at=timezone.now(),
    )


def _progress_key(campaign_id) -> str:
    return f"campaigns:progress:{campaign_id}"


def broadcast_progress(campaign_id, *, force: bool = False) -> bool:
    """Send ``campaign.progress`` on commit, at most once per throttle window unless ``force``
    (status changes always force). Returns whether a frame was queued."""
    key = _progress_key(campaign_id)
    if force:
        cache.set(key, 1, timeout=PROGRESS_THROTTLE_SECONDS)
    elif not cache.add(key, 1, timeout=PROGRESS_THROTTLE_SECONDS):
        return False
    campaign = Campaign.objects.filter(pk=campaign_id).first()
    if campaign is None:
        return False
    realtime.broadcast(
        campaign.workspace_id,
        PROGRESS_EVENT,
        {"campaign_id": campaign.pk, "status": campaign.status, "stats": campaign.stats},
    )
    return True


# --- Batch scheduling ---------------------------------------------------------------------------


def batch_lock_key(campaign_id) -> str:
    return f"campaigns:batch-scheduled:{campaign_id}"


def kick_batch(campaign_id, *, countdown: int = 0) -> None:
    """Schedule ``campaigns.send_batch`` on commit unless one is already scheduled.

    The cache key is cleared when the task starts, so duplicate chains collapse into one.
    """
    from .tasks import send_batch

    campaign_id = str(campaign_id)

    def schedule() -> None:
        if cache.add(batch_lock_key(campaign_id), 1, timeout=countdown + BATCH_LOCK_GRACE_SECONDS):
            send_batch.apply_async(args=[campaign_id], countdown=countdown)

    transaction.on_commit(schedule, robust=True)


# --- Audience -----------------------------------------------------------------------------------

_CONTACT_FIELDS = (
    "id",
    "workspace",
    "name",
    "phone_e164",
    "email",
    "wa_id",
    "attributes",
    "marketing_opt_in_status",
    "opted_in_at",
    "opted_out_at",
)


def audience_contacts(workspace_id, audience: Mapping[str, Any]) -> QuerySet[Contact]:
    """Contacts with the audience's tags (any or all of them) plus the listed contacts."""
    tag_ids = list(dict.fromkeys(str(pk) for pk in audience.get("tag_ids") or []))
    contact_ids = [str(pk) for pk in audience.get("contact_ids") or []]
    conditions = []
    if contact_ids:
        conditions.append(Q(pk__in=contact_ids))
    if tag_ids:
        tagged = Contact.objects.filter(workspace_id=workspace_id, tags__in=tag_ids)
        if audience.get("match") == "all":
            tagged = (
                tagged.values("pk")
                .annotate(matched=Count("tags", distinct=True))
                .filter(matched=len(tag_ids))
            )
        conditions.append(Q(pk__in=tagged.values("pk")))
    if not conditions:
        return Contact.objects.none()
    return Contact.objects.filter(workspace_id=workspace_id).filter(reduce(or_, conditions))


def consent_skip_reason(contact: Contact, category: str) -> str | None:
    """Why ``contact`` can't receive a template of ``category`` right now (None when it can)."""
    if contact.marketing_opt_in_status == Contact.OptInStatus.OPTED_OUT:
        return SkipReason.OPTED_OUT
    if (
        category == MessageTemplate.Category.MARKETING
        and contact.marketing_opt_in_status != Contact.OptInStatus.OPTED_IN
    ):
        return SkipReason.NOT_OPTED_IN
    if not contact.wa_id:
        return SkipReason.INVALID
    return None


def _template_category(campaign: Campaign) -> str:
    if campaign.template is not None:
        return campaign.template.category
    return str((campaign.template_snapshot or {}).get("category") or "")


def _evaluate(campaign: Campaign) -> Iterator[tuple[Contact, str | None, dict | None]]:
    """``(contact, skip_reason, params)`` for every contact in the audience."""
    category = _template_category(campaign)
    mapping = campaign.variable_mapping or {}
    contacts = (
        audience_contacts(campaign.workspace_id, campaign.audience or {})
        .only(*_CONTACT_FIELDS)
        .order_by("pk")
    )
    for contact in contacts.iterator(chunk_size=2000):
        reason = consent_skip_reason(contact, category)
        params = None
        if reason is None:
            params = variables.resolve_params(mapping, contact)
            if params is None:
                reason = SkipReason.MISSING_VARIABLE
        yield contact, reason, params


def audience_preview(campaign: Campaign) -> dict[str, Any]:
    counts: Counter = Counter(reason for _, reason, _ in _evaluate(campaign))
    return {
        "total": sum(counts.values()),
        "eligible": counts[None],
        "skipped": {
            "opted_out": counts[SkipReason.OPTED_OUT],
            "not_opted_in": counts[SkipReason.NOT_OPTED_IN],
            "invalid": counts[SkipReason.INVALID] + counts[SkipReason.MISSING_VARIABLE],
        },
    }


def _materialise(campaign: Campaign) -> int:
    """Replace the campaign's recipients from its audience; sets counters on ``campaign`` (not
    saved). Returns the number of eligible (pending) recipients."""
    CampaignRecipient.objects.filter(campaign=campaign).delete()
    counts: Counter = Counter()
    chunk: list[CampaignRecipient] = []
    for contact, reason, params in _evaluate(campaign):
        counts[reason] += 1
        chunk.append(
            CampaignRecipient(
                workspace_id=campaign.workspace_id,
                campaign=campaign,
                contact_id=contact.pk,
                status=RecipientStatus.SKIPPED if reason else RecipientStatus.PENDING,
                skip_reason=reason or "",
                params=params or {},
                consent_status=contact.marketing_opt_in_status,
                consent_opted_in_at=contact.opted_in_at,
                consent_opted_out_at=contact.opted_out_at,
            )
        )
        if len(chunk) >= MATERIALISE_CHUNK_SIZE:
            CampaignRecipient.objects.bulk_create(chunk)
            chunk = []
    if chunk:
        CampaignRecipient.objects.bulk_create(chunk)
    total = sum(counts.values())
    eligible = counts[None]
    for name in Campaign.STAT_FIELDS.values():
        setattr(campaign, name, 0)
    campaign.total_count = total
    campaign.skipped_count = total - eligible
    return eligible


def estimate_cost(category: str, eligible: int) -> Decimal:
    rate = Decimal(str(settings.WHATSAPP_RATE_CARD_INR.get(category, "0")))
    return (rate * eligible).quantize(Decimal("0.0001"))


# --- Create, update, delete ---------------------------------------------------------------------


def template_snapshot(template: MessageTemplate) -> dict[str, str]:
    return {
        "id": str(template.pk),
        "name": template.name,
        "language": template.language,
        "category": template.category,
    }


def write_representation(campaign: Campaign) -> dict[str, Any]:
    """The campaign as ``CampaignWriteRequest`` data, for merging a PATCH body into."""
    return {
        "name": campaign.name,
        "template_id": campaign.template_id,
        "phone_number_id": campaign.phone_number_id,
        "audience": campaign.audience or {},
        "variable_mapping": campaign.variable_mapping or {},
        "scheduled_at": campaign.scheduled_at,
    }


def _normalise_audience(audience: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "tag_ids": list(dict.fromkeys(str(pk) for pk in audience.get("tag_ids") or [])),
        "match": audience.get("match") or "any",
        "contact_ids": list(dict.fromkeys(str(pk) for pk in audience.get("contact_ids") or [])),
    }


def _normalise_source(source: Mapping[str, Any]) -> dict[str, str]:
    return {
        "source": source["source"],
        "value": source["value"],
        "fallback": source.get("fallback") or "",
    }


def _normalise_mapping(mapping: Mapping[str, Any]) -> dict[str, Any]:
    header = mapping.get("header")
    return {
        "body": [_normalise_source(source) for source in mapping.get("body") or []],
        "header": _normalise_source(header) if header else None,
        "buttons": {
            str(int(key)): _normalise_source(source)
            for key, source in (mapping.get("buttons") or {}).items()
        },
    }


def _clean(workspace, data: Mapping[str, Any], *, changed: set[str]) -> dict[str, Any]:
    """Check workspace ownership and the variable mapping; raise field errors (400)."""
    errors: dict[str, Any] = {}

    template = (
        MessageTemplate.objects.select_related("waba")
        .filter(workspace=workspace, pk=data["template_id"])
        .first()
    )
    if template is None:
        errors["template_id"] = ["No template with this id in this workspace."]
    elif problem := template_services.send_problem(template):
        errors["template_id"] = [problem]

    phone_number_id = data.get("phone_number_id")
    numbers = PhoneNumber.objects.select_related("waba").filter(workspace=workspace)
    if phone_number_id:
        phone_number = numbers.filter(pk=phone_number_id).first()
        if phone_number is None:
            errors["phone_number_id"] = ["No WhatsApp number with this id in this workspace."]
    else:
        phone_number = numbers.filter(is_default=True).first()
        if phone_number is None:
            errors["phone_number_id"] = [
                "Connect a WhatsApp number or choose which number sends this campaign."
            ]
    if (
        template is not None
        and phone_number is not None
        and template.waba_id != phone_number.waba_id
    ):
        errors["template_id"] = [
            "The template belongs to a different WhatsApp Business Account than the number."
        ]

    audience = _normalise_audience(data["audience"])
    audience_errors = {}
    known_tags = {
        str(pk)
        for pk in Tag.objects.filter(workspace=workspace, pk__in=audience["tag_ids"]).values_list(
            "pk", flat=True
        )
    }
    if missing := [pk for pk in audience["tag_ids"] if pk not in known_tags]:
        audience_errors["tag_ids"] = [f"Unknown tag ids: {', '.join(missing)}."]
    known_contacts = {
        str(pk)
        for pk in Contact.objects.filter(
            workspace=workspace, pk__in=audience["contact_ids"]
        ).values_list("pk", flat=True)
    }
    if missing := [pk for pk in audience["contact_ids"] if pk not in known_contacts]:
        audience_errors["contact_ids"] = [f"Unknown contact ids: {', '.join(missing)}."]
    if audience_errors:
        errors["audience"] = audience_errors

    mapping = _normalise_mapping(data["variable_mapping"])
    mapping_problems = (
        variables.mapping_errors(template, mapping)
        if template is not None and "template_id" not in errors
        else None
    )
    if (
        not mapping_problems
        and template is not None
        and "template_id" not in errors
        and (header_problem := _header_file_problem(workspace, template, mapping))
    ):
        mapping_problems = {"header": [header_problem]}
    if mapping_problems:
        errors["variable_mapping"] = mapping_problems

    scheduled_at = data.get("scheduled_at")
    if "scheduled_at" in changed and scheduled_at is not None and scheduled_at <= timezone.now():
        errors["scheduled_at"] = ["Choose a time in the future."]

    if errors:
        raise ValidationError(errors)
    return {
        "name": data["name"],
        "template": template,
        "template_snapshot": template_snapshot(template),
        "phone_number": phone_number,
        "audience": audience,
        "variable_mapping": mapping,
        "scheduled_at": scheduled_at,
    }


def header_media(campaign: Campaign) -> MediaAsset | None:
    """The campaign's uploaded header file, or None (no file mapped, or it was deleted)."""
    asset_id = variables.header_media_id(campaign.variable_mapping)
    if asset_id is None:
        return None
    try:
        uuid.UUID(asset_id)
    except ValueError:
        return None
    return MediaAsset.objects.filter(workspace_id=campaign.workspace_id, pk=asset_id).first()


def header_file_missing(campaign: Campaign) -> bool:
    """The campaign maps an uploaded header file that no longer exists."""
    return bool(variables.header_media_id(campaign.variable_mapping)) and (
        header_media(campaign) is None
    )


def _header_file_problem(workspace, template: MessageTemplate, mapping) -> str | None:
    """Why the mapped header file can't be used (another workspace, deleted, wrong kind)."""
    asset_id = variables.header_media_id(mapping)
    if asset_id is None:
        return None
    try:
        uuid.UUID(asset_id)
    except ValueError:
        return "Upload the header file again."
    asset = MediaAsset.objects.filter(workspace=workspace, pk=asset_id).first()
    if asset is None:
        return "The header file wasn't found. Upload it again."
    try:
        sending.check_header_media(workspace, template, asset)
    except ValidationError as exc:
        return str(exc.detail["header_media_id"][0])
    return None


def create_campaign(workspace, data: Mapping[str, Any], *, actor) -> Campaign:
    require_campaigns(workspace)
    fields = _clean(workspace, data, changed=set(data))
    return Campaign.objects.create(
        workspace=workspace, status=CampaignStatus.DRAFT, created_by=actor, **fields
    )


def _lock(campaign_id) -> Campaign:
    return (
        Campaign.objects.select_for_update(of=("self",))
        .select_related("workspace", "template", "phone_number__waba")
        .get(pk=campaign_id)
    )


def _require_audience(campaign: Campaign) -> None:
    audience = campaign.audience or {}
    if not (audience.get("tag_ids") or audience.get("contact_ids")):
        raise ValidationError({"audience": ["Add tags or contacts to the audience first."]})


def _check_sendable(campaign: Campaign) -> MessageTemplate:
    """Template approved and matching the mapping, number connected (409 / 400 otherwise)."""
    template = campaign.template
    if template is None or template.status != MessageTemplate.Status.APPROVED:
        raise sending.TemplateNotApproved()
    if problem := template_services.send_problem(template):
        raise ValidationError({"template_id": [problem]})
    sending.check_phone_number(campaign.phone_number)
    mapping = campaign.variable_mapping or {}
    if problems := variables.mapping_errors(template, mapping) or variables.blank_value_errors(
        mapping
    ):
        raise ValidationError({"variable_mapping": problems})
    if header_problem := _header_file_problem(campaign.workspace, template, mapping):
        raise ValidationError({"variable_mapping": {"header": [header_problem]}})
    return template


def _prepare_recipients(campaign: Campaign, template: MessageTemplate) -> None:
    eligible = _materialise(campaign)
    if eligible == 0:
        raise ValidationError(
            {"audience": ["No contact in this audience can receive this campaign."]}
        )
    campaign.estimated_cost = estimate_cost(template.category, eligible)


def _require_scheduling(campaign: Campaign) -> None:
    if not entitlements.has_feature(campaign.workspace, entitlements.SCHEDULED_CAMPAIGNS):
        raise feature_not_available(entitlements.SCHEDULED_CAMPAIGNS, SCHEDULING_NOT_AVAILABLE)


_RECIPIENT_INPUTS = ("template_id", "phone_number_id", "audience", "variable_mapping")


def _without_deleted_contacts(campaign: Campaign, data, before: dict) -> tuple[dict, dict]:
    """A resend's write body and stored audience without contacts deleted since (one query)."""

    def ids(audience) -> list[str]:
        # A malformed stored id is dropped like a deleted contact.
        return [str(pk) for pk in (audience or {}).get("contact_ids") or [] if is_uuid(str(pk))]

    wanted = set(ids(data.get("audience"))) | set(ids(before["audience"]))
    existing = {
        str(pk)
        for pk in Contact.objects.filter(
            workspace_id=campaign.workspace_id, pk__in=wanted
        ).values_list("pk", flat=True)
    }

    def keep(audience) -> dict:
        audience = dict(audience or {})
        audience["contact_ids"] = [pk for pk in ids(audience) if pk in existing]
        return audience

    return {**data, "audience": keep(data.get("audience"))}, {
        **before,
        "audience": keep(before["audience"]),
    }


def update_campaign(campaign: Campaign, data: Mapping[str, Any], *, changed: set[str]) -> Campaign:
    """Apply a validated, merged write body. Scheduled campaigns re-materialise recipients when
    the template, number, audience or mapping changes."""
    with transaction.atomic():
        campaign = _lock(campaign.pk)
        if campaign.status not in Campaign.EDITABLE_STATUSES:
            raise CampaignNotEditable()
        before = write_representation(campaign)
        if campaign.resent_from_id:
            # Deleted contacts drop out of a resend's audience silently; they don't block edits.
            data, before = _without_deleted_contacts(campaign, data, before)
        fields = _clean(campaign.workspace, data, changed=changed)
        for name, value in fields.items():
            setattr(campaign, name, value)
        after = write_representation(campaign)
        # The number stays the family's too, so deleting a number removes the whole family
        # together (``resent_from`` is RESTRICT).
        if campaign.resent_from_id and any(
            before[name] != after[name] for name in ("template_id", "phone_number_id", "audience")
        ):
            raise ResendDraftLocked()

        if campaign.status == CampaignStatus.SCHEDULED:
            now = timezone.now()
            if campaign.scheduled_at is None or campaign.scheduled_at <= now:
                raise ValidationError(
                    {"scheduled_at": ["A scheduled campaign needs a send time in the future."]}
                )
            if before["scheduled_at"] != after["scheduled_at"]:
                _require_scheduling(campaign)
            # Sending the audience again re-evaluates it: tags may have gained contacts.
            if changed & set(_RECIPIENT_INPUTS) or any(
                before[name] != after[name] for name in _RECIPIENT_INPUTS
            ):
                _require_audience(campaign)
                template = _check_sendable(campaign)
                if campaign.resent_from_id:
                    # A scheduled resend's recipients are made again: check its family again.
                    from . import resend

                    campaign.resend_dropped = resend.recheck_for_launch(
                        campaign, now=timezone.now()
                    )
                _prepare_recipients(campaign, template)
        campaign.save()
        if campaign.status == CampaignStatus.SCHEDULED:
            broadcast_progress(campaign.pk, force=True)
    return campaign


def delete_campaign(campaign: Campaign) -> None:
    with transaction.atomic():
        campaign = _lock(campaign.pk)
        if campaign.status != CampaignStatus.DRAFT:
            raise CampaignNotEditable("Only draft campaigns can be deleted.")
        try:
            campaign.delete()
        except RestrictedError as exc:  # the root of a resend family (``resent_from``)
            raise CampaignHasResends() from exc


# --- Transitions --------------------------------------------------------------------------------


def launch(campaign: Campaign, *, actor, scheduled_at=UNSET) -> Campaign:
    """Attest consent, materialise recipients and start now or at ``scheduled_at``.

    ``scheduled_at`` omitted uses the draft's own time; ``None`` or a past time sends now.
    """
    with transaction.atomic():
        campaign = _lock(campaign.pk)
        require_campaigns(campaign.workspace)
        if campaign.status != CampaignStatus.DRAFT:
            raise InvalidCampaignTransition("Only draft campaigns can be launched.")
        _require_audience(campaign)
        if campaign.resent_from_id:
            from . import resend

            # A resend stays on its family's number: say so plainly when it is disconnected.
            resend.check_number(campaign)
        template = _check_sendable(campaign)
        now = timezone.now()
        if campaign.resent_from_id:
            # A resend: its contacts are checked against its family again, under the root's lock.
            campaign.resend_dropped = resend.recheck_for_launch(campaign, now=now)
        when = campaign.scheduled_at if scheduled_at is UNSET else scheduled_at
        schedule = when is not None and when > now
        if schedule:
            _require_scheduling(campaign)
        _prepare_recipients(campaign, template)

        campaign.consent_attested = True
        campaign.attested_by = actor
        campaign.attested_at = now
        campaign.last_error = ""
        campaign.last_error_code = ""
        if schedule:
            campaign.status = CampaignStatus.SCHEDULED
            campaign.scheduled_at = when
        else:
            campaign.status = CampaignStatus.RUNNING
            campaign.scheduled_at = None
            campaign.started_at = now
        campaign.save()
        broadcast_progress(campaign.pk, force=True)
        if campaign.status == CampaignStatus.RUNNING:
            kick_batch(campaign.pk)
    return campaign


def set_paused(campaign: Campaign, reason: str | None = None, *, code: str = "") -> None:
    """Pause a locked campaign. ``reason`` (automatic pauses) replaces ``last_error``, and
    ``code`` (Meta's error code, when Meta caused it) ``last_error_code``."""
    campaign.status = CampaignStatus.PAUSED
    campaign.paused_at = timezone.now()
    fields = ["status", "paused_at", "updated_at"]
    if reason is not None:
        campaign.last_error = reason[:2000]
        campaign.last_error_code = code[:16]
        fields += ["last_error", "last_error_code"]
    campaign.save(update_fields=fields)
    broadcast_progress(campaign.pk, force=True)


def pause(campaign: Campaign) -> Campaign:
    with transaction.atomic():
        campaign = _lock(campaign.pk)
        if campaign.status not in Campaign.PAUSABLE_STATUSES:
            raise InvalidCampaignTransition("Only scheduled or running campaigns can be paused.")
        set_paused(campaign)
    return campaign


def pause_active(campaign_ids, reason: str) -> int:
    """Pause the scheduled or running campaigns among ``campaign_ids`` (Meta events)."""
    paused = 0
    for campaign_id in campaign_ids:
        with transaction.atomic():
            campaign = Campaign.objects.select_for_update().filter(pk=campaign_id).first()
            if campaign is not None and campaign.status in Campaign.PAUSABLE_STATUSES:
                set_paused(campaign, reason)
                paused += 1
    if paused:
        logger.info("Paused %d campaign(s): %s", paused, reason)
    return paused


def queue_restriction_pause(campaign_id, code: str, attempted_at) -> None:
    """Run :func:`pause_for_restriction` in ``campaigns.pause_for_restriction`` after commit, so a
    database error retries instead of losing the pause (it is idempotent)."""
    from .tasks import pause_for_restriction as task

    args = [str(campaign_id), code, attempted_at.isoformat()]
    transaction.on_commit(lambda: task.delay(*args), robust=True)


def pause_for_restriction(campaign_id, code: str, *, attempted_at) -> int:
    """Meta refused a message of ``campaign_id`` with a number- or account-level restriction.

    Pause every running campaign of the workspace on the same number (or account) that still has
    customers to send to; its untried recipients stay pending and nothing is sent again by
    itself. Scheduled campaigns stop at their own first failure. Idempotent and race-safe:
    each campaign is locked and paused only while running, so many failures make one pause and
    one notice, and a failure sent before a campaign started or was last resumed (a late or
    replayed webhook) never pauses it. A campaign with nothing left to send gets a note instead.
    Returns the number of campaigns paused."""
    rule = RESTRICTION_PAUSES[code]
    source = Campaign.objects.filter(pk=campaign_id).select_related("phone_number").first()
    if source is None:
        return 0
    same = (
        Q(phone_number_id=source.phone_number_id)
        if rule.scope == "number"
        else Q(phone_number__waba_id=source.phone_number.waba_id)
    )
    candidates = Campaign.objects.filter(
        same, workspace_id=source.workspace_id, status=CampaignStatus.RUNNING
    ).values_list("pk", flat=True)
    paused = 0
    for candidate_id in list(candidates):
        with transaction.atomic():
            campaign = Campaign.objects.select_for_update().filter(pk=candidate_id).first()
            if campaign is None or campaign.status != CampaignStatus.RUNNING:
                continue
            since = max(
                (at for at in (campaign.started_at, campaign.resumed_at) if at), default=None
            )
            if since is not None and attempted_at < since:
                continue  # sent before this campaign started or was resumed
            pending = CampaignRecipient.objects.filter(
                campaign=campaign, status=RecipientStatus.PENDING
            ).exists()
            if pending:
                set_paused(campaign, rule.pause_reason, code=code)
                paused += 1
            elif campaign.pk == source.pk and not campaign.last_error:
                # Only the campaign whose message failed gets the note.
                Campaign.objects.filter(pk=campaign.pk).update(
                    last_error=rule.note, last_error_code=code, updated_at=timezone.now()
                )
    # A finished campaign (its last messages failed after it completed) only gets the note.
    Campaign.objects.filter(
        pk=source.pk,
        status__in=(CampaignStatus.COMPLETED, CampaignStatus.FAILED),
        last_error="",
    ).update(last_error=rule.note, last_error_code=code, updated_at=timezone.now())
    if paused:
        logger.info("Paused %d campaign(s) after Meta error %s", paused, code)
    return paused


def resume(campaign: Campaign) -> Campaign:
    with transaction.atomic():
        campaign = _lock(campaign.pk)
        require_campaigns(campaign.workspace)
        if campaign.status != CampaignStatus.PAUSED:
            raise InvalidCampaignTransition("Only paused campaigns can be resumed.")
        template = campaign.template
        if template is None or template.status != MessageTemplate.Status.APPROVED:
            raise sending.TemplateNotApproved()
        sending.check_phone_number(campaign.phone_number)
        now = timezone.now()
        never_started = campaign.started_at is None
        if never_started and campaign.scheduled_at is not None and campaign.scheduled_at > now:
            _require_scheduling(campaign)
            campaign.status = CampaignStatus.SCHEDULED
        else:
            if campaign.resent_from_id:
                # A resend sends again: drop whoever got it or no longer qualifies since it
                # paused, under its family root's lock; cancelled when nobody is left.
                from . import resend

                if not resend.recheck_at_start(campaign, now=now):
                    broadcast_progress(campaign.pk, force=True)
                    return campaign
            campaign.status = CampaignStatus.RUNNING
            campaign.started_at = campaign.started_at or now
        campaign.paused_at = None
        campaign.resumed_at = now
        campaign.last_error = ""
        campaign.last_error_code = ""
        campaign.save()
        broadcast_progress(campaign.pk, force=True)
        if campaign.status == CampaignStatus.RUNNING:
            kick_batch(campaign.pk)
    return campaign


def cancel(campaign: Campaign) -> Campaign:
    """Stop sending: pending recipients become skipped (``cancelled``). Messages already queued
    in the inbox still go out."""
    with transaction.atomic():
        campaign = _lock(campaign.pk)
        if campaign.status not in Campaign.CANCELLABLE_STATUSES:
            raise InvalidCampaignTransition(
                "Only scheduled, running or paused campaigns can be cancelled."
            )
        now = timezone.now()
        skipped = CampaignRecipient.objects.filter(
            campaign=campaign, status=RecipientStatus.PENDING
        ).update(status=RecipientStatus.SKIPPED, skip_reason=SkipReason.CANCELLED, updated_at=now)
        campaign.status = CampaignStatus.CANCELLED
        campaign.cancelled_at = now
        campaign.save(update_fields=["status", "cancelled_at", "updated_at"])
        apply_stats(campaign.pk, {"skipped_count": skipped})
        broadcast_progress(campaign.pk, force=True)
    return campaign


def start_scheduled(campaign_id) -> bool:
    """Move a due scheduled campaign to running and kick off its first batch.

    The plan is checked again here, not only when scheduling: a campaign scheduled during the
    trial, or before a downgrade, is paused with the reason instead of sending (the plan lost
    ``campaigns`` altogether, or only ``scheduled_campaigns``).
    """
    with transaction.atomic():
        campaign = (
            Campaign.objects.select_for_update()
            .filter(
                pk=campaign_id,
                status=CampaignStatus.SCHEDULED,
                scheduled_at__lte=timezone.now(),
            )
            .first()
        )
        if campaign is None:
            return False
        if entitlements.send_block_reason(campaign.workspace) == entitlements.PLAN_ENDED:
            set_paused(campaign, PLAN_ENDED_PAUSED)
            return False
        if not entitlements.has_feature(campaign.workspace, entitlements.CAMPAIGNS):
            set_paused(campaign, CAMPAIGNS_START_BLOCKED)
            return False
        if not entitlements.has_feature(campaign.workspace, entitlements.SCHEDULED_CAMPAIGNS):
            set_paused(campaign, SCHEDULED_START_BLOCKED)
            return False
        if header_file_missing(campaign):
            set_paused(campaign, HEADER_FILE_MISSING_PAUSED)
            return False
        if campaign.resent_from_id:
            # A resend: drop whoever got it or no longer qualifies since it was scheduled, under
            # the family root's lock; cancelled without sending when nobody is left.
            from . import resend

            if not resend.recheck_at_start(campaign, now=timezone.now()):
                broadcast_progress(campaign.pk, force=True)
                return False
        campaign.status = CampaignStatus.RUNNING
        campaign.started_at = timezone.now()
        campaign.save(update_fields=["status", "started_at", "updated_at"])
        broadcast_progress(campaign.pk, force=True)
        kick_batch(campaign.pk)
    return True


def complete_if_done(campaign_id) -> bool:
    """Finish a running campaign once no recipient is pending or queued."""
    with transaction.atomic():
        campaign = (
            Campaign.objects.select_for_update()
            .filter(pk=campaign_id, status=CampaignStatus.RUNNING)
            .first()
        )
        if campaign is None:
            return False
        unfinished = CampaignRecipient.objects.filter(
            campaign_id=campaign_id,
            status__in=(RecipientStatus.PENDING, RecipientStatus.QUEUED),
        )
        if unfinished.exists():
            return False
        recompute_stats(campaign_id)
        campaign.refresh_from_db()
        nothing_sent = campaign.failed_count > 0 and campaign.sent_count == 0
        campaign.status = CampaignStatus.FAILED if nothing_sent else CampaignStatus.COMPLETED
        campaign.completed_at = timezone.now()
        if nothing_sent and not campaign.last_error:
            campaign.last_error = "No messages were sent. Check the recipients' error codes."
        campaign.save(update_fields=["status", "completed_at", "last_error", "updated_at"])
        broadcast_progress(campaign.pk, force=True)
    return True


# --- Delivery statuses and replies --------------------------------------------------------------

_RANK = {
    RecipientStatus.QUEUED: 0,
    RecipientStatus.SENT: 1,
    RecipientStatus.DELIVERED: 2,
    RecipientStatus.READ: 3,
}
_DELIVERY_STATUSES = frozenset(
    {
        RecipientStatus.SENT,
        RecipientStatus.DELIVERED,
        RecipientStatus.READ,
        RecipientStatus.FAILED,
    }
)


def _target_status(current: str, new: str) -> str:
    """Monotonic: queued < sent < delivered < read. ``failed`` wins over queued/sent and loses to
    a later delivered/read."""
    if current not in _RANK and current != RecipientStatus.FAILED:
        return current  # pending/skipped recipients are never linked to a message
    if new == RecipientStatus.FAILED:
        delivered = current in (RecipientStatus.DELIVERED, RecipientStatus.READ)
        return current if delivered else RecipientStatus.FAILED
    if current == RecipientStatus.FAILED:
        return new if new in (RecipientStatus.DELIVERED, RecipientStatus.READ) else current
    return new if _RANK[new] > _RANK[current] else current


def apply_delivery_update(event) -> bool:
    """Apply an inbox ``MessageDeliveryUpdated`` to its campaign recipient (idempotent)."""
    if event.source != "campaign" or event.status not in _DELIVERY_STATUSES:
        return False
    try:
        campaign_id = uuid.UUID(str(event.source_ref))
    except ValueError:
        return False
    error_code = str(event.error_code or "")
    pause_reason = None
    with transaction.atomic():
        recipient = (
            CampaignRecipient.objects.select_for_update()
            .filter(
                workspace_id=event.workspace_id,
                campaign_id=campaign_id,
                message_id=event.message_id,
            )
            .first()
        )
        if recipient is None:
            return False
        current = recipient.status
        new = event.status
        occurred_at = event.occurred_at
        # When the failed message was sent: our own send time when we have it (Meta's webhook
        # timestamps are whole seconds, so they can read earlier than a resume just before).
        attempted_at = recipient.sent_at or occurred_at
        updates: dict[str, Any] = {}

        if new == RecipientStatus.FAILED and current == RecipientStatus.QUEUED:
            target = RecipientStatus.FAILED
            if error_code in POLICY_SKIP_CODES:
                target = RecipientStatus.SKIPPED
        else:
            target = _target_status(current, new)

        if target not in (RecipientStatus.SKIPPED, RecipientStatus.FAILED):

            def set_once(name: str) -> None:
                if getattr(recipient, name) is None:
                    updates[name] = occurred_at

            set_once("sent_at")
            if new in (RecipientStatus.DELIVERED, RecipientStatus.READ):
                set_once("delivered_at")
            if new == RecipientStatus.READ:
                set_once("read_at")

        if target != current:
            updates["status"] = target
            if target == RecipientStatus.SKIPPED:
                updates.update(skip_reason=POLICY_SKIP_CODES[error_code], error_code=error_code)
            elif target == RecipientStatus.FAILED:
                limit = error_code == MARKETING_LIMIT_ERROR
                updates.update(
                    failed_at=occurred_at,
                    error_code=error_code[:64],
                    skip_reason=SkipReason.PER_USER_MARKETING_LIMIT if limit else "",
                )
                if limit:
                    Campaign.objects.filter(pk=campaign_id, last_error="").update(
                        last_error=MARKETING_LIMIT_MESSAGE, last_error_code=MARKETING_LIMIT_ERROR
                    )
                pause_reason = BLOCKING_ERROR_MESSAGES.get(error_code)
            elif current == RecipientStatus.FAILED:
                updates.update(failed_at=None, error_code="", skip_reason="")

        if not updates:
            return False
        for name, value in updates.items():
            setattr(recipient, name, value)
        recipient.save(update_fields=[*updates, "updated_at"])
        if target != current:
            apply_stats(campaign_id, transition_delta(current, target))

    if target == current:
        return True
    broadcast_progress(campaign_id)
    if pause_reason:
        pause_active([campaign_id], pause_reason)
    if target == RecipientStatus.FAILED and error_code in RESTRICTION_PAUSES:
        queue_restriction_pause(campaign_id, error_code, attempted_at)
    if current == RecipientStatus.QUEUED:
        complete_if_done(campaign_id)
    return True


def record_reply(event) -> bool:
    """Count an inbound message as a reply to the latest campaign message the contact got on
    that number within :data:`REPLY_WINDOW`. Each recipient counts once."""
    if event.direction != "inbound":
        return False
    received_at = event.created_at
    recipient = (
        CampaignRecipient.objects.filter(
            workspace_id=event.workspace_id,
            contact_id=event.contact_id,
            campaign__phone_number_id=event.phone_number_id,
            campaign__status__in=(CampaignStatus.RUNNING, CampaignStatus.COMPLETED),
            sent_at__gte=received_at - REPLY_WINDOW,
            sent_at__lte=received_at,
        )
        .order_by("-sent_at")
        .values("pk", "campaign_id", "replied_at")
        .first()
    )
    if recipient is None or recipient["replied_at"] is not None:
        return False
    with transaction.atomic():
        updated = CampaignRecipient.objects.filter(
            pk=recipient["pk"], replied_at__isnull=True
        ).update(replied_at=received_at, updated_at=timezone.now())
        if updated:
            apply_stats(recipient["campaign_id"], {"replied_count": 1})
    if updated:
        broadcast_progress(recipient["campaign_id"])
    return bool(updated)
