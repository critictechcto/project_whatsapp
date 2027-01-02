# Workspace alerts

One list of the problems UpChatz already stores, for the dashboard's banner, nav marks and alerts
list. Backend: `apps/analytics/alerts.py` (read-only over the other apps' rows, no Meta calls).
Dashboard: `features/dashboard/alerts/`.

## `GET /api/v1/analytics/alerts/`

Every member, any plan. Computed on each request from stored state, so each alert clears itself once
the state changes. A fixed number of queries (under twenty-five), whatever the workspace's size. The
workspace's part is cached for 30 s (`analytics:alerts:v<ALERTS_CACHE_VERSION>:<workspace>`, bumped when `Alert` or the rules change; 3 since `order_alert_unsent`); the member's seen state and
email are read on every request.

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
  `POST /api/v1/analytics/alerts/seen/` `{"key": "..."}` (204, idempotent, per member; 400
  unless the campaign, template or order alert (`AlertMessage` of an order kind) exists in the
  workspace).
- `whatsapp_account_count`: connected accounts; the dashboard names the account only when above 1.

### Stage 1 kinds

| kind | level | source |
|---|---|---|
| `meta_payment` | urgent | newest 131042 on the account (last 30 days) has no template Meta confirmed after it: delivered, read, or sent with Meta's sent webhook (pricing category) or five minutes without a failure |
| `access_lost` | urgent | account `disconnected` with "Reconnect required" (token refused, or Meta's disconnect webhook), or the rule for 190/0/102 after the latest reconnect (`subscribed_at`) |
| `account_restricted` | urgent | account `restricted`/`disabled`, or the rule for 131031/368 |
| `whatsapp_setup_failed` | urgent | account `onboarding_status = failed` |
| `number_not_registered` | urgent | number `registration_status = failed` (not coexistence), or the rule for 133010/131045 on that number |
| `display_name_not_approved` | urgent | the rule for 131037 on that number |
| `campaign_paused` | urgent | campaign `paused` by UpChatz: `Campaign.is_paused_by_problem` (a reason in `last_error` that isn't a note such as the 131049 limit or a restriction note). `code` = `Campaign.pause_code`: Meta's `last_error_code`, or UpChatz's code for its fixed pause texts (`plan_ended`, `trial_required`, `header_file_missing`, `template_not_approved`, `whatsapp_not_connected`, `phone_number_not_registered`); "" when unknown. The dashboard words it with the failure list's short reason, e.g. "paused: there is a problem with your payment method at Meta (131042)", and the generic wording only for "" |
| `number_limited` | attention | the rule for 131048 on that number |
| `template_category_limit` | attention | the rule for 131064 on the account (cleared like `meta_payment`) |
| `quality_low` | attention | number quality `RED` or Meta status `FLAGGED` |
| `display_name_declined` | attention | number `name_status` `DECLINED`/`EXPIRED` |
| `campaign_speed_limit` | attention | a running or paused campaign with recipients failed with 130429 in the last hour |
| `campaign_failures` | attention | a campaign finished in the last 14 days with at least 10 failed recipients and at least 20 % of those it tried (total minus skipped), until the member opens it |
| `quality_medium` | info | number quality `YELLOW` |
| `whatsapp_not_connected` | info, setup | no number on a connected account (and no reconnect alert) |

### Stage 2 kinds

| kind | level | source |
|---|---|---|
| `plan_ended` | urgent, listed first | subscription halted, cancelled or expired; owner acts |
| `email_not_verified` | attention, setup | the member's own `email_verified_at` is empty (per member) |
| `trial_not_started` | attention, setup | subscription `awaiting_payment`; only the owner can act |
| `autopay_failed` | attention | subscription `pending` with `payment_grace_ends_at`: a charge retried, or a plan change's first charge not captured yet (no stored marker tells them apart, so it reads "hasn't gone through yet"); `since` = the deadline; owner acts |
| `template_disabled` / `template_paused` | attention | a template Meta disabled or paused that a draft/scheduled/running/paused campaign (with `campaigns`), an active automation rule (keyword rules only with `keyword_automations`) or an active flow's published graph (with `chatbot_flows`) still sends; `count` = how many; listed before rejected ones within the limit of 20 |
| `store_payment_invalid` | attention | the store's `PaymentAccount.status = invalid` (the gateway rejected the keys); `code` = provider; needs `commerce` |
| `catalog_problem` | attention | `MetaCatalog.status` `permissions_missing` or `error`; `code` = that status; area `catalog`; needs `commerce` |
| `order_alert_unsent` | attention | order alerts to the seller's WhatsApp (see "Order alerts not sent" below); area `orders`; every member acts (`viewer`), owners and admins also get "Check alert numbers"; needs `commerce` |
| `trial_ending` | attention | trialing and `trial_ends_at` within 3 days; owner acts |
| `plan_ending` | attention | active, prepaid or cancelling at period end, and `current_period_end` within 3 days; owner acts |
| `template_rejected` | attention | a template Meta rejected in the last 14 days, until the member opens it (`seen_key template_rejected:<id>`) |

Left out, because UpChatz doesn't store the state: template quality drops short of a pause, Meta
business verification, store order-update templates that Meta paused (not campaigns, rules or
flows), buyer payment links failing one by one, and a Meta catalog product rejected by review (one
product, not the connection).

Campaign kinds need the plan's `campaigns` feature.

### Order alerts not sent (`order_alert_unsent`)

One alert for the workspace (no subject) while any order alert (`seller_alerts.AlertMessage` of kind
`new_order`, `new_booking`, `needs_attention` or `order_cancelled`) ended `failed` in the last
48 hours (`updated_at`, when it was closed), counting:

- `network_unknown`: no clear answer from Meta, or the worker died mid-send, so Meta may or may not
  have delivered it;
- Meta's own code (a refusal, not retried or out of retries);
- `expired` only when the alert waited 6 hours or more unsent (`updated_at >= created_at + 6 h`):
  the seller was never told of the order in time, e.g. while the workers were down. An alert the
  sweep closed sooner as `expired` means the order moved on (or the number or order is gone), so
  the seller or buyer already acted: not counted.

Never counted: `not_sent` (the number no longer gets that alert, or the order is gone),
verification and command-reply messages, and rows still `queued`/`sending` or sent.

- `count` = those failures; `since` = the newest one's `updated_at`.
- `code` = `network_unknown` when any of them is `network_unknown`, else the newest one's code. The
  dashboard says "N order alerts may not have reached your WhatsApp. Check Orders." for
  `network_unknown` and "N order alerts weren't sent to your WhatsApp. Check Orders." otherwise
  (singular for 1), with "Check orders" linking to Orders. The mark is on Orders (readable by every
  member), so `action_role` is `viewer`. Owners and admins also get "Check alert numbers" linking to
  Store > Alerts (`store/alerts`), where alerts that keep failing are fixed: a second action the
  dashboard adds for this kind only (`adminAction` in `alerts/copy.ts`, shown when the member
  `can('admin')`); the API has one `action_role` per alert and is unchanged. Agents and viewers see
  only "Check orders". It shows only while the alert does; visibility and clearing are unchanged.
- `seen_key` = `order_alert_unsent:<newest failure's id>`. Opening Orders or Store > Alerts posts it,
  so it stops showing for that member; a newer failure has a new key and brings it back (with every
  failure of the window in `count`). It also clears for everyone once the newest failure is older
  than 48 hours.
- One aggregate query (count, `network_unknown` count, newest time) on the workspace's
  `AlertMessage` rows, plus one for the newest row's id and code only when there are failures.
  Analytics only reads `AlertMessage`; the codes mirror `seller_alerts` (tests check they match).

One cause, one alert: a campaign paused with 131042, 190/0/102 or `whatsapp_not_connected`, 131031/368,
133010/131045 or `phone_number_not_registered`, or 131037 joins the matching urgent account or number
alert (`meta_payment`, `access_lost`, `account_restricted`, `number_not_registered`,
`display_name_not_approved`) for its WABA or number when that alert is showing: it is listed in that
alert's `campaigns` (subjects) instead of as a `campaign_paused` alert. The dashboard adds "UpChatz
paused N campaigns because of this: resume them once it's fixed." and links them in the alerts list. 131048 and 131064 pauses stay separate
(their account alerts are only attention). Single failed messages (131026, 131049 and the
like) are never alerts. The "rule" clears after one message Meta accepts on the same number
(number-level codes) or any number of the same account (account-level codes).

`analytics/meta-spend/` `payment_issue.active` uses the same 131042 rule.

## Dashboard

- The banner (`AlertBanner`) shows the first alert that is urgent or an attention-level setup step,
  plus "and N more" (all other alerts), which opens the list (`AlertsProvider`). "Hide for this
  session" hides it in sessionStorage (`upchatz.alertsHidden`) for those keys only; a new alert
  brings it back, and the nav marks stay. The trial and plan gates can't be hidden, not even by hiding another alert shown with them.
- It replaced the shell's separate banners: the email reminder (`email_not_verified`, keeps
  "Dismiss email reminder" and `upchatz.verifyBannerDismissed`), the trial strip
  (`trial_not_started`, region "Trial", `TrialReminder` with prices from the API), and the Home and
  Analytics payment banners (`meta_payment`). The dashboard drops billing and email alerts at once
  when the subscription or `me` says they are over.
- Nav marks: an icon per level (triangle, circle with "!", "i") on the item, on its section while
  collapsed, and on the phone menu button; the words are the control's `aria-describedby`, so its
  name stays the page's name. Areas the member can't see get no mark.
- Refreshed every 60 s, on window focus, 4 s after a `campaign.progress` (not running) or a
  `message.status` failed frame, and when the subscription status or email confirmation changes.

## `GET /api/v1/campaigns/{id}/failure-reasons/`

`{"total_failed": 37, "reasons": [{"error_code": "130429", "count": 30}, ...]}`: one aggregate over
every failed recipient of the campaign (the `(campaign, status)` index), largest first. The
recipients list takes `?error_code=` to show one code's recipients.
