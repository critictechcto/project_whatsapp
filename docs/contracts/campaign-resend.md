# Resend to failed contacts

A finished (`completed`, `failed`) or cancelled campaign can be sent again to its **failed**
contacts, as a **new draft**. Nothing is sent until a member opens the draft's review step and
launches it. The launch is the normal one (`POST /api/v1/campaigns/{id}/launch/`), so it checks
everything again: the plan's `campaigns` feature, consent (opted out and, for marketing, opt-in),
whether the template is approved and sendable (`send_problem`), the number, the header file, and the
dashboard's messaging-limit warning. The source campaign and its recipients are never changed.

Backend: `apps/campaigns/resend.py`. Dashboard: `features/dashboard/campaigns/resend/`.

## Endpoints

Both are workspace-scoped (`X-Workspace-ID`). Another workspace's campaign id gives 404. Role:
**admin**, the same as creating a campaign, for both the preview and the create.

### `GET /api/v1/campaigns/{id}/resend-failed/preview/?error_code=`

`error_code` is optional: only the contacts that failed with that code. Without it, every failed
contact is considered. It changes nothing. It makes a fixed number of queries, one of them an
aggregate over the campaign's failed recipients.

```json
{
  "campaign_id": "…",
  "error_code": null,
  "failed": 120,
  "included": 95,
  "left_out": 25,
  "include": [
    {"error_code": "130429", "count": 80, "fix": ""},
    {"error_code": "131042", "count": 15, "fix": "payment"}
  ],
  "leave_out": [
    {"reason": "cannot_help", "error_code": "131026", "count": 12, "available_at": null},
    {"reason": "wait_24_hours", "error_code": "131049", "count": 8, "available_at": "2027-01-03T10:00:00Z"},
    {"reason": "unconfirmed", "error_code": "network_unknown", "count": 5, "available_at": null}
  ],
  "template_problem": "",
  "header_file_missing": false,
  "existing_draft_id": null
}
```

- `fix` (`ResendFixEnum` or empty): what the seller must fix before launching. The values are
  `payment`, `template`, `values`, `account`, `number`, `connection`, `file` and `plan`. These
  contacts are **included**, and the dashboard shows the fix with a link to the code's help section.
- `template_problem`: why the template can't be sent now (deleted, not approved, or `send_problem`).
  Empty when it can be sent.
- `header_file_missing`: the mapped header file was deleted. The launch refuses it until the file
  is uploaded again (Personalise step).
- `existing_draft_id`: an open draft already made for this campaign and code. Creating returns it.
- `409 invalid_campaign_transition` when the campaign isn't finished or cancelled.

### `POST /api/v1/campaigns/{id}/resend-failed/` `{"error_code"?: "130429"}`

- **201**: a new draft (`Campaign`). It has:
  - the same template and template snapshot, the same number, and a copy of the variable mapping
    (body and button values, the header file, the offer code);
  - no schedule;
  - `name` "Resend: <name>", at most 120 characters;
  - `audience` = `{"tag_ids": [], "match": "any", "contact_ids": [included contacts]}`, the first
    5,000 by contact id;
  - `resent_from: {id, name}` and `resend_error_code` (empty for every failed contact). Both are
    read-only and never taken from the request.
- **200**: the open draft made before for the same campaign and code (a double click, or two
  members at once).
- 409:
  - `feature_not_available` (`campaigns`);
  - `invalid_campaign_transition`;
  - `nothing_to_resend` (nobody is included);
  - `template_not_approved` (the template was deleted).

## Who is left out

Each failed contact gets one reason, checked in this order:

| `reason` | Rule |
|---|---|
| `opted_out` | The contact has opted out now. |
| `unconfirmed` | `network_unknown`, `invalid_response`: UpChatz couldn't confirm it wasn't sent, so it may have been delivered. |
| `cannot_help` | 131026 (not on WhatsApp), 131050 (stopped marketing), 130472 (Meta experiment), 131021 (own number), 130497 (country), 1026 (message type). The help guide says "Can I resend? No" for these, and no fix on the seller's side changes that. |
| `not_opted_in` | A marketing template, and no marketing opt-in is recorded. |
| `invalid` | The contact has no WhatsApp id. |
| `already_resent` | The contact is in another resend of this campaign (see below). |
| `wait_24_hours` | 131049 (Meta's per-user marketing limit) less than 24 hours ago, by the recipient's `failed_at`. `available_at` says when the last of them can be resent. |
| `over_limit` | More than 5,000 included contacts. A later resend picks up the rest. |

Everyone else is included. Codes with a `fix`:

| `fix` | Codes |
|---|---|
| `payment` | 131042 |
| `template` | 132001, 132005, 132007, 132015, 132016, 131066, `template_not_approved` |
| `values` | 132000, 132012, 131009, 131008, 100, 135000, `invalid_parameters`, `invalid_offer_code` |
| `account` | 131031, 368, 131064, 131057 |
| `number` | 131048, 133010, 131045, 33, 131037, `phone_number_not_registered` |
| `connection` | 190, 0, 10, 3, 131005, 200–299, `whatsapp_not_connected` |
| `file` | 131053, `media_unavailable`, `header_file_missing` |
| `plan` | `plan_ended`, `trial_required`, `feature_not_available` |

When Meta's payment problem is still active, the dashboard warns strongly in the dialog and at the
draft's review step. This is the `meta_payment` alert from `GET /api/v1/analytics/alerts/`, the same
rule as `apps.analytics.alerts.payment_issue_active`. The backend doesn't block the launch for it.

## Double sends

- **Lock.** Creating locks the source campaign's row (`select_for_update`). A double click, or two
  members at once, therefore run one after the other. The second one finds the open draft
  (`resent_from` = source, same `resend_error_code`, status `draft`) and returns it with 200.
- **Earlier resends** are the campaigns whose `resent_from` is this campaign. A contact is
  `already_resent` when either:
  - it is a recipient of a launched one with status pending, queued, sent, delivered or read; or
  - it is in the `audience.contact_ids` of another one still in draft.

  A contact that failed again in a resend can be included again.
- A resend of a resend points at the campaign it was made from. It doesn't point at the first
  campaign.

## Schema

`Campaign.resent_from` is a nullable FK to `Campaign` (SET_NULL, indexed). `Campaign.resend_error_code`
is a `CharField` with `db_default=""`. Both were added in migration `campaigns.0003`, which only
adds columns to the campaigns table.
