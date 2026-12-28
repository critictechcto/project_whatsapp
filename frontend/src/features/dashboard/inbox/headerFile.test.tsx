import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { server } from '../../../mocks/node'
import { http } from '../../../mocks/utils'
import { signIn } from '../../../test/render'
import { workspaceWrapper } from '../../../test/workspace'
import { HeaderFileField } from './components/HeaderFileField'
import { forgetHeaderFile, MAX_REMEMBERED_HEADER_FILES, rememberHeaderFile, uploadedHeaderFile } from './headerFile'
import { useHeaderUploadsBusy } from './headerUploads'

const jpeg = (name = 'box.jpg') => new File([new Uint8Array([0xff, 0xd8, 0xff, 0xe0])], name, { type: 'image/jpeg' })

function deferred() {
  let resolve!: () => void
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

/** A form with one header file field and a Save button that waits for the upload. */
function Form({ showField = true }: { showField?: boolean }) {
  const [file, setFile] = useState<string | null>(null)
  const uploading = useHeaderUploadsBusy()
  return (
    <div>
      {showField && <HeaderFileField format="IMAGE" value={file} onChange={setFile} />}
      <button type="button" disabled={uploading}>
        Save
      </button>
    </div>
  )
}

/** A parent that keeps its own busy flag from onBusyChange, like the store page and inbox dialog. */
function ParentForm({ showField = true }: { showField?: boolean }) {
  const [file, setFile] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  return (
    <div>
      {showField && <HeaderFileField format="IMAGE" value={file} onChange={setFile} onBusyChange={setBusy} />}
      <button type="button" disabled={busy}>
        Send
      </button>
    </div>
  )
}

function gatedUpload() {
  const gate = deferred()
  server.use(
    // jsdom's XHR form bodies can't be parsed by MSW, so the upload is answered without reading it.
    http.post('/api/v1/inbox/media/', async ({ response }) => {
      await gate.promise
      return response(201).json({ id: '0b6f4c1e-1d2a-4f3b-9c8d-7e6f5a4b3c2d', mime_type: 'image/jpeg', file_name: 'box.jpg', size: 4, created_at: new Date().toISOString() })
    }),
  )
  return gate
}

describe('header file uploads and the form buttons', () => {
  it('disables Save while the file uploads and enables it after', async () => {
    const gate = gatedUpload()
    signIn()
    const user = userEvent.setup()
    render(<Form />, { wrapper: workspaceWrapper() })

    await user.upload(screen.getByLabelText('Header picture: choose a file'), jpeg())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled())

    gate.resolve()
    expect(await screen.findByText('box.jpg')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  it('releases the busy state when the field goes away mid-upload', async () => {
    gatedUpload() // never answered
    signIn()
    const user = userEvent.setup()
    const view = render(<Form />, { wrapper: workspaceWrapper() })

    await user.upload(screen.getByLabelText('Header picture: choose a file'), jpeg())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled())

    view.rerender(<Form showField={false} />)
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  it("releases the parent's own busy flag when the field goes away mid-upload", async () => {
    gatedUpload() // never answered
    signIn()
    const user = userEvent.setup()
    const view = render(<ParentForm />, { wrapper: workspaceWrapper() })

    await user.upload(screen.getByLabelText('Header picture: choose a file'), jpeg())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled())

    view.rerender(<ParentForm showField={false} />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled())
  })

  it('releases the busy state when the upload is cancelled', async () => {
    gatedUpload()
    signIn()
    const user = userEvent.setup()
    render(<Form />, { wrapper: workspaceWrapper() })

    await user.upload(screen.getByLabelText('Header picture: choose a file'), jpeg())
    await user.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })
})

describe('remembered header file previews', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('revokes the preview URL on forget and replace, and keeps at most the cap', () => {
    forgetHeaderFile('0b6f4c1e-1d2a-4f3b-9c8d-7e6f5a4b3c2d') // left by the upload tests above
    let next = 0
    const revoked: string[] = []
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => `blob:${(next += 1)}`, revokeObjectURL: (url: string) => revoked.push(url) }))

    rememberHeaderFile('a', jpeg('a.jpg'))
    expect(uploadedHeaderFile('a')?.url).toBe('blob:1')
    rememberHeaderFile('a', jpeg('a2.jpg')) // replaced under the same id
    expect(revoked).toEqual(['blob:1'])
    forgetHeaderFile('a')
    expect(revoked).toEqual(['blob:1', 'blob:2'])
    expect(uploadedHeaderFile('a')).toBeUndefined()

    for (let i = 0; i < MAX_REMEMBERED_HEADER_FILES + 3; i++) rememberHeaderFile(`id-${i}`, jpeg())
    expect(uploadedHeaderFile('id-0')).toBeUndefined()
    expect(uploadedHeaderFile(`id-${MAX_REMEMBERED_HEADER_FILES + 2}`)).toBeDefined()
    expect(revoked).toHaveLength(2 + 3)
    for (let i = 0; i < MAX_REMEMBERED_HEADER_FILES + 3; i++) forgetHeaderFile(`id-${i}`)
  })
})

describe('header picture size tip', () => {
  it('shows the size tip under picture headers only', () => {
    signIn()
    const view = render(<HeaderFileField format="IMAGE" value={null} onChange={() => {}} />, { wrapper: workspaceWrapper() })
    expect(screen.getByText(/Best shape: wide, about 1\.91:1/)).toBeInTheDocument()

    view.rerender(<HeaderFileField format="VIDEO" value={null} onChange={() => {}} />)
    expect(screen.queryByText(/Best shape/)).not.toBeInTheDocument()
    view.rerender(<HeaderFileField format="DOCUMENT" value={null} onChange={() => {}} />)
    expect(screen.queryByText(/Best shape/)).not.toBeInTheDocument()
  })
})

describe("use the template's sample", () => {
  const sample = { id: '4d3c2b1a-0000-4000-8000-000000000001', file_name: 'hamper.png', mime_type: 'image/png', size: 2048 }

  function SampleForm({ format = 'IMAGE', templateSample = sample, disabled = false }: { format?: 'IMAGE' | 'VIDEO' | 'DOCUMENT'; templateSample?: typeof sample | null; disabled?: boolean }) {
    const [file, setFile] = useState<string | null>(null)
    return (
      <div>
        <HeaderFileField format={format} value={file} onChange={setFile} templateSample={templateSample} disabled={disabled} />
        <output aria-label="Chosen file">{file ?? ''}</output>
      </div>
    )
  }

  it('fills the header file with the kept sample only when the sender chooses it', async () => {
    signIn()
    const user = userEvent.setup()
    render(<SampleForm />, { wrapper: workspaceWrapper() })

    expect(screen.getByRole('status', { name: 'Chosen file' })).toHaveTextContent('') // nothing by default
    await user.click(screen.getByRole('button', { name: "Use the template's picture" }))

    expect(screen.getByRole('status', { name: 'Chosen file' })).toHaveTextContent(sample.id)
    expect(screen.queryByRole('button', { name: "Use the template's picture" })).not.toBeInTheDocument()
  })

  it('names the kind: video and document', () => {
    signIn()
    const view = render(<SampleForm format="VIDEO" templateSample={{ ...sample, mime_type: 'video/mp4' }} />, { wrapper: workspaceWrapper() })
    expect(screen.getByRole('button', { name: "Use the template's video" })).toBeInTheDocument()

    view.rerender(<SampleForm format="DOCUMENT" templateSample={{ ...sample, mime_type: 'application/pdf' }} />)
    expect(screen.getByRole('button', { name: "Use the template's document" })).toBeInTheDocument()
  })

  it('is hidden without a kept sample, for a sample of another kind and when read-only', () => {
    signIn()
    const view = render(<SampleForm templateSample={null} />, { wrapper: workspaceWrapper() })
    expect(screen.queryByRole('button', { name: /Use the template/ })).not.toBeInTheDocument()

    view.rerender(<SampleForm templateSample={{ ...sample, mime_type: 'application/pdf' }} />)
    expect(screen.queryByRole('button', { name: /Use the template/ })).not.toBeInTheDocument()

    view.rerender(<SampleForm disabled />)
    expect(screen.queryByRole('button', { name: /Use the template/ })).not.toBeInTheDocument()
  })
})
