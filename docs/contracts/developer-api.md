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
- **Meta can re-categorise a template** (for example UTILITY to MARKETING, sometimes at once; webhook `template_category_update`). The new category is stored by `message_templates.receivers.on_template_category_updated` and by sync (`services._upsert_from_meta`). The rule runs with the category **at request time** and **again at dispatch** (dispatch is asynchronous). At dispatch, a template that is now MARKETING is sent only if the plan has `campaigns` and the request had `marketing_permission: true`; otherwise the message fails with code `template_now_marketing` and "Meta now treats this template as marketing…", naming the plan rule or `marketing_permission`. This uses a small hook in `apps.inbox.sending` (`register_dispatch_check(source, check)`, run by `check_dispatch_policy` for template messages of that source).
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

1. Key (401 `invalid_api_key`), too many failed keys from this IP (429), `X-Workspace-ID` (400), rate limits (429).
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
9. Accepted, in one transaction: the reference row, the contact (created or found), the marketing opt-in (whenever `marketing_permission` is `true`), and `apps.inbox.sending.send_message(..., source="api", source_ref=<request id>, idempotency_key="developer-api:<reference>")`, which runs the policy checks again. Any refusal rolls the whole transaction back.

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

- `whatsapp_permission: true` is required on every request. The contacts consent model (`ConsentEvent`) covers marketing only, so a general permission is **not** turned into a marketing opt-in. It is recorded on the request row instead (`permission_at`, key name, reference, time): that row is the evidence, kept as long as the request (accepted rows are never pruned).
- `marketing_permission: true` (whatever the category: the client says the person agreed to offers) records a marketing opt-in with `contacts.services.record_opt_in(source="api", evidence="Developer API key '<name>', reference '<ref>'")`, time = the request time. Without it a MARKETING template is refused. Recording it for a UTILITY template too means a template Meta later re-categorises as marketing still passes the inbox's opt-in check at dispatch. UTILITY templates need no marketing opt-in (as everywhere in UpChatz).
- **An opt-out is never undone.** The contact row is locked and an opted-out contact is refused (409 `contact_opted_out`) before anything is recorded; `record_opt_in` is never called for them. Opted-out people get nothing, whatever the category.

### Rate limits

| Limit | Default | Counted |
|---|---|---|
| Per key | 60 requests / minute | every authenticated request |
| Per workspace | 120 requests / minute | every authenticated request, all keys together |
| Failed keys per IP | 20 / minute | missing, wrong or cancelled keys; past it every request from that IP gets 429 until the minute ends |

Over a limit: 429 `throttled`, `Retry-After` header (seconds), `details: {"limit": "key" | "workspace" | "ip", "retry_after": n}`. Fixed one-minute windows in the Django cache (Redis). Override with the optional setting `DEVELOPER_API_RATE_LIMITS = {"key": n, "workspace": n, "ip_failures": n}`.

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
| — | `template_now_marketing` | Not an HTTP error: the failure code on a message whose template Meta re-categorised as marketing after the request was accepted (activity list) |
| 409 | `quota_exceeded` | A new contact would pass the plan's contact limit |
| 429 | `throttled` | Rate limit; wait `Retry-After` seconds |

## Dashboard API (JWT, `X-Workspace-ID`, admin and owner)

- `GET developer/keys/` → `DeveloperApiKey[]` (not paginated; at most 10 active plus cancelled ones, newest first).
- `POST developer/keys/` `{name}` (1–80 characters) → 201 `DeveloperApiKeyCreated` = `DeveloperApiKey` + `key` (the full key, this once). 409 `api_key_limit` at 10 active keys.
- `POST developer/keys/{id}/cancel/` → 200 `DeveloperApiKey` (cancelling a cancelled key is a no-op).
- `GET developer/requests/?outcome=accepted|refused&reference=` → cursor page of `DeveloperApiRequest`, newest first.

`DeveloperApiKey`: `id`, `name`, `prefix`, `status` (`active` \| `cancelled`), `created_at`, `created_by_name` (string, "" if the user was deleted), `created_by_is_member` (boolean), `last_used_at` (nullable), `cancelled_at` (nullable), `cancelled_by_name`.

`DeveloperApiRequest`: `id`, `created_at`, `reference`, `key_name`, `phone_masked` (`+9198******10`, "" when the phone was invalid), `template_name`, `template_language`, `template_category`, `outcome` (`accepted` \| `refused`), `status` (`refused` or the message status: `queued` \| `sending` \| `sent` \| `delivered` \| `read` \| `failed`), `error_code`, `error_message` (the refusal code and message; for a failed message, the message's `error_code`/`error_message`, which `FailureHelpLink` explains), `message_id` (nullable).

Refused requests are logged (when the key was valid) so the business can see why; they are pruned after 90 days by the beat task `developer_api.prune_refused_requests`. Rate-limited and unauthenticated requests aren't logged.

## Models and migrations (additive only)

`developer_api/0001_initial` creates two tables; nothing else changes.

- `ApiKey` (`TenantScopedModel`): `name`, `prefix`, `key_hash` (unique), `created_by` (FK user, SET_NULL), `last_used_at`, `cancelled_at`, `cancelled_by` (FK user, SET_NULL).
- `ApiRequest` (`TenantScopedModel`): `api_key` (FK, SET_NULL), `key_name` (snapshot), `reference`, `body_hash`, `outcome` (`accepted` \| `refused`), `error_code`, `error_message`, `phone_e164`, `template_name`, `template_language`, `template_category` (at acceptance), `contact` (FK, SET_NULL), `message` (FK `inbox.Message`, SET_NULL), `marketing_permission`, `permission_at`. Partial unique constraint `(workspace, reference) WHERE outcome = 'accepted'`; indexes `(workspace, created_at)` and `(api_key, created_at)`.

Cross-app imports (all already allowed): `apps.inbox.sending`, `apps.inbox.models`, `apps.contacts.services`/`models`, `apps.message_templates.services`/`models`, `apps.billing.entitlements`, `apps.whatsapp.models`, `apps.tenants.models`.

Outside the app: `config/settings/base.py` `CORS_URLS_REGEX` (approved); `apps/inbox/sending.py` `register_dispatch_check` (a generic hook, about 15 lines).

## Decisions

1. Keys of a member who leaves keep working, with the "Creator has left" mark and warning (user, 1 January 2027).
2. The unused `api_access` feature key stays; nothing checks it (user).
3. Rate limits 60/min per key, 120/min per workspace (user).
4. **Open: release.** Built only; release needs the user's yes.

## Asking people for permission (developer guide)

Meta's opt-in guidance (developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in) says the opt-in must make clear the person is opting in to WhatsApp messages and must name the business. The guide suggests a sign-up checkbox "I agree to receive account updates from [business name] on WhatsApp." (→ `whatsapp_permission`) and a **separate** box for offers (→ `marketing_permission`). It says a welcome message with offers or promotion is likely to be treated as marketing, and that Meta decides the category (template categorization guidelines), with hedged wording.
