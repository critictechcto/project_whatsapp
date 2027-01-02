# Resend to failed contacts

A finished (`completed`, `failed`) or cancelled campaign can be sent again to its **failed**
contacts, as a **new draft**. Nothing is sent until a member opens the draft's review step and
launches it. The launch is the normal one (`POST /api/v1/campaigns/{id}/launch/`), so it checks
the plan's `campaigns` feature, consent, the template (approved and `send_problem`), the number, the
header file and, in the dashboard, the messaging limit. For a resend it also applies the rules below
again (see "Launch"). No campaign's recipients are ever changed.

Backend: `apps/campaigns/resend.py` and `resend_rules.py`. Dashboard:
`features/dashboard/campaigns/resend/`.

## The family

- `Campaign.resent_from` always names the **root**: the original campaign, never another resend.
- The family is the root plus every campaign whose `resent_from` is the root.
- "Resend" on a resend's page works on its root's family: the new draft copies the root, and its
  `resent_from` is the root.
- Each contact is judged by its **latest attempt**. That is its newest recipient row, not
  `skipped`, in the family's launched campaigns (the root and every resend that isn't a draft).
  - A contact can be included only if its latest attempt failed.
  - That attempt's `error_code` and `failed_at` decide the rules below. So a 131049 or 131026 in a
    later resend counts, even if the original failed for another reason.
- `?error_code=` and `{"error_code"}` match the latest attempt's code.

## Endpoints

Both are workspace-scoped (`X-Workspace-ID`). Another workspace's campaign id gives 404, and no draft
is made. Both the preview and the create need the **admin** role, like creating a campaign.

### `GET /api/v1/campaigns/{id}/resend-failed/preview/?error_code=`

It changes nothing. It makes a fixed number of queries; the counts are one aggregate with a
correlated "latest attempt" subquery and a subquery over the open drafts' `audience.contact_ids`.

```json
{
  "campaign_id": "…", "root_campaign_id": "…", "error_code": null,
  "failed": 120, "included": 95, "left_out": 25,
  "include": [{"error_code": "130429", "count": 80, "fix": ""}, {"error_code": "131042", "count": 15, "fix": "payment"}],
  "leave_out": [
    {"reason": "cannot_help", "error_code": "131026", "count": 12, "available_at": null},
    {"reason": "wait_24_hours", "error_code": "131049", "count": 8, "available_at": "2027-01-03T10:00:00Z"},
    {"reason": "unconfirmed", "error_code": "network_unknown", "count": 5, "available_at": null}
  ],
  "template_problem": "", "header_file_missing": false, "existing_draft_id": null
}
```

- `fix` is empty or a `ResendFixEnum` value: `payment`, `template`, `values`, `account`, `number`,
  `connection`, `file` or `file_type`, or `plan`. These contacts are included, and the dashboard says
  what to fix first, with the code's help link.
- `template_problem` and `header_file_missing` refer to the root's template and header file. The
  launch refuses the draft until they are fixed.
- `existing_draft_id` is the family's open draft for the same code. Creating returns it, and its own
  contacts count as included in this preview.
- 409 `invalid_campaign_transition`: the page's campaign isn't finished or cancelled.

### `POST /api/v1/campaigns/{id}/resend-failed/`

The body is `{"error_code"?: "130429"}`.

- **201**: a new draft (`Campaign`). It has:
  - the root's template, template snapshot and number, and a copy of its variable mapping: body and
    button values, the header file, the offer code;
  - no schedule, and the name "Resend: <root name>" (at most 120 characters);
  - `audience` `{"tag_ids": [], "match": "any", "contact_ids": [...]}`, holding the first 5,000
    included contacts by id;
  - `resent_from: {id, name}` (the root) and `resend_error_code` (empty for every failed contact).
    Both are read-only, never taken from a request.
- **200**: the family's open draft for the same code, made before. This covers a double click, or
  two members at once.
- 409:
  - `feature_not_available` (`campaigns`);
  - `invalid_campaign_transition`;
  - `nothing_to_resend` (nobody is included);
  - `template_not_approved` (the root's template was deleted).

### `GET /api/v1/campaigns/{id}/failure-reasons/`

Each reason also has:

- `can_resend`: false for `unconfirmed` and `cannot_help` codes. The dashboard then hides
  "Resend to these N".
- `resend_available_at`: for 131049, when the last of them can be resent, while that time is still
  ahead. The dashboard shows "Can be resent from …" instead of the button.

## Who is left out

Each contact gets one reason, checked in this order:

| `reason` | Rule |
|---|---|
| `already_resent` | Either the latest attempt is a resend that sent it or is sending it (pending, queued, sent, delivered, read), or the contact is in another open resend draft of the family. |
| `opted_out` | The contact has opted out now. |
| `unconfirmed` | Meta gave no structured answer, so the message may have been delivered, and it is never resent by itself. The codes: `network_unknown` (the connection broke mid-send); `invalid_response` (accepted, but no message id); `graph_error` (Meta's answer had no error code: an HTTP error without a Graph error body such as a 5xx edge page, or a success that wasn't JSON). A header upload refused without a code before sending is also stored as `graph_error`; it is left out too, because the code can't tell the two apart. |
| `cannot_help` | 131026 (not on WhatsApp), 131050 (stopped marketing), 130472 (Meta experiment), 131021 (own number), 130497 (country), 1026 and 131051 (message type). The help guide says "Can I resend? No" for these, and no fix on the seller's side changes that. 131047 and 470 (the 24-hour window closed) are **included**: the guide's answer is "send a template", and a resend is a template message. |
| `not_opted_in` | A marketing template, and no marketing opt-in is recorded. |
| `invalid` | The contact has no WhatsApp id. |
| `wait_24_hours` | 131049 (Meta's per-user marketing limit) less than 24 hours after the latest attempt's `failed_at`. |
| `over_limit` | More than 5,000 included contacts. A later resend picks up the rest. |
| `no_longer_failed` | Launch only: the latest attempt isn't failed any more, for example a late "delivered". |

Codes with a `fix`:

| `fix` | Codes |
|---|---|
| `payment` | 131042 |
| `template` | 132001, 132005, 132007, 132015, 132016, 131066, `template_not_approved` |
| `values` | 132000, 132012, 131009, 131008, 100, 135000, `invalid_parameters`, `invalid_offer_code` |
| `account` | 131031, 368, 131064, 131057 |
| `number` | 131048, 133010, 131045, 33, 131037, `phone_number_not_registered` |
| `connection` | 190, 0, 10, 3, 131005, 200–299, `whatsapp_not_connected` |
| `file` | `media_unavailable`, `header_file_missing` (upload the file again) |
| `file_type` | 131053 (WhatsApp didn't accept the file, so a different file is needed) |
| `plan` | `plan_ended`, `trial_required`, `feature_not_available` |

While Meta's payment problem is active, the dashboard warns strongly in the dialog, for every
resend, and at the draft's review step. It reads the `meta_payment` alert from
`GET /api/v1/analytics/alerts/`, which uses the same rule as
`apps.analytics.alerts.payment_issue_active`. The backend doesn't block the launch for it.

## Launch

Launching a draft with `resent_from` applies the rules again, in the launch transaction, under the
root's row lock. It keeps only the draft's contacts that are still included: the latest attempt is
still failed, the contact isn't in another resend or open draft, and none of the rules above leave
it out.

- The dropped contacts are removed from the draft's audience before recipients are made.
- `Campaign.resend_dropped` becomes `{"total", "reasons": [{"reason", "count"}]}`, or `null` when
  none was dropped. The launch response and the campaign page show it.
- When no contact is left, the launch is refused with 409 `nothing_to_resend`, and the draft stays
  a draft, unchanged.
- **Scheduled resends** are checked three times: when scheduled, whenever a PATCH makes their
  recipients again, and when they start (`services.start_scheduled`: campaign row, then root
  lock). At the start, pending recipients that no longer qualify are deleted. They are counted in
  `resend_dropped`, which adds up across launch, edits and the start. If nobody is left, the
  campaign becomes `cancelled` without sending and the campaign page says why. It doesn't pause or
  retry.

## Editing

A resend draft keeps its audience and template. A PATCH that changes either gets 409
`resend_draft_locked`. The name, values (for example a new header file), number and schedule can
change. The wizard shows the Audience and the template as fixed: "This resend goes to the contacts
chosen from <root>."

## Double sends

- Creating and launching a resend both lock the root's row. So they run one at a time per family:
  a double click or two members get the same open draft (200).
- Two drafts of one family never share a contact. Each excludes the other open drafts' contacts.
- A draft launched after another resend reached a contact drops that contact
  (`already_resent`).

## Schema

All in migration `campaigns.0003`, which only adds columns to the campaigns table:

- `Campaign.resent_from`: nullable FK to `Campaign`, SET_NULL, indexed;
- `Campaign.resend_error_code`: `CharField` with `db_default=""`;
- `Campaign.resend_dropped`: nullable `JSONField`.
