# Developer API contract (v1)

A business's own server sends one approved WhatsApp template to one person, for example a welcome message when someone signs up on its website. No campaign and no typing numbers into UpChatz.

Backend: `apps.developer_api`. Dashboard: area `features/dashboard/developer` (section Workspace). Help guide: `/help/developer-api/`. Conventions from `docs/contracts/wave-2.md` apply (error envelope, roles, cursor pagination), except where this document says the public API differs.

**Not in v1:** campaigns by API, chat replies or free-form messages, outbound webhooks, several recipients in one request, reading contacts or messages, test keys.

## Plans

- **Every plan gets API keys**, the trial included (the user: "all plan have API support according to feature that plan has"). There is no `api_access` check: that feature key stays in `apps.billing.entitlements.FEATURES` but nothing reads it (reserved; see "Open decisions").
- **Access stops when sending stops.** The send request runs `apps.inbox.sending.check_can_send`: 409 `trial_required` while the subscription awaits payment, 409 `plan_ended` once access has ended. Key management and the activity list keep working so the owner can see why.
- **Template categories follow the plan's features.** One mapping in `apps/developer_api/policy.py`:

  ```python
  CATEGORY_FEATURES = {
      "UTILITY": None,            # every plan
      "MARKETING": "campaigns",   # Marketer, Complete (and the trial), legacy Starter/Growth/Pro
  }
  ```

  A category missing from the mapping is refused. MARKETING by API needs `campaigns` because a loop over this endpoint is a campaign; without it: 409 `feature_not_available`, `details: {"feature": "campaigns"}`. The user confirmed: Seller sends no marketing by API.
- **Meta can re-categorise a template** (for example UTILITY to MARKETING, sometimes at once; webhook `template_category_update`). The new category is stored by `message_templates.receivers.on_template_category_updated` and by sync (`services._upsert_from_meta`). The rule runs with the category **at request time** and **again at dispatch** (dispatch is asynchronous). At dispatch, a template that is now MARKETING is sent only if the plan has `campaigns` and the request had `marketing_permission: true`; otherwise the message fails with code `template_now_marketing` and "Meta now treats this template as marketing…", naming the plan rule or `marketing_permission`. That code is used only when the category BECAME marketing: a marketing template whose plan lost `campaigns` fails with `feature_not_available`, and a template Meta moved to a category the API can't send (authentication) fails with `template_not_supported`. This uses a small hook in `apps.inbox.sending` (`register_dispatch_check(source, check)`, run by `check_dispatch_policy` for template messages of that source).
- **AUTHENTICATION templates are refused in v1** (400 `template_category_not_supported`): the code would be stored and shown in the inbox.
- **Legacy plans** (starter, growth, pro; inactive, still serving old subscriptions): all three have `campaigns`, so they may send UTILITY and MARKETING. Their `contacts` limits (5,000 / 25,000 / 100,000) apply when the API creates a new contact (409 `quota_exceeded`, `details: {"metric": "contacts", ...}`). Current plans have unlimited contacts.

## Keys

- Format: `upc_live_` + 43 URL-safe characters (`secrets.token_urlsafe(32)`, 256 random bits). The **prefix** shown in the dashboard is the first 8 characters after `upc_live_` (`upc_live_Ab3dE9xY…`).
- Stored as SHA-256 of the full key (unique index), never the key itself. Lookup by hash, then `hmac.compare_digest`. A slow hash isn't needed: the key is random, not a password.
- The full key is returned **once**, in the create response. Never logged, never in error messages, never in Django admin (admin shows name, prefix, dates), never sent to Sentry (`common.error_reporting` drops the `Authorization` header and request bodies; a test checks it).
- Create and cancel: **admin and owner**. The whole dashboard area (keys and activity) is admin and owner only.
- At most **10 active keys** per workspace (409 `api_key_limit`).
- Cancelling takes effect on the next request (every request reads the key row; nothing is cached). Cancelled keys stay listed (status `cancelled`) so the activity list can name them; they can't be restored.
- `last_used_at` is updated at most once a minute per key.
- **The workspace comes only from the key.** A request with an `X-Workspace-ID` header is refused with 400 `workspace_header_not_allowed` (chosen over ignoring it, so a client never believes the header picks a workspace).
- **A key opens only the public API** (`ApiKeyAuthentication`, on the public views only). Dashboard views keep JWT only, so a key there is a 401; a dashboard JWT on the public API is a 401 `invalid_api_key`. Tests cover both directions.
- **When the creator leaves or is demoted** (decided by the user): keys belong to the workspace and keep working, because cancelling them would silently stop the business's welcome messages. The list shows who created each key and marks keys whose creator is no longer a member ("Creator has left") with a warning for owners and admins: "This person may still have the key. Create a new key, update the website, then cancel this one." Any admin or owner can cancel any key.

## Public API

Server to server only. Base URL `https://app.upchatz.com/api/v1/developer/`. JSON only.

- `Authorization: Bearer upc_live_…` on every request.
- **No CORS**: `CORS_URLS_REGEX` in `config/settings/base.py` excludes `/api/v1/developer/messages`, so browsers get no `Access-Control-Allow-*` headers and can't call it. The guide says: never call it from a browser or a phone app.

### `POST messages/` (with or without the trailing slash) → 202 `DeveloperMessageAccepted`

Request `DeveloperMessageRequest`:

| Field | Type | Rules |
|---|---|---|
| `phone` | string | Required. E.164: `+`, country code, number, digits only (`+919876543210`). Never guessed: no `+` is 400 `invalid_phone`. |
| `name` | string | Optional, ≤ 255. Used only for a new contact or a contact with no name; an existing name is never overwritten. |
| `template` | string | Required. The template's name as in WhatsApp Manager. |
| `language` | string | Optional (`en`, `en_US`, `hi`…). Required when the name exists in more than one language. |
| `values` | string[] | Body values `{{1}}`, `{{2}}`… in order. Default `[]`. Each 1–1024 characters, no new lines or tabs, no more than 4 spaces in a row (Meta's rules). |
| `whatsapp_permission` | boolean | Required, must be `true`: the person agreed to get WhatsApp messages from the business. |
| `marketing_permission` | boolean | Default `false`. Required `true` for MARKETING templates: the person agreed to marketing messages. |
| `reference` | string | Required. 1–100 characters: letters, digits, `.` `_` `-` `:`. The client's own id for this message (for example its user id plus `welcome`). |
| `from_number` | string | Optional. The business number to send from, in E.164 as shown on the WhatsApp page. Default: the workspace's default number. |

What happens, in order (the first failure answers):

1. Body size, before anything reads it (411 `length_required` without a Content-Length, 413 `request_too_large` over 16 KB). Then the key: a valid key is counted against its per-key and per-workspace minute limits at once (429), whatever its IP did; a missing, wrong or cancelled key meets the failed-key limit per IP (429) and is counted by it, then gets 401 `invalid_api_key`. Then the key in the URL or body (400), `X-Workspace-ID` (400), JSON only (415). Every refusal after a valid key is therefore inside the key's rate limits.
2. Body (400 `invalid` with field errors, 400 `invalid_phone`, 400 `permission_required` when `whatsapp_permission` isn't `true`).
3. Reference: an **accepted** request with this reference already exists in the workspace →
   - same body → the original result again (status 202, same `id`, `replayed: true`); nothing is sent again;
   - different body → 409 `reference_conflict`.
   "Same body" compares the validated fields (phone, name, template, language, values, both permissions, from_number), not the key used.
4. Plan: 409 `trial_required` / `plan_ended`.
5. Number: 404 `phone_number_not_found` (`from_number` isn't a number of this workspace), 409 `whatsapp_not_connected`, 409 `phone_number_not_registered` (`sending.check_phone_number`).
6. Template, among the sending number's WhatsApp Business Account: 404 `template_not_found` (`details.languages` lists the languages of that name, if any), 400 `language_required` (`details.languages`), then the category rule with the template's current category: 400 `template_category_not_supported` (AUTHENTICATION), 409 `feature_not_available` (MARKETING without `campaigns`), 400 `marketing_permission_required` (MARKETING without `marketing_permission: true`); then 409 `template_not_approved`, 400 `template_not_supported` (see below), 400 `wrong_value_count` (`details: {"expected", "given"}`).
7. (Merged into 6.)
8. Contact: 409 `contact_opted_out` if the person opted out (STOP, the dashboard, Meta's marketing opt-out); 409 `quota_exceeded` if a new contact would pass the plan's limit.
9. Accepted, in one transaction: the reference row, the contact (created or found), the marketing opt-in (whenever `marketing_permission` is `true`), and `apps.inbox.sending.send_message(..., source="api", source_ref=<request id>, idempotency_key="developer-api:<request id>")` (keyed on the request row, not the reference, so a reference reused after it is forgotten never meets an old message), which runs the policy checks again. Any refusal rolls the whole transaction back.

`template_not_supported` (v1 sends body values only), with a message naming the reason: `message_templates.services.send_problem` (carousel, limited-time offer, product or catalog buttons, location header), a picture/video/document header, a text header with a variable, a URL button with a variable, a copy-code button, OTP buttons.

**A refused request never uses up its reference**: the reference is reserved only by an accepted row (a partial unique constraint), so the client fixes the problem and retries with the same reference. Concurrent requests with the same reference: the database constraint lets one through; the others wait for it and then get the replay (or 409 if the body differs). `send_message`'s idempotency key is a second guard.

Response `DeveloperMessageAccepted` (202):

| Field | Type |
|---|---|
| `id` | uuid, this request |
| `reference` | string |
| `status` | `"accepted"` |
| `message_status` | `queued` \| `sending` \| `sent` \| `delivered` \| `read` \| `failed` (the message's status now) |
| `phone` | string, E.164 |
| `template` | `{name, language, category}` |
| `created_at` | datetime |
| `replayed` | boolean, true when the reference was already accepted |

**Accepted means queued, not delivered.** Delivery results (sent, delivered, read, failed and why) come from Meta's status webhooks through the existing message status events and show in the dashboard activity list. There are no outbound webhooks in v1.

### Consent and permission

- `whatsapp_permission: true` is required on every request. The contacts consent model (`ConsentEvent`) covers marketing only, so a general permission is **not** turned into a marketing opt-in. It is recorded on the request row instead (`permission_at`, key name, reference, time): that row is the evidence, kept with the request for 90 days (then the row is stripped to hashes; see "Request log changes").
- `marketing_permission: true` (whatever the category: the client says the person agreed to offers) records a marketing opt-in with `contacts.services.record_opt_in(source="api", evidence="Developer API key '<name>', reference '<ref>'")`, time = the request time. Without it a MARKETING template is refused. Recording it for a UTILITY template too means a template Meta later re-categorises as marketing still passes the inbox's opt-in check at dispatch. UTILITY templates need no marketing opt-in (as everywhere in UpChatz).
- **An opt-out is never undone.** The contact row is locked and an opted-out contact is refused (409 `contact_opted_out`) before anything is recorded; `record_opt_in` is never called for them. Opted-out people get nothing, whatever the category.

### Rate limits

| Limit | Default | Counted |
|---|---|---|
| Per key | 60 requests / minute | every authenticated request |
| Per workspace | 120 requests / minute | every authenticated request, all keys together |
| Failed keys per IP | 20 / minute | missing, wrong or cancelled keys; past it further failed lookups from that IP get 429 until the minute ends. A valid key is never blocked by it (the key is looked up first) |
| Failed keys, unknown IP | 60 / minute, shared | the same, for every request whose address is unknown (one shared bucket, as high as one key's minute limit because it is shared). Like the per-IP limit it only ever refuses requests without a valid key, and the dashboard never meets it |
| Key creation | 20 / hour per workspace | dashboard `POST developer/keys/`; 429 `throttled` (each create emails every owner and admin); fails open if the cache is down |

Over a limit: 429 `throttled`, `Retry-After` header (seconds), `details: {"limit": "key" | "workspace" | "ip", "retry_after": n}`. Fixed one-minute windows in the Django cache (Redis). Override with the optional setting `DEVELOPER_API_RATE_LIMITS = {"key": n, "workspace": n, "ip_failures": n, "ip_failures_unknown": n}`.

**If the cache is down** (a warning is logged, never the key):
- the per-key and per-workspace limits fall back to an indexed count of the requests logged in the last minute (`ApiRequest` rows, indexes `(api_key, created_at)` and `(workspace, created_at)`; at most `limit` rows are read), against the same limits, with 429 and `Retry-After` (when the oldest counted request leaves the minute). Sending never becomes unlimited;
- the failed-keys-per-IP limit fails open (failures have no rows to count): the key check itself reads Postgres, so a wrong key is still refused, and keys are 256-bit random, so guessing isn't practical.
Tests cover both.

### Errors

Every error is `{"error": {"code", "message", "details"}}`. Stable codes:

| HTTP | Code | When |
|---|---|---|
| 400 | `invalid` | A field is missing or wrong; `details` has one list of messages per field |
| 400 | `invalid_phone` | `phone` (or `from_number`) isn't E.164 |
| 400 | `permission_required` | `whatsapp_permission` isn't `true` |
| 400 | `marketing_permission_required` | MARKETING template without `marketing_permission: true` |
| 400 | `workspace_header_not_allowed` | `X-Workspace-ID` was sent |
| 400 | `language_required` | The template name exists in several languages |
| 400 | `template_category_not_supported` | AUTHENTICATION template |
| 400 | `template_not_supported` | The template needs something v1 can't send (header file, button variable…) |
| 400 | `wrong_value_count` | `values` has the wrong number of items |
| 401 | `invalid_api_key` | Key missing, wrong or cancelled (one message for all three) |
| 404 | `template_not_found` | No template with that name (and language) on the sending number's account |
| 404 | `phone_number_not_found` | `from_number` isn't one of the workspace's numbers |
| 409 | `reference_conflict` | The reference was already accepted with a different body |
| 409 | `trial_required` | The trial or plan isn't paid yet |
| 409 | `plan_ended` | The plan has ended |
| 409 | `feature_not_available` | MARKETING template on a plan without campaigns |
| 409 | `template_not_approved` | The template isn't approved (yet) |
| 409 | `whatsapp_not_connected` | No default number, or the account must reconnect |
| 409 | `phone_number_not_registered` | The number isn't registered for sending |
| 409 | `contact_opted_out` | The person opted out |
| 400 | `template_not_supported` | Also: named variables such as `{{first_name}}` (only numbered `{{1}}` are filled) |
| 411 | `length_required` | No Content-Length (chunked bodies are refused) |
| 413 | `request_too_large` | Body over 16 KB |
| 415 | `unsupported_media_type` | Not JSON |
| 429 | `daily_limit_reached` | The workspace's daily cap |
| 500 | `server_error` | Unexpected error; still with `X-Request-Id` and a log row. Send the same request again with the same reference |
| — | `template_now_marketing`, `feature_not_available`, `template_not_supported`, `api_key_cancelled` | Not HTTP errors: failure codes on an accepted message stopped at dispatch (activity list) |

Every error's `details` is an object that always has `request_id`, plus the fields named above.
| 409 | `quota_exceeded` | A new contact would pass the plan's contact limit |
| 429 | `throttled` | Rate limit; wait `Retry-After` seconds |

## Dashboard API (JWT, `X-Workspace-ID`, admin and owner)

- `GET developer/keys/` → `DeveloperApiKey[]` (not paginated; at most 10 active plus cancelled ones, newest first).
- `POST developer/keys/` `{name}` (1–80 characters) → 201 `DeveloperApiKeyCreated` = `DeveloperApiKey` + `key` (the full key, this once). 409 `api_key_limit` at 10 active keys.
- `POST developer/keys/{id}/cancel/` → 200 `DeveloperApiKey` (cancelling a cancelled key is a no-op).
- `GET developer/requests/?outcome=accepted|refused&reference=` → cursor page of `DeveloperApiRequest`, newest first.

`DeveloperApiKey`: `id`, `name`, `prefix`, `status` (`active` \| `cancelled`), `created_at`, `created_by_name` (string, "" if the user was deleted), `created_by_is_member` (boolean), `last_used_at` (nullable), `cancelled_at` (nullable), `cancelled_by_name`.

`DeveloperApiRequest`: `id`, `created_at`, `reference`, `key_name`, `phone_masked` (`+9198******10`, "" when the phone was invalid; only the masked number is stored), `template_name`, `template_language`, `template_category`, `outcome` (`accepted` \| `replayed` \| `refused`), `status` (`refused` or the message status: `queued` \| `sending` \| `sent` \| `delivered` \| `read` \| `failed`), `error_code`, `error_message` (the refusal code and message; for a failed message, the message's `error_code`/`error_message`, which `FailureHelpLink` explains), `message_id` (nullable).

Every request is logged (see "Request log"): requests with a valid or cancelled key in the workspace's log, rate-limited ones grouped; requests without a usable key only in the platform log. Retention: see "Request log changes".

## Models and migrations (additive only)

`developer_api/0001_initial` creates two tables; nothing else changes.

- `ApiKey` (`TenantScopedModel`): `name`, `prefix`, `key_hash` (unique), `created_by` (FK user, SET_NULL), `last_used_at`, `cancelled_at`, `cancelled_by` (FK user, SET_NULL).
- `ApiRequest` (`TenantScopedModel`): `api_key` (FK, SET_NULL), `key_name` (snapshot), `reference`, `body_hash`, `outcome` (`accepted` \| `replayed` \| `refused`), `error_code`, `error_message`, `phone_masked`, `template_name`, `template_language`, `template_category` (at acceptance), `contact` (FK, SET_NULL), `message` (FK `inbox.Message`, SET_NULL), `marketing_permission`, `permission_at`. Partial unique constraint `(workspace, reference_hash) WHERE outcome = 'accepted'` (a keyed hash of the reference, checked under `SECRET_KEY_FALLBACKS` too); indexes `(workspace, created_at)` and `(api_key, created_at)`.

Cross-app imports (all already allowed): `apps.inbox.sending`, `apps.inbox.models`, `apps.contacts.services`/`models`, `apps.message_templates.services`/`models`, `apps.billing.entitlements`, `apps.whatsapp.models`, `apps.tenants.models`.

Outside the app: `config/settings/base.py` `CORS_URLS_REGEX` (approved); `apps/inbox/sending.py` `register_dispatch_check` (a generic hook, about 15 lines).

## Decisions

1. Keys of a member who leaves keep working, with the "Creator has left" mark and warning (user, 1 January 2027).
2. The unused `api_access` feature key stays; nothing checks it (user).
3. Rate limits 60/min per key, 120/min per workspace (user).
4. **Open: release.** Built only; release needs the user's yes.

## Asking people for permission (developer guide)

Meta's opt-in guidance (developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in) says the opt-in must clearly state that the person is opting in to receive communication from the business and must name the business; it adds that the opt-in "can be general and not specifically for WhatsApp". We still recommend naming WhatsApp. The guide suggests a sign-up checkbox "I agree to receive account updates from [business name] on WhatsApp." (→ `whatsapp_permission`) and a **separate** box for offers (→ `marketing_permission`). It says a welcome message with offers or promotion is likely to be treated as marketing, and that Meta decides the category (template categorization guidelines), with hedged wording.

## Security (release condition)

Added on the user's request (1 January 2027). Later options, not built: IP allow-lists per key, request signing (HMAC), test keys.

1. **Daily cap (damage limit for a stolen key).** At most `daily_limit` **accepted** requests per workspace in any rolling 24 hours, counted from the stored request rows (so it holds when the cache is down), inside the accept transaction under a lock on the workspace's settings row (exact under concurrency). Default **1,000**, hard maximum **10,000**, minimum 1. Why: under Meta's current rules a business portfolio starts with a messaging limit of 250 people a day and moves up through 2,000, 10,000, 100,000 and unlimited (limits set by Meta; `docs/contracts/messaging-limits.md`). A sign-up welcome flow rarely needs more than 1,000 a day, so the default caps what a leaked key can send at about a normal day's volume, and the maximum of 10,000 matches the tier a growing business reaches; larger volumes belong in campaigns. Over the cap: 429 `daily_limit_reached`, `Retry-After` (when the oldest counted request leaves the 24 hours), `details: {"limit", "retry_after"}`; the refusal is logged. Owners and admins change it on the keys page: `GET/PATCH developer/settings/` → `DeveloperApiSettings` `{daily_limit, daily_limit_max, daily_limit_default, accepted_last_24h}`. Stored in the model `DeveloperApiSettings` (one row per workspace, created on first use; additive, in `developer_api/0001_initial`, which is not deployed yet). A partial index `(workspace, created_at) WHERE outcome = 'accepted'` keeps the count cheap.
2. **Key changes are visible.** Creating or cancelling a key emails every owner and admin (`common.mail.send_templated_email` from the Celery task `developer_api.send_key_notice`, queued with `transaction.on_commit`, retried with `send_or_retry`): key name, prefix, who did it and when; never the key. A mail failure never undoes the key action. The key row keeps who created and cancelled it, and when; the list shows `last_used_at`.
3. **Safe replacement.** Several keys can be active at once (up to 10): create a new key, put it on the website, then cancel the old one. The guide has a "My key leaked" section: cancel the key first, then check the activity list.
4. **Strict input.** JSON only (415 `unsupported_media_type`); body at most 16 KB (413 `request_too_large`, checked before parsing); the body must be a JSON object; unknown fields are refused (400 `invalid`, `details.<field> = ["Unknown field."]`); lengths: `name` ≤ 255, `template` ≤ 512, `language` ≤ 16, `reference` ≤ 100 (letters, digits, `. _ - :`), at most 50 values of ≤ 1024 characters; control characters (Unicode Cc, line and paragraph separators, bidirectional overrides) are refused in every text field (the joiners Indian scripts and emoji need are allowed). Values are plain text: the dashboard shows them as text, never as HTML. The API fetches nothing from input (no links, no media), so there is no server-side request forgery path.
5. **The key only in the `Authorization` header.** A request with `upc_live_` in the URL query or in the body is refused with 400 `api_key_in_wrong_place` ("…If the key was in a URL, cancel it and create a new one.") and the key is never echoed. Logs: daphne's access log is on at its default verbosity and writes the raw URI; `common/access_log.py` (installed by `config/asgi.py`) makes every access-log line drop the query string and redact anything like `upc_live_…`, so nothing depends on the App Platform run command (see "Review fixes"). Log lines pass the `RedactApiKeys` filter on the console handler (`common/log_redaction.py`), so "Not Found: <path>" and the like can't hold a key; Sentry (`common.error_reporting`) sends no PII, no request bodies and no local variables, keeps only the `Content-Type`, `Content-Length` and `X-Workspace-ID` headers, and drops query strings (a test checks that the `Authorization` header and a key in the URL never survive). Every developer API response sends `Cache-Control: no-store` (the create response above all). The dashboard keeps the new key only in the dialog's component state (never localStorage, the react-query cache or analytics) and clears it when the dialog closes.
6. **One 401 for every bad key** (unknown, malformed, cancelled, inactive workspace): `invalid_api_key` with the same message. Error details only name things in the key's own workspace (its template languages, its numbers). What a key holder learns: `contact_opted_out` tells the business that one of its own contacts opted out, which it already sees in its dashboard and must respect; nothing says whether a number exists in another workspace or on WhatsApp. The guide says so.
7. **Current state on every request.** The key row (cancelled or not), the workspace, its subscription and its plan features are read from the database on every request; nothing is cached across requests. Dashboard roles are read from the membership on every request. **Queued messages of a cancelled key are stopped at dispatch** (the dispatch hook): they fail with `api_key_cancelled` ("Not sent: the API key was cancelled before it went out"). Reason: cancelling is what an owner does when a key leaked, so a burst queued with it must not go out. Dispatch normally follows within seconds, so a planned replacement loses nothing when the old key is cancelled after the website has switched.
8. **Privacy and retention.** Request rows store the masked phone only (the contact holds the full number), no values, and the error code and message. Every request row is deleted **90 days** after it was made, except accepted rows, which are stripped to hashes then and deleted after 12 months, by the daily beat task `developer_api.prune_requests`. **A reference is remembered for 12 months** (90 days with its details, then as hashes): within them the same reference never sends twice; after them it counts as new. The `whatsapp_permission` evidence on the row goes with it, so the guide tells businesses to keep their own record of the checkbox; marketing opt-ins stay in the contact's consent history (`ConsentEvent`).
9. **Owner and admin only, on the server.** The keys, activity and settings endpoints check the caller's role on every request (`read_role = write_role = admin`); hiding the nav item is only cosmetic. Tests try viewers and agents on every endpoint.
10. **Real client IP for the failed-key limit.** DRF's `get_ident` trusts `X-Forwarded-For`, which a client can fake. The developer API reads the address from the header named by the setting `CLIENT_IP_HEADER` (production: `do-connecting-ip`, which App Platform's ingress sets; DigitalOcean's support docs say `X-Forwarded-For` there holds the ingress address); when that header is set, nothing else is used (see "IP" below), and only without it (development and tests) `REMOTE_ADDR`; it never reads `X-Forwarded-For`. Keys are 256-bit random either way, so this limit is defence in depth. Setting it needs one line in `config/settings/prod.py`.

## Request log

The user's decision (1 January 2027): every API request is recorded with its core details, IP included, and the IP is visible to the business.

**Request id.** Every public API response has an `X-Request-Id` header (a UUID made when the request arrives), and every error envelope carries it in `details.request_id` (added to the details object; an error without details gets `{"request_id": …}`). A client quotes it to support; the log row has the same id.

**Workspace log** (`ApiRequest`, the same table as the reference rows above): every request whose key was found (active or cancelled) is recorded in the key's workspace.

| Recorded | Never recorded |
|---|---|
| time, request id, key name and prefix, IP, user agent (≤ 200 characters, control characters removed), method, path (no query string), HTTP status, our error code and message, time taken (ms), reference, template name, masked phone, the message link (if one was created), `new_ip` | the key or any part of a wrong key, the `Authorization` header, the raw body, template values, the person's name, the full phone |

- Outcomes: `accepted` (holds the reference), `replayed` (the same reference and body again; links the first message), `refused` (validation, policy, plan, cancelled key, and the limits below).
- **Flood-safe:** requests over the per-minute limits, over the daily cap, or made with a cancelled key are **aggregated**: one row per key, minute, IP and error code (at most 20 IPs per key a minute, the rest folded into one "other" row), with a `count`, upserted in the database (unique `(api_key, window_start, ip, error_code)`; works with the cache down). Requests refused before their body is read (`api_key_in_wrong_place`, `workspace_header_not_allowed`, `unsupported_media_type`) are grouped the same way. Every single row comes from a request that passed the per-key and per-workspace minute limits, so a workspace gets at most its workspace limit of single rows a minute (120 by default), plus a few grouped rows.
- `new_ip`: true when the key had never been used from that IP before (an indexed exists-check on `(api_key, ip)`). No email in v1.
- **Written outside the send's transaction:** an accepted request's row is created inside the accept transaction (it reserves the reference) and its request details (IP, user agent, status, time taken) are filled in after the commit; a refused request's row is written after its transaction rolled back. A failing log write is logged as a warning (never with the key) and never changes the response.
- The key row keeps `last_used_at` **and `last_used_ip`** (updated together, at most once a minute unless the IP changes).

**Platform log** (`ApiAccessFailure`, platform only: Django admin, read-only, never shown to clients): requests without a usable key (missing, malformed, unknown, inactive workspace), requests refused by the failed-key-per-IP limit, and a key sent in the wrong place without a valid key in the header. One row per IP, minute and reason with a `count`, the last user agent, path and request id (a database upsert on `(ip, window_start, reason)`, so flooding adds at most one row per IP and reason a minute, with or without the cache). Nothing from the key is stored, only the reason.

**IP.** `apps.developer_api.client_ip.client_ip(request)`: only the platform's connecting-IP header is trusted in production (`CLIENT_IP_HEADER`, `do-connecting-ip`); otherwise the address is unknown. The header must hold exactly one IPv4 or IPv6 address (stripped, normalised); a missing, invalid or repeated value is unknown, with no fallback. Without a configured header (development and tests) `REMOTE_ADDR` (validated) is used; never `X-Forwarded-For`. Unknown is stored as an empty `ip` (and `last_used_ip`), shown as "Unknown", never marked as a new IP, filterable as `ip=unknown`, and shares one failed-key bucket (see "Rate limits"); sends with a valid key work as usual. (2 January 2027) The throttles and both logs use it. The project has no trusted-IP helper to reuse: DRF's `get_ident` and the payments return page read `REMOTE_ADDR`, which daphne `--proxy-headers` fills from the first, client-controlled `X-Forwarded-For` entry. **Unverified:** whether App Platform overwrites a client-supplied `do-connecting-ip`; the impact is limited to the failed-key-per-IP limit and the logged IP (keys are 256-bit random). **Release checklist:** after deploy, send one request with a fake `do-connecting-ip` and check the logged IP.

**Dashboard (owner and admin, own workspace, checked on the server).**
- Keys list: "Last used" shows the time and the IP (`last_used_ip`), or "IP Unknown".
- Activity list (`GET developer/requests/`): an IP on every row, on desktop and phone, with a "New IP address" label next to it; time, reference, key, template, masked phone, status, reason, the count of aggregated rows, the request id. Filters: `outcome=accepted|replayed|refused`, `reference`, `key` (id), `ip` (exact, normalised; `unknown`; `other`). Help line: "This is the address of the server that sent the request, usually your website's server." Under the IP filter: "The address as reported by the network. Unknown when it couldn't be confirmed." A row without an address shows "Unknown" (a button that filters by it).
- New fields on `DeveloperApiRequest`: `request_id`, `key_prefix`, `ip`, `new_ip`, `user_agent`, `http_status`, `duration_ms`, `count`; on `DeveloperApiKey`: `last_used_ip`. Mock data uses documentation IP ranges only (203.0.113.x, 198.51.100.x, 192.0.2.x, 2001:db8::/32).

**Retention.** A daily beat task `developer_api.prune_requests` deletes workspace log rows after **90 days** and platform log rows after **30 days**. How long a reference protects against duplicates is its own promise: **90 days**, because the accepted row that holds the reference is a log row and goes with it.

**Indexes:** `(workspace, created_at)`, `(api_key, created_at)`, `(api_key, ip)`, `(workspace, ip)`, the accepted partial index, and `(window_start)` on the platform log. Admin: no add, change or delete; every field read-only.

**Privacy policy:** the privacy page mentions "activity needed to run and secure the service, such as sign-in times, IP address and device details" but not API request records or their retention. Proposed wording goes to the lead before it is committed.

### Request log changes (approved 1 January 2027)

These replace the matching points above where they differ.

- **Duplicate protection outlasts the log.** The accepted row holds `reference_hash` = HMAC-SHA256 (server secret `SECRET_KEY`, salted per workspace) of the reference, and `body_hash` = the same keyed HMAC of the validated fields; the unique constraint and the replay check use `reference_hash` (partial unique `(workspace, reference_hash) WHERE outcome = 'accepted'`). After **90 days** the clean-up strips an accepted row to: workspace, `reference_hash`, `body_hash`, the message link (kept only while the message exists), the date and `stripped = true`; IP, user agent, reference, key, template, masked phone, contact and error text are cleared. Stripped rows are deleted after **12 months**. Every other workspace log row is deleted after 90 days; platform log rows after 30 days. A repeat of a stripped request answers like any replay (202, `replayed: true`, the same `id`), built from the repeated request itself (same body, so the same phone, template and reference); `message_status` is `null` when the message no longer exists, and `message_id` (new, nullable) links it when it does. Both hashes are `django.utils.crypto.salted_hmac` with `SECRET_KEY` and a purpose label per kind and workspace (`upchatz.developer_api.reference.<workspace>` / `.body.`), not a bare SHA-256, so a reference or a phone number can't be guessed by trying values. When `SECRET_KEY` is rotated, the lookup also tries each secret in `SECRET_KEY_FALLBACKS`, so references stay protected while the old secret is kept as a fallback; once it is dropped, older references count as new.
- **Grouped rows keep the IP**: one row per key, minute, IP and error code (`(api_key, window_start, ip, error_code)`), with at most **20** distinct IPs per key a minute; requests from further IPs fold into a row with ip `other`. The platform log keeps at most **500** distinct IP rows a minute; further IPs fold into `other`.
- **`do-connecting-ip`.** DigitalOcean's support page (https://docs.digitalocean.com/support/where-can-i-find-the-client-ip-address-of-a-request-connecting-to-my-app/) says: "App Platform adds a `do-connecting-ip` HTTP header that contains the client's IP address for requests directed to your app", and that App Platform uses `x-forwarded-for` "for the IP address of the DigitalOcean ingress server that forwarded the request to your app". It does **not** say whether a value sent by the client is overwritten or stripped: **this could not be confirmed** and is a production check after release (send a request with a fake `do-connecting-ip`, then look at the logged IP). `CLIENT_IP_HEADER` is empty in base, dev and test settings (the header is never trusted there); only `config/settings/prod.py` sets it, from the environment with the default `do-connecting-ip`.
- **Privacy policy** (committed aa76b71, approved by the user): the "What we process" bullet about API requests and the retention sentence about 90 days, the scrambled reference for 12 months and 30 days for missing or wrong keys.


## Review fixes (1 January 2027)

From the independent security and correctness reviews of 68d2802. These replace anything above that says otherwise.

- **Order of checks (log flood, cross-tenant denial of service).** `ApiKeyAuthentication` looks the key up first. A valid key is counted against the per-key and per-workspace minute limits straight away and goes on whatever its IP did; only failed lookups are checked against and counted by the failed-key limit per IP, so junk keys from a shared IP never block a valid key. Cheap refusals after a valid key (`api_key_in_wrong_place`, `workspace_header_not_allowed`, `unsupported_media_type`) are therefore rate limited and are logged as grouped rows.
- **Bodies.** A POST without a Content-Length (chunked) gets 411 `length_required` before anything reads it; a Content-Length over 16 KB gets 413 unread; daphne delimits the body by that length. JSON nested too deeply (`RecursionError`) is a 400 `parse_error`. Any other unexpected error answers 500 `server_error` with the envelope, `X-Request-Id`, `no-store` and a log row, and is logged (without the key or the body). 411 and 413 are answered before the key is read, so they land in the platform log even with a valid key.
- **Access logs.** daphne writes its access log straight to stdout (not through Python logging) with the raw URI. App Platform applies a changed app spec only when the spec is updated through the control panel, `doctl apps update` or the API (https://docs.digitalocean.com/products/app-platform/how-to/update-app-spec/; the page says nothing about reading a spec committed to the repository), so a run-command change in `.do/app.yaml` might never reach the live app. The fix is in code instead: `common/access_log.py` wraps `daphne.access.AccessLogGenerator.write_entry` (installed by `config/asgi.py`, which daphne loads before it serves) so each line keeps method, path, status and size, drops the query string and redacts `upc_live_…`. Nothing is lost for debugging except query strings, which no UpChatz endpoint needs in the log. No owner step is needed.
- **Key creation** is throttled to 20 an hour per workspace (429 `throttled`).
- **Named variables.** Templates whose header, body or buttons use a `{{…}}` that isn't a number are refused with 400 `template_not_supported` before the reference is used.
- **Dispatch codes.** See "Plans": `template_now_marketing` only when the category became marketing; `feature_not_available` when the plan lost `campaigns`; `template_not_supported` when the template became authentication. The dashboard's failure codes and the failed-message guide explain all four dispatch codes.
- **Creator demoted.** `DeveloperApiKey` gains `created_by_is_admin`; the keys page shows "Creator is no longer an admin" with the same warning as "Creator has left" ("This person may still have the key. Create a new key, update the website, then cancel this one.").
- **The new-key dialog** can't be closed by Escape, an outside click or a close button while the key is shown; only "I’ve saved the key" closes it (and drops the key).
- **Schema.** `whatsapp_permission` is a required field in the OpenAPI schema (a missing one still answers `permission_required`); optional fields have no `default`, so the generated types mark them optional.
- **The cache-down fallback** for the per-minute limits counts logged rows, so it is approximate under bursts (concurrent requests can pass it by a few); the daily cap is exact (counted under a row lock).
- **Filter wording.** The activity filter is "All / Accepted / Refused" ("Accepted" includes messages that later failed).
- **Code examples.** The cURL, Node, PHP and Python examples are built from one sample in `frontend/src/config/developerApi.ts`; a test checks their path and field names against `backend/openapi.yml`.
- **Accepted as is (reported):** a stolen key can learn that one of the workspace's own contacts opted out (`contact_opted_out`); the platform log's size if `do-connecting-ip` turns out to be spoofable (the production check is on the release list).

## Release checklist (after the user's yes, after deploy)

1. **`do-connecting-ip`:** send one request with a fake `do-connecting-ip` header and check the IP in the activity log is the real sending server, not the fake value.
2. **Content-Length through the ingress:** send a normal request with `curl --http2 -d …` and one from Node `fetch` with a string body; neither should get 411 `length_required`. If App Platform turns HTTP/2 bodies without a length into chunked requests, read the body up to the 16 KB limit instead of answering 411.
3. **Logs:** send a request with `?api_key=upc_live_test` in the URL (a made-up key) and check the App Platform runtime log shows the path without the query string.
4. **Migration:** `developer_api/0001_initial` creates new tables only; confirm the `migrate` job finished.
