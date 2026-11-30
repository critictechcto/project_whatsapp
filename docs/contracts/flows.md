# Contract: chatbot flows (visual flow builder)

Status: frozen for the flows build (2026-11-30). Change it only through the lead.

Flows are multi-step WhatsApp chatbots drawn on a canvas in the dashboard (Automations → Flows).
They live next to the existing single-step rules (`docs/contracts/wave-2.md`), which keep working.
A rule can start a flow with the new rule action `start_flow`.

Everything is in `backend/apps/automations` (no new app). Plan feature: `chatbot_flows`
(`apps.billing.entitlements.CHATBOT_FLOWS`). It is on Seller and Complete (decided 2026-11-30;
billing migrations 0010 and 0011) and the legacy Growth/Pro plans, not on Marketer.

## 1. Graph

A flow's graph is JSON, stored on `Flow.draft_graph` (editable) and copied into an immutable
`FlowVersion.graph` on publish.

```json
{
  "nodes": [
    {"id": "start", "type": "start", "position": {"x": 0, "y": 0}, "config": {"trigger": "keyword", "keywords": ["hi"], "keyword_match": "exact"}},
    {"id": "ask_name", "type": "ask_question", "position": {"x": 0, "y": 160}, "config": {"text": "What's your name?", "save_to": {"kind": "contact_name"}, "answer_type": "text", "retries": 2, "retry_text": "", "timeout_minutes": null}}
  ],
  "edges": [
    {"id": "e1", "source": "start", "source_handle": "next", "target": "ask_name"}
  ]
}
```

- Node and edge ids, button ids and row ids: `^[A-Za-z0-9_-]{1,40}$`, unique within their list.
- At most 200 nodes and 400 edges. `position` is editor-only (floats); the server stores it as is.
- An edge goes from one output handle of a node to a node. One edge per (source, source_handle).
  Edges into `start` are not allowed.
- Shared helpers (node types, the handles of a node, following an edge) are in
  `apps/automations/flows/spec.py`; both the validator and the runtime use them.

### Variables and placeholders

- Text fields marked *placeholders* may contain `{{name}}`. Names: a flow variable
  `^[a-z][a-z0-9_]{0,39}$`, or a built-in: `contact.name`, `contact.phone`, `contact.email`,
  `attr.<key>` (a contact attribute) and `last_reply` (the customer's latest text in this session).
- Unknown or empty values render as an empty string at runtime. The validator reports a variable
  used before any `ask_question` that saves to it (warning, not error).

### Node types

Handles in **bold** are required to be connected at publish; the others are optional (an
unconnected optional handle ends the session there).

| type | config | output handles |
|---|---|---|
| `start` | `trigger`: `keyword` \| `first_inbound` \| `new_contact` \| `manual`; `keywords` (1-50, keyword only, stored normalised like rules); `keyword_match`: `exact` \| `contains` | **`next`** |
| `send_message` | `text` (≤ 4096, placeholders; required unless `media_id`; with a file it is the caption, ≤ 1024); `media_id` (a file uploaded with `POST /api/v1/inbox/media/`, kept in the workspace's media storage, or null; publish checks it exists and is an image, video or document); `media_type`: `image` \| `video` \| `document` \| null and `media_name` (≤ 255) only describe the file for the editor. The file goes out as a real WhatsApp image, video or document (uploaded to Meta when sent). | **`next`** |
| `send_buttons` | `text` (1-1024, placeholders); `header`, `footer` (≤ 60, optional); `buttons`: 1-3 of `{id, title (1-20)}`; `no_reply_minutes` (1-10080 or null) | `button:<id>` per button (**each required**), `other`, `no_reply` (only with `no_reply_minutes`) |
| `send_list` | `text` (1-1024, placeholders); `header`, `footer` (≤ 60); `button_label` (1-20); `rows`: 1-10 of `{id, title (1-24), description (≤ 72)}`; `no_reply_minutes` | `row:<id>` per row (**each required**), `other`, `no_reply` |
| `ask_question` | `text` (1-1024, placeholders); `save_to`: `{kind: variable \| contact_name \| contact_email \| attribute, key}` (`key` required for `variable` (variable name) and `attribute` (≤ 64)); `answer_type`: `text` \| `number` \| `email` \| `phone` \| `date`; `retries` (0-5, default 2); `retry_text` (≤ 1024, placeholders; blank uses a default per answer type); `timeout_minutes` (1-10080 or null) | **`answered`**, `invalid` (retries used up), `timeout` (only with `timeout_minutes`) |
| `condition` | `test`: `reply_contains` (`values` 1-20 words, any, case-insensitive whole words) \| `variable_equals` / `variable_contains` (`variable`, `value` ≤ 256, case-insensitive) \| `variable_empty` (`variable`) \| `has_tag` (`tag_id`) \| `business_hours` | **`yes`**, **`no`** |
| `add_tags`, `remove_tags` | `tag_ids` (1-50 tags of the workspace) | **`next`** |
| `set_contact_field` | `field`: `name` \| `email` \| `attribute`; `key` (attribute only, ≤ 64); `value` (≤ 1024, placeholders) | **`next`** |
| `assign` | `user_id` (a member of the workspace) | **`next`** |
| `handover` | `text` (≤ 4096, placeholders, optional); `user_id` (member or null) | none (ends the session as `handed_over`) |
| `opt_in_request` | `text` (1-1024); `yes_label`, `no_label` (≤ 20, defaults as the rule action); `confirmation_text`, `decline_text` (≤ 4096, optional) | `yes`, `no`, `no_reply`; plus `no_reply_minutes` like buttons. A *yes* tap records marketing opt-in with source `whatsapp_button`. |
| `send_template` | as the rule action `send_template`: `template_id`, `body_params` (VariableSource[]; `static` values may contain placeholders) | **`next`**, `failed` |
| `send_store` | `kind`: `shop_menu` \| `catalog` \| `collection`; `collection_id` (collection only). Runs the commerce action hook (`apps.automations.hooks`); needs the `commerce` feature at runtime | none (ends the session; the shop bot takes over) |
| `wait` | `amount` (1-10080) and `unit`: `minutes` \| `hours` \| `days` (at most 30 days in total) | **`next`** |
| `go_to_flow` | `flow_id` (another flow of the workspace) | none (ends this session and starts the target's published version) |
| `end` | `{}` | none |

### Publish checks (`flows/graph.py`)

Errors block publishing; warnings don't.

- **Errors:**
  - Exactly one `start` node.
  - Unknown node types, or an invalid config for a type.
  - Duplicate ids.
  - Edges that point at missing nodes or handles, or into `start`.
  - More than one edge from the same handle.
  - A node that can't be reached from `start`.
  - A required handle left unconnected.
  - A cycle that doesn't pass through an `ask_question`, `send_buttons`, `send_list`, `opt_in_request` or `wait`.
  - A `go_to_flow` that targets the flow itself or a missing flow.
  - A `send_template` template on a different WABA than the flow's number (as rules do).
- **Warnings:**
  - A variable used before it is saved.
  - A free-form send (`send_message`, `send_buttons`, `send_list`, `ask_question`, `opt_in_request`, `handover` text) after a `wait` or timeout of 24 hours or more. Only a template reaches the customer outside the 24-hour customer service window.
  - An optional `other` or `invalid` handle left unconnected.

## 2. Runtime

### Order of handling for an inbound message (`receivers.py`)

1. A consent tap (`upc:consent:…`) goes to the rule consent handler, as today.
2. A flow tap (`upc:flow:<session_hex>:<node_id>:<option_id>`) goes to the flow engine. It is matched to the live session; a stale or other-session tap is ignored.
3. Messages claimed by commerce (`is_claimed_by_commerce`) stop here.
4. A conversation with a live session (`active`, `waiting_reply` or `waiting_timer`) gives the message to that session. There is one exception: if the text matches a `keyword` start of an active flow, the live session ends as `replaced` and the new flow starts. Rules don't run for that message.
5. Otherwise, the `start` triggers of active flows are checked in `priority` order (then oldest), scoped by `phone_number`. The first match starts a session, and rules don't run for that message.
6. Otherwise, rules run, as today.

### Sessions

- **Live sessions:** at most one per conversation (partial unique constraint).
- **Versions:** a session keeps its `FlowVersion`, so editing or republishing never changes a conversation that is under way.
- **Moving through the graph:** the engine runs nodes until one waits for a reply or a timer, or the session ends. It runs at most 30 nodes per inbound message or timer tick; going over that ends the session as `failed`.
- **Replies:** a tap on a button or row follows `button:<id>` / `row:<id>`. Typed text equal to a button or row title (case-insensitive) counts as that tap. Any other text follows `other`. If `other` is unconnected, the message is sent again, at most twice; after that the session ends as `completed`.
- **`ask_question`:** checks the answer against `answer_type`. A valid answer is saved to `save_to` and follows `answered`. An invalid answer sends `retry_text` until the retries are used up, then follows `invalid`.
- **Timers:**
  - `wait`, `no_reply_minutes` and `timeout_minutes` set `wait_until`.
  - The beat task `automations.resume_flow_waits` (every minute) resumes due sessions with `select_for_update(skip_locked=True)`.
  - `automations.expire_flow_sessions` ends live sessions whose `expires_at` has passed as `expired`. `expires_at` is the last activity plus `Flow.session_timeout_minutes`.
- **Handover:** an outbound message sent by a person in the inbox (not by automations, campaigns or commerce) ends the conversation's live session as `handed_over`.
- **Sending:**
  - All sends go through `apps.inbox.sending`, with the `apps.inbox.interactive` builders.
  - A free-form send outside the 24-hour window fails that node and ends the session as `failed`. `send_template` follows `failed`.
  - The idempotency key is `flow:<session_id>:<node_id>:<trigger_key>`. `trigger_key` is the inbound wamid, or `tick:<iso wait_until>` for timers.
  - `FlowStepLog` is unique on (session, node_id, trigger_key), so a redelivered webhook does nothing.
- **Limits and plan:**
  - At most 60 automated flow sends per conversation per rolling hour; over that, the session ends as `failed`.
  - Without the `chatbot_flows` feature, no new session starts, and a live session ends at its next step with a `skipped` step.
- **Counters:** `Flow.run_count` and `last_triggered_at` are bumped once per started session.
- **Rule action `start_flow`** (`config: {flow_id}`): starts the flow's published version (source `rule`). It fails if the flow isn't active.

### Statuses

- Flow: `draft` (never published), `active`, `paused`. New sessions start only when the flow is `active`. Pausing ends live sessions as `expired`.
- Session: `active`, `waiting_reply`, `waiting_timer` (live); `completed`, `handed_over`, `expired`, `replaced`, `failed` (ended, with `ended_at` set).
- Step: `succeeded`, `waiting`, `skipped`, `failed`.
- Session source: `trigger`, `rule`, `test`, `flow` (from `go_to_flow`).

## 3. API (`/api/v1/automations/`)

Viewers read; admins write. Lists use cursor pagination on `created_at`, newest first.

| Method and path | Body | Response |
|---|---|---|
| `GET flows/` (`?status=`) | | `Flow[]` |
| `POST flows/` | `{name, phone_number_id?, priority?, session_timeout_minutes?, draft_graph?}`; a missing graph gets one `start` node (manual trigger) | 201 `Flow` |
| `GET flows/{id}/` | | `Flow` |
| `PATCH flows/{id}/` | any writable field; `draft_graph` is checked for shape only (ids, types, sizes, edges point at existing nodes) | `Flow` |
| `DELETE flows/{id}/` | | 204 (ends live sessions) |
| `POST flows/{id}/validate/` | | 200 `FlowValidation {valid, issues: FlowIssue[]}` |
| `POST flows/{id}/publish/` | | 200 `Flow` (new version, status `active`). 400 `flow_invalid` with `details.issues: FlowIssue[]`. 409 `feature_not_available` |
| `POST flows/{id}/pause/` | | 200 `Flow` |
| `POST flows/{id}/activate/` | | 200 `Flow` (409 `flow_not_published` without a published version; 409 `feature_not_available`) |
| `GET flows/{id}/versions/` | | `FlowVersion[]` |
| `POST flows/{id}/restore/` | `{version_id}` | 200 `Flow` (copies that version's graph into the draft; 400 when the version belongs to another flow) |
| `POST flows/{id}/test/` | `{contact_id}` | 202 `{session_id}`. Starts the published version in the contact's latest conversation (source `test`); 409 `flow_not_active` if not active, 409 `no_conversation` if the contact has none |
| `GET flow-sessions/` (`?flow=&status=&contact=`) | | `FlowSession[]` |
| `GET flow-sessions/{id}/` | | `FlowSessionDetail` (adds `steps`) |
| `POST flow-sessions/{id}/end/` | | 200 `FlowSessionDetail` (a live session ends as `completed`) |

### Shapes

- **`Flow`**
  - Writable: `name` (≤ 120), `phone_number_id` (null for every number), `draft_graph` (`FlowGraph`), `priority` (int, lower first), `session_timeout_minutes` (5-10080, default 1440).
  - Read-only: `id`, `status`, `published_version` (`{id, number, published_at}` or null), `has_unpublished_changes`, `trigger` (from the published start, null before publishing), `keywords`, `keyword_match`, `run_count`, `live_sessions` (count), `last_triggered_at`, `created_at`, `updated_at`.
- **`FlowGraph`:** `{nodes: FlowNode[], edges: FlowEdge[]}`.
  - `FlowNode`: `{id, type (FlowNodeTypeEnum), position {x, y}, config (object)}`.
  - `FlowEdge`: `{id, source, source_handle, target}`.
- **`FlowIssue`:** `{severity: error|warning, code, message, node_id (or null), field (or null)}`.
- **`FlowVersion`:** `{id, number, published_at, published_by: {id, full_name, email} or null}`.
- **`FlowSession`:**
  - `{id, flow: {id, name}, version_number, contact: {id, name, phone_e164}, conversation_id, status, source, current_node_id, variables, wait_until, expires_at, ended_at, created_at, updated_at}`.
  - `FlowSessionDetail` adds `steps: FlowStep[]` (oldest first).
- **`FlowStep`:** `{id, node_id, node_type, status, detail, message_id, created_at}`.

Errors follow `common/exceptions.py`: `{"error": {"code", "message", "details"}}`.

## 4. Who owns what (parallel build)

- **Lead** (done before the agents): this contract; the models and migration; `flows/spec.py`; the `chatbot_flows` key and billing migration; the `flow` reply-id scope in `common/commerce.py`; serializer and view stubs; `openapi.yml`; the frontend API types; the npm dependencies.
- **Agent A, backend API and publish checks:** `flows/graph.py`, `flow_serializers.py`, `flow_views.py`, `urls.py`, and their tests.
- **Agent B, backend runtime:** `flows/engine.py`, `flows/nodes.py`, `receivers.py`, `tasks.py`, `schedules.py`, the `start_flow` rule action (in `serializers.py` and `engine.py`), `demo.py`, and engine and webhook tests (including `backend/tests/`).
- **Agent C, dashboard editor:** `frontend/src/features/dashboard/automations/flows/editor/**`.
- **Agent D, dashboard pages:**
  - The flow list, the session log and the versions dialog, under `automations/flows/` but outside `editor/`.
  - Routes and nav, and the mocks.
  - The `start_flow` action in the rule editor (`ruleForm.ts`, `components/ActionCard.tsx`).
