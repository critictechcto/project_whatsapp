import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { server } from '../../../mocks/node'
import { ids, KEPT_SAMPLE_TEMPLATE_ID, seedMediaFiles, seedTemplates } from '../../../mocks/seed'
import { errorResponse, http } from '../../../mocks/utils'
import { renderDashboard, signIn } from '../../../test/render'

const base = `/app/w/${ids.sharmaSweets}/templates`
// diwali_offer_2026 in templates/mocks.ts: an approved template with an IMAGE header sample.
const diwaliId = 'a4e1c3b5-7d9f-4b2a-8c6e-0f1a2b3c4d56'
/** shop_location (templates/mocks.ts): an approved template with a location header. */
const locationId = 'a4e1c3b5-7d9f-4b2a-8c6e-0f1a2b3c4d5d'

/** The id of the kept copy that acceptUploads() answers. */
const KEPT_COPY = '7a6b5c4d-0000-4000-8000-000000000001'

const PNG_BYTES = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 0, 0, 0, 0, 0])
const png = (name = 'hamper.png') => new File([PNG_BYTES], name, { type: 'image/png' })

function deferred() {
  let resolve!: () => void
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

async function openBuilder(path = `${base}/new`) {
  signIn()
  const view = renderDashboard(path)
  await screen.findByRole('heading', { level: 1, name: /template|diwali/i }, { timeout: 10_000 })
  return view
}

async function chooseHeader(user: ReturnType<typeof userEvent.setup>, label: string) {
  await user.selectOptions(screen.getByRole('combobox', { name: /^Header type/ }), label)
}

/** jsdom's XHR form bodies can't be parsed by MSW, so tests answer uploads without reading them. */
function acceptUploads() {
  server.use(
    http.post('/api/v1/templates/media-samples/', ({ response }) =>
      response(201).json({ header_handle: '4::mock-sample', header_format: 'IMAGE', mime_type: 'image/png', size: 16, media_id: KEPT_COPY, file_name: 'hamper.png' }),
    ),
  )
}

function fileInput() {
  return screen.getByLabelText(/choose a file$/) as HTMLInputElement
}

describe('template header sample upload', () => {
  it('replaces the old text box with an upload control and never says "handle"', async () => {
    const { user } = await openBuilder()
    await chooseHeader(user, 'Image')

    const group = screen.getByRole('group', { name: /^Sample image/ })
    expect(within(group).getByText(/Choose a file/)).toBeInTheDocument()
    expect(fileInput()).toHaveAttribute('type', 'file')
    expect(fileInput().accept).toContain('image/png')
    expect(within(group).getByText(/Meta looks at this sample when it reviews the template/)).toBeInTheDocument()
    expect(within(group).getByText(/Customers get the image you choose when you send, and you can reuse this one/)).toBeInTheDocument()
    expect(within(group).getByText(/Best shape: wide, about 1\.91:1/)).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/handle/i)
    expect(screen.queryByRole('textbox', { name: /media/i })).not.toBeInTheDocument()
  })

  it('shows progress, disables Submit while uploading, then shows the file with Replace and Remove', async () => {
    const gate = deferred()
    server.use(
      http.post('/api/v1/templates/media-samples/', async ({ response }) => {
        await gate.promise
        return response(201).json({ header_handle: '4::secret-handle', header_format: 'IMAGE', mime_type: 'image/png', size: 16, media_id: null, file_name: 'hamper.png' })
      }),
    )
    const { user } = await openBuilder()
    await chooseHeader(user, 'Image')
    await user.upload(fileInput(), png())

    expect(await screen.findByRole('progressbar', { name: 'Uploading hamper.png' })).toBeInTheDocument()
    expect(screen.getByText('Uploading hamper.png…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Submit for review' })).toBeDisabled()
    expect(screen.getByText('Wait for the sample to finish uploading before you submit.')).toBeInTheDocument()

    gate.resolve()
    expect(await screen.findByText('hamper.png')).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Replace hamper.png')).toHaveAttribute('type', 'file')
    expect(screen.getByRole('button', { name: 'Remove' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Submit for review' })).toBeEnabled()
    expect(screen.getByText('hamper.png added.')).toBeInTheDocument() // the live status
    expect(document.body.textContent).not.toContain('secret-handle')

    await user.click(screen.getByRole('button', { name: 'Remove' }))
    expect(screen.queryByText('hamper.png')).not.toBeInTheDocument()
    expect(screen.getByText(/Choose a file/)).toBeInTheDocument()
  })

  it('explains in plain words when Meta refuses the file', async () => {
    server.use(
      http.post('/api/v1/templates/media-samples/', ({ response }) =>
        response.untyped(errorResponse(400, 'sample_upload_failed', 'Meta did not accept this file: The file could not be processed.')),
      ),
    )
    const { user } = await openBuilder()
    await chooseHeader(user, 'Image')
    await user.upload(fileInput(), png())

    expect(await screen.findByRole('alert')).toHaveTextContent('Meta did not accept this file: The file could not be processed.')
    expect(screen.getByRole('button', { name: 'Submit for review' })).toBeEnabled()
  })

  it('asks to reconnect when the number is not connected', async () => {
    server.use(
      http.post('/api/v1/templates/media-samples/', ({ response }) =>
        response.untyped(errorResponse(409, 'whatsapp_not_connected', 'WhatsApp needs to be reconnected before you can add a sample.')),
      ),
    )
    const { user } = await openBuilder()
    await chooseHeader(user, 'Image')
    await user.upload(fileInput(), png())

    expect(await screen.findByRole('alert')).toHaveTextContent("Your WhatsApp number isn't connected right now. Reconnect it on the WhatsApp page")
  })

  it('refuses a wrong type or a too-big file before uploading', async () => {
    let calls = 0
    server.use(
      http.post('/api/v1/templates/media-samples/', ({ response }) => {
        calls += 1
        return response.untyped(errorResponse(500, 'error', 'unexpected'))
      }),
    )
    const user = userEvent.setup({ applyAccept: false })
    signIn()
    renderDashboard(`${base}/new`)
    await screen.findByRole('heading', { level: 1, name: 'New template' }, { timeout: 10_000 })
    await chooseHeader(user, 'Image')

    await user.upload(fileInput(), new File(['GIF89a'], 'party.gif', { type: 'image/gif' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("party.gif can't be used here. Choose a JPG or PNG file.")

    const big = new File([new Uint8Array(5 * 1024 * 1024 + 1)], 'huge.png', { type: 'image/png' })
    await user.upload(fileInput(), big)
    expect(await screen.findByRole('alert')).toHaveTextContent('huge.png is too big. A sample image can be up to 5 MB.')
    expect(calls).toBe(0)
  })

  it('clears the sample when the header type changes', async () => {
    acceptUploads()
    const { user } = await openBuilder()
    await chooseHeader(user, 'Image')
    await user.upload(fileInput(), png())
    expect(await screen.findByText('hamper.png')).toBeInTheDocument()

    await chooseHeader(user, 'Video')
    expect(screen.getByRole('group', { name: /^Sample video/ })).toBeInTheDocument()
    expect(screen.queryByText('hamper.png')).not.toBeInTheDocument()

    await chooseHeader(user, 'Image')
    expect(screen.queryByText('hamper.png')).not.toBeInTheDocument()
    expect(screen.getByText(/Choose a file/)).toBeInTheDocument()
  })

  it('clears the sample when the WhatsApp account changes', async () => {
    server.use(
      http.get('/api/v1/whatsapp/accounts/', ({ response }) =>
        response(200).json({
          next: null,
          previous: null,
          results: [
            { id: ids.waba, name: 'Sharma Sweets', waba_id: '1111' },
            { id: '0f0f0f0f-0000-4000-8000-000000000002', name: 'Sharma Wholesale', waba_id: '2222' },
          ],
        } as never),
      ),
    )
    acceptUploads()
    const { user } = await openBuilder()
    await chooseHeader(user, 'Image')
    await user.upload(fileInput(), png())
    expect(await screen.findByText('hamper.png')).toBeInTheDocument()

    await user.selectOptions(screen.getByRole('combobox', { name: /^WhatsApp Business Account/ }), 'Sharma Wholesale (2222)')
    await waitFor(() => expect(screen.queryByText('hamper.png')).not.toBeInTheDocument())
    expect(screen.getByText(/Choose a file/)).toBeInTheDocument()
  })

  it('blocks submitting a media header without a sample', async () => {
    let created = 0
    server.use(
      http.post('/api/v1/templates/', ({ response }) => {
        created += 1
        return response.untyped(errorResponse(500, 'error', 'unexpected'))
      }),
    )
    const { user } = await openBuilder()
    await user.type(screen.getByRole('textbox', { name: /^Name/ }), 'diwali_hampers')
    await user.click(screen.getByRole('textbox', { name: /^Message text/ }))
    await user.paste('Our Diwali hampers are here.')
    await chooseHeader(user, 'Image')
    await user.click(screen.getByRole('button', { name: 'Submit for review' }))

    expect((await screen.findAllByText('Add a sample image. Meta looks at it when it reviews the template.')).length).toBeGreaterThan(0)
    expect(created).toBe(0)
  })

  it('offers no location header for a new template', async () => {
    await openBuilder()

    const headerType = screen.getByRole('combobox', { name: /^Header type/ })
    expect(within(headerType).queryByRole('option', { name: /Location/ })).not.toBeInTheDocument()
    // The category cards are 44 px tall on touch screens.
    for (const radio of screen.getAllByRole('radio')) expect(radio.closest('label')).toHaveClass('pointer-coarse:min-h-11')
  })

  it("keeps the location header of a template that has one and says it can't be sent", async () => {
    await openBuilder(`${base}/new?from=${locationId}`)

    const headerType = await screen.findByRole('combobox', { name: /^Header type/ })
    expect(headerType).toHaveDisplayValue("Location (can't be sent from UpChatz)")
    expect(screen.queryByRole('group', { name: /^Sample/ })).not.toBeInTheDocument()
    expect(screen.getByText(/Templates with a location header can't be sent from UpChatz yet/)).toBeInTheDocument()
  })

  it('shows "Sample already added" for a template that has one, never the stored value', async () => {
    await openBuilder(`${base}/new?from=${diwaliId}`)

    const group = await screen.findByRole('group', { name: /^Sample image/ })
    // diwali_offer_2026 keeps its sample: the note follows the kept file's size ("178 KB · Sample already added").
    expect(await within(group).findByText(seedMediaFiles.picture.file_name, {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(within(group).getByText(/Sample already added/)).toBeInTheDocument()
    expect(within(group).getByLabelText(/^Replace /)).toBeInTheDocument()
    expect(document.body.textContent).not.toContain('ARbDiwaliHamper2026')
    expect(document.body.textContent).not.toMatch(/handle/i)
  })

  it('treats a media link from Meta as no sample, so the upload control is empty', async () => {
    // diwali_early_access (mocks/seed.ts) was synced with a link in header_handle.
    await openBuilder(`${base}/new?from=${seedTemplates[1].id}`)

    const group = await screen.findByRole('group', { name: /^Sample image/ })
    expect(within(group).getByText(/Choose a file/)).toBeInTheDocument()
    expect(within(group).queryByText(/Sample already added/)).not.toBeInTheDocument()
  })

  it('keeps touch targets at 44 px and wraps on a 360 px phone', async () => {
    window.innerWidth = 360
    window.dispatchEvent(new Event('resize'))
    acceptUploads()
    const { user } = await openBuilder()
    await chooseHeader(user, 'Image')
    await user.upload(fileInput(), png())
    await screen.findByText('hamper.png')

    const remove = screen.getByRole('button', { name: 'Remove' })
    const replace = screen.getByLabelText('Replace hamper.png').closest('label')!
    expect(remove.className).toContain('min-h-11')
    expect(replace.className).toContain('min-h-11')
    // The row wraps, and the name may shrink, so nothing overflows a narrow screen.
    const row = remove.closest('div.flex-wrap')
    expect(row).not.toBeNull()
    expect(within(row as HTMLElement).getByText('hamper.png').className).toContain('truncate')
  })

  it('keeps the uploaded sample with the template, for senders to reuse', async () => {
    let posted: Record<string, unknown> | null = null
    server.use(
      http.post('/api/v1/templates/', async ({ request, response }) => {
        posted = (await request.json()) as Record<string, unknown>
        return response.untyped(errorResponse(500, 'error', 'unexpected'))
      }),
    )
    acceptUploads()
    const { user } = await openBuilder()
    await user.type(screen.getByRole('textbox', { name: /^Name/ }), 'diwali_hampers')
    await user.click(screen.getByRole('textbox', { name: /^Message text/ }))
    await user.paste('Our Diwali hampers are here.')
    await chooseHeader(user, 'Image')
    await user.upload(fileInput(), png())
    await screen.findByText('hamper.png')
    await user.click(screen.getByRole('button', { name: 'Submit for review' }))

    await waitFor(() => expect(posted).not.toBeNull())
    expect(posted).toMatchObject({ sample_media_id: KEPT_COPY })
  })

  it('sends no kept copy for a header without a picture, video or document', async () => {
    let posted: Record<string, unknown> | null = null
    server.use(
      http.post('/api/v1/templates/', async ({ request, response }) => {
        posted = (await request.json()) as Record<string, unknown>
        return response.untyped(errorResponse(500, 'error', 'unexpected'))
      }),
    )
    acceptUploads()
    const { user } = await openBuilder()
    await user.type(screen.getByRole('textbox', { name: /^Name/ }), 'diwali_hampers')
    await user.click(screen.getByRole('textbox', { name: /^Message text/ }))
    await user.paste('Our Diwali hampers are here.')
    await chooseHeader(user, 'Text')
    await user.type(screen.getByRole('textbox', { name: /^Header text/ }), 'Diwali offer')
    await user.click(screen.getByRole('button', { name: 'Submit for review' }))

    await waitFor(() => expect(posted).not.toBeNull())
    expect(posted).toMatchObject({ sample_media_id: null })
  })

  it('a duplicate links the same kept file and shows it after loading', async () => {
    let posted: Record<string, unknown> | null = null
    server.use(
      http.post('/api/v1/templates/', async ({ request, response }) => {
        posted = (await request.json()) as Record<string, unknown>
        return response.untyped(errorResponse(500, 'error', 'unexpected'))
      }),
    )
    const { user } = await openBuilder(`${base}/new?from=${KEPT_SAMPLE_TEMPLATE_ID}`)

    const group = await screen.findByRole('group', { name: /^Sample image/ })
    expect(await within(group).findByText(seedMediaFiles.picture.file_name, {}, { timeout: 10_000 })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Submit for review' }))

    await waitFor(() => expect(posted).not.toBeNull())
    expect(posted).toMatchObject({ sample_media_id: seedMediaFiles.picture.id })
  })
})
