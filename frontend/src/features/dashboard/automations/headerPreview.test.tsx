/**
 * The WhatsApp preview shows the header file itself: right after an upload, and for a saved rule,
 * flow step or store update opened later (only the file's id is stored; its details and picture
 * are read again from the inbox media endpoints).
 */
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { FormProvider, useForm } from 'react-hook-form'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { db } from '../../../mocks/db'
import { server } from '../../../mocks/node'
import { ids, KEPT_SAMPLE_TEMPLATE_ID, seedMediaFiles, seedTemplates } from '../../../mocks/seed'
import { http } from '../../../mocks/utils'
import { renderDashboard, signIn } from '../../../test/render'
import { workspaceWrapper } from '../../../test/workspace'
import { storeState } from '../store/mockState'
import { SendMessageForm, SendTemplateForm } from './flows/editor/forms/MessageForms'
import { ruleIds } from './mockState'

const picture = seedMediaFiles.picture
const template = seedTemplates[1] // diwali_early_access: a picture header
const bodyParams = [
  { source: 'contact_field', value: 'name', fallback: 'there' },
  { source: 'static', value: '20 Oct', fallback: '' },
]

const original = { create: URL.createObjectURL, revoke: URL.revokeObjectURL }
let created = 0
let revoked: string[] = []

beforeEach(() => {
  created = 0
  revoked = []
  URL.createObjectURL = () => `blob:preview-${(created += 1)}`
  URL.revokeObjectURL = (url: string) => {
    revoked.push(url)
  }
})

afterEach(() => {
  URL.createObjectURL = original.create
  URL.revokeObjectURL = original.revoke
})

/** A flow step's form, as the inspector renders it, with its saved config. */
function StepForm({ kind, values, readOnly = false }: { kind: 'template' | 'message'; values: Record<string, unknown>; readOnly?: boolean }) {
  const methods = useForm({ defaultValues: values })
  return (
    <FormProvider {...methods}>
      {kind === 'template' ? <SendTemplateForm variables={[]} readOnly={readOnly} /> : <SendMessageForm variables={[]} readOnly={readOnly} />}
    </FormProvider>
  )
}

function renderStep(kind: 'template' | 'message', values: Record<string, unknown>, readOnly = false) {
  signIn()
  const user = userEvent.setup()
  return { user, ...render(<StepForm kind={kind} values={values} readOnly={readOnly} />, { wrapper: workspaceWrapper(readOnly ? 'viewer' : 'owner') }) }
}

describe('flow send template step', () => {
  it('shows the saved header picture after a reload, and lets go of it on close', async () => {
    const { unmount } = renderStep('template', { template_id: template.id, header_media_id: picture.id, body_params: bodyParams })

    const shown = await screen.findByRole('img', { name: `Header picture: ${picture.file_name}` }, { timeout: 10_000 })
    expect(shown.getAttribute('src')).toMatch(/^blob:preview-/)
    // The upload field names the saved file and shows its thumbnail, instead of "File already added".
    expect(await screen.findByText(picture.file_name)).toBeInTheDocument()
    expect(screen.getByRole('img', { name: `Preview of ${picture.file_name}` })).toBeInTheDocument()
    expect(screen.queryByText('File already added')).not.toBeInTheDocument()

    const src = shown.getAttribute('src')!
    unmount()
    expect(revoked).toContain(src)
  })

  it('shows the picture to a viewer in the read-only view', async () => {
    const membership = db.memberships.find((m) => m.workspace_id === ids.sharmaSweets && m.user_id === ids.demoUser)!
    membership.role = 'viewer'
    renderStep('template', { template_id: template.id, header_media_id: picture.id, body_params: bodyParams }, true)

    expect(await screen.findByRole('img', { name: `Header picture: ${picture.file_name}` }, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument()
  })

  it('says when a saved file is gone, and shows no picture', async () => {
    renderStep('template', { template_id: template.id, header_media_id: '0f0f0f0f-0000-4000-8000-000000000000', body_params: bodyParams })

    expect(await screen.findByText('This file is no longer available. Upload it again.', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: /^Header picture/ })).not.toBeInTheDocument()
  })

  it('shows a freshly uploaded picture at once', async () => {
    server.use(
      // jsdom's XHR form bodies can't be parsed by MSW, so the upload is answered without reading it.
      http.post('/api/v1/inbox/media/', ({ response }) =>
        response(201).json({ id: '1b2c3d4e-0000-4000-8000-000000000001', mime_type: 'image/jpeg', file_name: 'box.jpg', size: 4, created_at: new Date().toISOString() }),
      ),
    )
    const { user } = renderStep('template', { template_id: template.id, header_media_id: '', body_params: bodyParams })

    await user.upload(
      await screen.findByLabelText('Header picture: choose a file', {}, { timeout: 10_000 }),
      new File([new Uint8Array([0xff, 0xd8, 0xff, 0xe0])], 'box.jpg', { type: 'image/jpeg' }),
    )

    const shown = await screen.findByRole('img', { name: 'Header picture: box.jpg' })
    expect(shown.getAttribute('src')).toMatch(/^blob:preview-/)
  })
})

describe('flow send message step', () => {
  it('shows a saved document as a card with its name and size', async () => {
    const file = seedMediaFiles.document
    renderStep('message', { text: '', media_id: file.id, media_type: 'document', media_name: file.file_name })

    const card = await screen.findByRole('img', { name: `Header document: ${file.file_name}` })
    await waitFor(() => expect(card).toHaveTextContent('PDF · 243 KB'))
  })

  it('shows a saved video as a frame with a play button and its name', async () => {
    const file = seedMediaFiles.video
    renderStep('message', { text: 'Packed fresh', media_id: file.id, media_type: 'video', media_name: file.file_name })

    const frame = await screen.findByRole('img', { name: `Header video: ${file.file_name}` })
    await waitFor(() => expect(frame).toHaveTextContent('3 MB'))
  })
})

describe('automation rule editor', () => {
  it("shows a saved rule's header picture in the template preview", async () => {
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/automations/${ruleIds.diwali}`)

    const shown = await screen.findByRole('img', { name: `Header picture: ${picture.file_name}` }, { timeout: 10_000 })
    expect(shown.getAttribute('src')).toMatch(/^blob:preview-/)
    expect(screen.getByRole('img', { name: `Preview of ${picture.file_name}` })).toBeInTheDocument()
  })
})

describe('store order updates', () => {
  it('names the saved header file and shows its thumbnail', async () => {
    const shipped = { ...seedTemplates[0], components: [{ type: 'HEADER', format: 'IMAGE' }, ...seedTemplates[0].components.filter((c) => c.type !== 'HEADER')] }
    server.use(
      http.get('/api/v1/templates/{id}/', ({ params, response }) => (params.id === shipped.id ? response(200).json(shipped as never) : undefined)),
    )
    storeState(ids.sharmaSweets).settings.notification_header_media = { shipped: picture.id }
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/store/notifications`)

    const group = await screen.findByRole('group', { name: 'Header file for Shipped' }, { timeout: 10_000 })
    expect(await within(group).findByText(picture.file_name)).toBeInTheDocument()
    expect(await within(group).findByRole('img', { name: `Preview of ${picture.file_name}` })).toBeInTheDocument()
    expect(within(group).queryByText('File already added')).not.toBeInTheDocument()
  })
})

describe("the template's kept sample in senders", () => {
  it('offers it with a button, and the preview shows it once chosen', async () => {
    // diwali_offer_2026 (templates/mocks.ts) keeps its review sample.
    const { user } = renderStep('template', { template_id: KEPT_SAMPLE_TEMPLATE_ID, header_media_id: '', body_params: [] })

    const use = await screen.findByRole('button', { name: "Use the template's picture" }, { timeout: 10_000 })
    expect(screen.queryByRole('img', { name: /^Header picture/ })).not.toBeInTheDocument() // nothing by default
    await user.click(use)

    expect(await screen.findByRole('img', { name: `Header picture: ${picture.file_name}` })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: "Use the template's picture" })).not.toBeInTheDocument()
  })

  it('has no button for a template without a kept sample (made earlier or synced from Meta)', async () => {
    server.use(
      http.get('/api/v1/templates/{id}/', ({ params, response }) =>
        params.id === template.id ? response(200).json({ ...template, sample_media: null } as never) : undefined,
      ),
    )
    renderStep('template', { template_id: template.id, header_media_id: '', body_params: bodyParams })

    expect(await screen.findByLabelText('Header picture: choose a file', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Use the template/ })).not.toBeInTheDocument()
  })

  it('is offered for store updates too', async () => {
    const shipped = {
      ...seedTemplates[0],
      components: [{ type: 'HEADER', format: 'IMAGE' }, ...seedTemplates[0].components.filter((c) => c.type !== 'HEADER')],
      sample_media: { id: picture.id, file_name: picture.file_name, mime_type: picture.mime_type, size: picture.size },
    }
    server.use(
      http.get('/api/v1/templates/{id}/', ({ params, response }) => (params.id === shipped.id ? response(200).json(shipped as never) : undefined)),
    )
    signIn()
    const { user } = renderDashboard(`/app/w/${ids.sharmaSweets}/store/notifications`)

    const group = await screen.findByRole('group', { name: 'Header file for Shipped' }, { timeout: 10_000 })
    await user.click(within(group).getByRole('button', { name: "Use the template's picture" }))
    expect(await within(group).findByText(picture.file_name)).toBeInTheDocument()
  })
})
