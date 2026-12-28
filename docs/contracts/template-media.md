# Template media: review samples and header files

Two different files, never mixed up (a sender may choose to send a copy of the review sample, see
"Stored samples"):

1. **Review sample** (template creation). Meta looks at it when it reviews a template with an
   IMAGE, VIDEO or DOCUMENT header. `POST /api/v1/templates/media-samples/` (multipart: `file`,
   `header_format`, `waba`; admin role, throttled per member and per workspace) checks the file
   (type from its first bytes: JPG/PNG up to 5 MB, MP4 up to 16 MB, PDF up to 16 MB), sends it to
   Meta's Resumable Upload API with UpChatz's `META_APP_ID` and the WABA's token, and returns
   `{header_handle, header_format, mime_type, size, media_id, file_name}`. A private copy is kept
   (`media_id`, see "Stored samples"). The handle goes into the header's `example.header_handle`. Submitting a media-header template without one is refused
   (`400 header_sample_required`); drafts may be saved without one; LOCATION headers need none.
   The dashboard never shows the handle ("Sample already added").
2. **Header file** (sending). The file customers receive. Uploaded with
   `POST /api/v1/inbox/media/` (an inbox `MediaAsset`, private storage) and referenced by id:
   - inbox template send: `header_media_id`;
   - campaigns: `variable_mapping.header = {"source": "media", "value": <id>, "fallback": ""}`
     (`HeaderSourceTypeEnum`); a `static` public link saved earlier still sends as `{"link"}`;
   - automation `send_template` action and flow `send_template` step: `config.header_media_id`;
   - store order/booking updates: `notification_header_media` (keyed like
     `notification_templates`, plus `booking_confirmed`, `booking_cancelled`, `booking_reminder`),
     stored in `StoreSettings.template_header_media` by template field.

   `apps.inbox.sending.TemplateContent(header_media=asset)` checks the workspace and that the
   file's kind matches the header, stores a placeholder id in the payload and links the asset to
   the message. `inbox.dispatch_message` uploads the file to the sending number once (row lock on
   the asset, so a campaign makes one upload per number), reuses Meta's media id for 25 days
   (Meta keeps them 30), and on Meta errors 131052/131053 forgets the id and retries. A deleted
   file fails the message (`media_unavailable`), the campaign recipient (`header_file_missing`),
   the automation action or flow step (`header_file_missing`) or the order update (a
   `notification_failed` event).

   Previews: rules, flows, campaigns, the inbox dialog and store settings keep only the file's id,
   so the dashboard reads it back with `GET /api/v1/inbox/media/{id}/` (name, type, size; any
   member, workspace-scoped, 404 otherwise) and, for pictures, `GET /api/v1/inbox/media/{id}/file/`
   (the bytes, streamed with the access token like message media: inline only for images, video
   and audio, `nosniff`, sandboxed, never SVG). The dashboard shows them through an object URL it
   revokes when the preview closes (`inbox/useHeaderFile.ts`). There is no public or expiring
   link, so nothing needs refreshing; a file uploaded in the same tab is shown from memory.

## Stored samples ("Use the template's picture")

After Meta accepts a review sample, a private copy is kept as an inbox `MediaAsset` of the
workspace and marked with a `message_templates.SampleFile` (`apps/message_templates/sample_files.py`).
Keeping it never fails the upload (`media_id` is then null). Every sender (campaigns, the inbox
dialog, rule actions, flow steps, store updates) shows a "Use the template's picture" button
("video", "document") when the chosen template has `sample_media`; it only fills the header file
field with that id. Nothing is sent by default.

- **Linking:** templates send `sample_media_id` on create/update; responses carry
  `sample_media: {id, file_name, mime_type, size} | null` (`MessageTemplate.sample_media`, an
  additive nullable FK, `SET_NULL`). Omitted keeps the link; null unlinks it.
- **Tenant isolation:** at save, `sample_media_id` is looked up in the workspace only; any other
  id (another workspace's, or a file deleted meanwhile) resolves to no file and unlinks, so it
  never links. The service checks the workspace again and locks the file's row while saving. At send, the
  header file is checked as every header file is (`apps.inbox.sending.check_header_media`).
- **Kind:** the file must fit the header (JPG/PNG for IMAGE, MP4 for VIDEO, PDF for DOCUMENT). A
  header that changes kind or stops being a media header unlinks the sample, also on Meta's sync.
- **Lifecycle:** draft and edit link; replacing links the new copy and only unlinks the old one;
  removing unlinks; a duplicate (`?from=`) links the same file; deleting a template deletes no
  file. No template action ever deletes a file, because campaigns, rules, flows, store settings and
  messages may send it.
- **Synced or older templates:** `sample_media` is null, so senders show no button. Nothing is
  ever downloaded from Meta's sample link.
- **Clean-up:** the daily `message_templates.sweep_unused_samples` deletes sample copies older than
  7 days that no template links and no app reports in use, oldest first in batches of 500 (20 a
  run). It locks each file's row and checks the link again; storage is deleted after the commit. Apps answer the
  `apps.message_templates.services.media_in_use` signal (inbox messages, campaign mappings, rule
  actions, flow drafts and every flow version, store settings), matching an id in any form a
  sender accepts (any case, with or without hyphens); if any check fails, that workspace's files
  are kept.
- **Cap:** a workspace keeps at most 50 recent copies no template links; past that an upload
  still reaches Meta but keeps no copy (`media_id` null), so senders show no button.
- **Limits:** sample caps (5 MB pictures, 16 MB videos and PDFs) are within the sending caps (5, 16
  and 100 MB) and the sample types are header types, so every stored sample can be sent.

Nothing else deletes a `MediaAsset` automatically today (only workspace deletion and the Django
admin). A clean-up of unreferenced files must check campaigns, rules, flows (draft and published
graphs) and store settings first.

Deploying: deploy workers before web, or accept a short window when old workers can't send a
header file uploaded through new web code (they would send the `pending-upload` placeholder and
Meta refuses that message). Header files are cached per sending number in
`MediaAsset.meta_uploads`; the older single-id columns are still read and written for rows and
workers from before.

Request size: `config/asgi.py` wraps the Django app in `common.upload_limits.UploadSizeLimit`,
which answers 413 `file_too_large` for bodies over the cap of `/api/v1/templates/media-samples/`
(16 MB plus room for the form) and `/api/v1/inbox/media/` (100 MB plus room), by `Content-Length`
and by counting the body, before Django copies it. Under daphne the server has already received
the whole body by then, so this does not limit what is received: a real cap needs the edge
(App Platform request limits, a CDN or a proxy). `POST /api/v1/inbox/media/` is also throttled
per member.
