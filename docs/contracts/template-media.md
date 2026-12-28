# Template media: review samples and header files

Two different files, never mixed up:

1. **Review sample** (template creation). Meta looks at it when it reviews a template with an
   IMAGE, VIDEO or DOCUMENT header. `POST /api/v1/templates/media-samples/` (multipart: `file`,
   `header_format`, `waba`; admin role, throttled per member and per workspace) checks the file
   (type from its first bytes: JPG/PNG up to 5 MB, MP4 up to 16 MB, PDF up to 16 MB), sends it to
   Meta's Resumable Upload API with UpChatz's `META_APP_ID` and the WABA's token, and returns
   `{header_handle, header_format, mime_type, size}`. Nothing is stored. The handle goes into the
   header's `example.header_handle`. Submitting a media-header template without one is refused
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

Nothing deletes a `MediaAsset` automatically today (only workspace deletion and the Django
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
