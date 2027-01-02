"""Which failure codes a resend to failed contacts can help (docs/contracts/campaign-resend.md).

Plain constants, no model imports, so ``services`` (the failure reasons) and ``resend`` share them.
"""

import re
from datetime import timedelta

from django.db.models import Q

MARKETING_LIMIT_ERROR = "131049"
# Meta's per-user marketing limit: wait at least this long after the failure.
MARKETING_LIMIT_WAIT = timedelta(hours=24)

# No structured answer from Meta, so the message may have been delivered: never resent by itself
# (apps.inbox.tasks). ``network_unknown``: the connection broke mid-send. ``invalid_response``:
# Meta accepted the request but returned no message id. ``graph_error``: Meta's answer had no error
# code, such as an HTTP error without a Graph error body (a 5xx edge page) or a success that wasn't
# JSON. It also covers a header file upload refused without a code before sending, which is left
# out too: UpChatz can't tell the two apart from the code. ``meta_unconfirmed``: Meta's code 1 on
# the send itself, as the unclear-send branch stores it ("Not confirmed"). ``"1"``: the same code as
# main stores it before that branch is merged (revisit then: a later "1" from a status webhook is a
# definite failure). The unclear-send branch's ``not_sent_connection``, ``graph_refused``,
# ``media_upload_failed`` and ``not_sent_error`` are NOT here: definite failures, safe to resend.
UNCONFIRMED_CODES = frozenset(
    {"network_unknown", "invalid_response", "graph_error", "1", "meta_unconfirmed"}
)

# Meta's per-person codes where sending the same template again gives the same error. The help
# guide's "Can I resend? No" entries that no fix on the seller's side changes (failedMessages.ts).
CANNOT_HELP_CODES = frozenset(
    {
        "131026",  # not on WhatsApp, or can't get messages
        "131050",  # the customer stopped marketing messages from the business
        "130472",  # part of a Meta experiment
        "131021",  # sent to the business's own number
        "130497",  # the account can't message people in this country
        "1026",  # the customer's WhatsApp can't show this kind of message
        "131051",  # Meta doesn't accept this message type
    }
)
# 131047/470 (the 24-hour customer service window closed) stay included: the guide's answer is "send
# a template", and a campaign resend is a template message.

# Codes whose cause the seller fixes first; included with the note of their group.
FIX_PAYMENT = "payment"
FIX_TEMPLATE = "template"
FIX_VALUES = "values"
FIX_ACCOUNT = "account"
FIX_NUMBER = "number"
FIX_CONNECTION = "connection"
FIX_FILE = "file"
FIX_FILE_TYPE = "file_type"
FIX_PLAN = "plan"
FIX_GROUPS = (
    FIX_PAYMENT,
    FIX_TEMPLATE,
    FIX_VALUES,
    FIX_ACCOUNT,
    FIX_NUMBER,
    FIX_CONNECTION,
    FIX_FILE,
    FIX_FILE_TYPE,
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
    **dict.fromkeys(
        ("190", "0", "10", "3", "131005", "whatsapp_not_connected", "not_sent_connection"),
        FIX_CONNECTION,
    ),
    **dict.fromkeys(("media_unavailable", "header_file_missing", "media_upload_failed"), FIX_FILE),
    # WhatsApp didn't accept the file (for example its type): the same file fails again.
    "131053": FIX_FILE_TYPE,
    **dict.fromkeys(("plan_ended", "trial_required", "feature_not_available"), FIX_PLAN),
}


def fix_group(code: str) -> str:
    """The fix a failure with ``code`` needs before resending ("" when none is known)."""
    if code in FIX_FIRST:
        return FIX_FIRST[code]
    # Meta's permission codes 200-299 are a lost connection, like 190.
    if code.isdigit() and 200 <= int(code) <= 299:
        return FIX_CONNECTION
    return ""


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# The same shape for PostgreSQL's ``~`` operator, anchored.
UUID_SQL_PATTERN = "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


def is_uuid(value) -> bool:
    """Whether ``value`` is a UUID string in its usual form (ids stored in JSON may not be)."""
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def definite_failure() -> Q:
    """A recipient row that is a DEFINITE failure: failed, with an answer that says so (a code not
    in :data:`UNCONFIRMED_CODES`). A contact can be resent only when every attempt in its family
    is one; anything else (delivered, read, sent, still pending or queued, waiting on Meta's speed
    limit, not confirmed, or a state added later) leaves it out."""
    return Q(status="failed") & ~Q(error_code__in=UNCONFIRMED_CODES)


def can_resend_code(code: str) -> bool:
    """Whether contacts that failed with ``code`` can ever be resent (131049 after 24 hours)."""
    return code not in UNCONFIRMED_CODES and code not in CANNOT_HELP_CODES
