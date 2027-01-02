# Workspace alerts

One list of the problems UpChatz already stores, for the dashboard's banner, nav marks and alerts
list. Backend: `apps/analytics/alerts.py` (read-only over the other apps' rows, no Meta calls).
Dashboard: `features/dashboard/alerts/`.

## `GET /api/v1/analytics/alerts/`

Every member, any plan. Computed on each request from stored state, so each alert clears itself once
the state changes. A fixed number of queries (about ten), whatever the workspace's size.

```json
{
  "alerts": [
    {
      "key": "meta_payment:<waba uuid>",
      "kind": "meta_payment",
      "level": "urgent",
      "area": "whatsapp",
      "setup": false,
      "subject": {"type": "waba", "id": "<uuid>", "name": "Sharma Sweets"},
      "code": "131042",
      "count": 3,
      "since": "2027-01-02T10:00:00+05:30",
      "action_role": "admin",
      "seen_key": ""
    }
  ],
  "whatsapp_account_count": 1
}
```

- `level`: `urgent` (sending or selling is stopped), `attention`, `info`. Sorted by level, then kind
  (the order of `ALERT_KINDS` in `apps/analytics/schema_enums.py`), then newest.
- `area`: the dashboard area holding the fix; the nav item with the same id gets the mark.
- `action_role`: the lowest role that can fix it. Members below it are told to ask an owner or admin.
- `seen_key`: set on alerts that last until their page is opened; the page posts it to
  `POST /api/v1/analytics/alerts/seen/` `{"key": "..."}` (204, idempotent, per member).
- `whatsapp_account_count`: connected accounts; the dashboard names the account only when above 1.

### Stage 1 kinds

| kind | level | source |
|---|---|---|
| `meta_payment` | urgent | newest 131042 on the account has no outbound message accepted by Meta after it (wamid, status sent, delivered or read), in the last 30 days |
| `access_lost` | urgent | account `disconnected` with "Reconnect required" (token refused, or Meta's disconnect webhook), or the same rule for 190/0/102 |
| `account_restricted` | urgent | account `restricted`/`disabled`, or the rule for 131031/368 |
| `whatsapp_setup_failed` | urgent | account `onboarding_status = failed` |
| `number_not_registered` | urgent | number `registration_status = failed` (not coexistence), or the rule for 133010/131045 on that number |
| `display_name_not_approved` | urgent | the rule for 131037 on that number |
| `campaign_paused` | urgent | campaign `paused` with a `last_error` (UpChatz paused it; a manual pause has none) |
| `number_limited` | attention | the rule for 131048 on that number |
| `template_category_limit` | attention | the rule for 131064 on the account |
| `quality_low` | attention | number quality `RED` or Meta status `FLAGGED` |
| `display_name_declined` | attention | number `name_status` `DECLINED`/`EXPIRED` |
| `campaign_speed_limit` | attention | a running or paused campaign with recipients failed with 130429 |
| `campaign_failures` | attention | a campaign finished in the last 14 days with at least 10 failed recipients and at least 20 % of those it tried (total minus skipped), until the member opens it |
| `quality_medium` | info | number quality `YELLOW` |
| `whatsapp_not_connected` | info, setup | no number on a connected account (and no reconnect alert) |

Campaign kinds need the plan's `campaigns` feature. Single failed messages (131026, 131049 and the
like) are never alerts. The "rule" clears after one message Meta accepts on the same number
(number-level codes) or any number of the same account (account-level codes).

`analytics/meta-spend/` `payment_issue.active` uses the same 131042 rule.

## Dashboard

- The banner (`AlertBanner`) shows the first alert that is urgent or an attention-level setup step,
  plus "and N more" (all other alerts), which opens the list (`AlertsProvider`). "Hide for this
  session" hides it in sessionStorage (`upchatz.alertsHidden`) for those keys only; a new alert
  brings it back, and the nav marks stay.
- Nav marks: an icon per level (triangle, circle with "!", "i") on the item, on its section while
  collapsed, and on the phone menu button; the words are the control's `aria-describedby`, so its
  name stays the page's name. Areas the member can't see get no mark.
- Refreshed every 60 s, on window focus, and 4 s after a `campaign.progress` (not running) or a
  `message.status` sent/failed frame.

## `GET /api/v1/campaigns/{id}/failure-reasons/`

`{"total_failed": 37, "reasons": [{"error_code": "130429", "count": 30}, ...]}`: one aggregate over
every failed recipient of the campaign (the `(campaign, status)` index), largest first. The
recipients list takes `?error_code=` to show one code's recipients.
