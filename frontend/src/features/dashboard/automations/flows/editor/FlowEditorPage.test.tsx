import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { signIn } from '../../../../../test/render'
import { mockFlowsApi, renderEditor, setRole, workspaceId } from './testHarness'
import { installCanvasStubs } from './testSetup'

installCanvasStubs()

const upload = vi.hoisted(() => ({ calls: [] as File[] }))
vi.mock('../../../inbox/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../inbox/api')>()),
  uploadMedia: async (file: File, { onProgress }: { onProgress: (fraction: number) => void }) => {
    upload.calls.push(file)
    onProgress(1)
    return { id: 'asset-1', mime_type: file.type, file_name: file.name, size: file.size, created_at: '2026-11-30T10:00:00Z' }
  },
}))

async function openEditor() {
  signIn()
  const view = renderEditor()
  const editor = await screen.findByRole('region', { name: 'Flow editor' })
  await within(editor).findByTestId('flow-node-start')
  return { ...view, editor }
}

describe('flow editor', () => {
  it('loads the flow onto the canvas', async () => {
    mockFlowsApi()
    const { editor } = await openEditor()

    expect(within(editor).getByRole('button', { name: 'Rename flow: Welcome menu' })).toBeInTheDocument()
    expect(within(editor).getByText('Keyword: menu')).toBeInTheDocument()
    expect(within(editor).getByTestId('flow-node-ask_question_1')).toHaveTextContent('Which city are you in?')
    expect(within(editor).getByTestId('flow-node-end_1')).toBeInTheDocument()
    // The question's required "Answered" output isn't connected yet.
    expect(within(editor).getByTestId('flow-node-ask_question_1')).toContainElement(within(editor).getAllByLabelText('Needs attention')[0])
    // Phones get a note instead of the canvas.
    expect(screen.getByText('Open this on a larger screen to edit the flow.')).toBeInTheDocument()
  })

  it('saves edits with a debounced PATCH of the draft graph', async () => {
    const api = mockFlowsApi()
    const { editor, user } = await openEditor()

    await user.click(within(editor).getByRole('button', { name: 'Add Send message' }))
    expect(within(editor).getByTestId('flow-node-send_message_1')).toBeInTheDocument()
    expect(api.patches).toHaveLength(0)

    await waitFor(() => expect(api.patches).toHaveLength(1), { timeout: 3000 })
    const first = api.patches[0]
    expect(first.priority).toBe(0)
    expect(first.session_timeout_minutes).toBe(1440)
    expect(first.draft_graph?.nodes.map((node) => node.id)).toEqual(['start', 'ask_question_1', 'end_1', 'send_message_1'])

    // The new step is selected, so the inspector edits it.
    const inspector = within(editor).getByRole('complementary', { name: 'Step settings' })
    await user.type(within(inspector).getByLabelText(/^Text/), 'Hello')
    await waitFor(
      () => {
        const last = api.patches.at(-1)
        expect(last?.draft_graph?.nodes.find((node) => node.id === 'send_message_1')?.config).toMatchObject({ text: 'Hello' })
      },
      { timeout: 3000 },
    )
    expect(within(editor).getByTestId('flow-node-send_message_1')).toHaveTextContent('Hello')
    await waitFor(() => expect(within(editor).getByRole('status')).toHaveTextContent('Saved'))
  })

  it('shows validation issues and selects the step of an issue', async () => {
    const api = mockFlowsApi()
    api.validation = {
      valid: false,
      issues: [
        { severity: 'warning', code: 'unreachable', message: 'This step can never be reached.', node_id: 'end_1', field: null },
        { severity: 'error', code: 'unconnected_handle', message: 'Connect “Answered” to a next step.', node_id: 'ask_question_1', field: null },
      ],
    }
    const { editor, user } = await openEditor()

    await user.click(within(editor).getByRole('button', { name: 'Validate' }))
    const panel = await within(editor).findByRole('region', { name: 'Problems' })
    expect(within(panel).getByText('1 error, 1 warning')).toBeInTheDocument()
    const items = within(panel).getAllByRole('button', { name: /reached|Answered/ })
    expect(items[0]).toHaveTextContent('Connect “Answered” to a next step.')
    expect(within(editor).getByTestId('flow-node-ask_question_1')).toHaveAttribute('data-error', 'true')

    await user.click(items[0])
    const inspector = within(editor).getByRole('complementary', { name: 'Step settings' })
    expect(await within(inspector).findByRole('heading', { name: 'Ask a question' })).toBeInTheDocument()
    expect(within(inspector).getByText('Connect “Answered” to a next step.', { selector: 'li' })).toBeInTheDocument()
  })

  it('lists the issues of a rejected publish', async () => {
    const api = mockFlowsApi()
    api.publish = {
      status: 400,
      code: 'flow_invalid',
      message: 'Fix the flow before publishing.',
      details: { issues: [{ severity: 'error', code: 'empty_text', message: 'Add the question text.', node_id: 'ask_question_1', field: 'text' }] },
    }
    const { editor, user } = await openEditor()

    await user.click(within(editor).getByRole('button', { name: 'Publish' }))
    const panel = await within(editor).findByRole('region', { name: 'Problems' })
    expect(within(panel).getByText('Add the question text.')).toBeInTheDocument()
    expect(within(editor).getByTestId('flow-node-ask_question_1')).toHaveAttribute('data-error', 'true')
  })

  it('shows a plan note when flows are not in the plan', async () => {
    const api = mockFlowsApi()
    api.publish = { status: 409, code: 'feature_not_available', message: 'Your plan does not include chatbot flows.' }
    const { editor, user } = await openEditor()

    await user.click(within(editor).getByRole('button', { name: 'Publish' }))
    expect(await within(editor).findByText("Chatbot flows aren't in your plan")).toBeInTheDocument()
    expect(within(editor).getByRole('link', { name: 'View plans' })).toHaveAttribute('href', `/app/w/${workspaceId}/billing`)
  })

  it('publishes and offers pause once active', async () => {
    mockFlowsApi()
    const { editor, user } = await openEditor()

    await user.click(within(editor).getByRole('button', { name: 'Publish' }))
    expect(await within(editor).findByRole('button', { name: 'Pause' })).toBeInTheDocument()
    expect(await screen.findByText('Published version 1')).toBeInTheDocument()
  })

  it('attaches an uploaded file that is sent as a WhatsApp attachment', async () => {
    const api = mockFlowsApi()
    const { editor, user } = await openEditor()

    await user.click(within(editor).getByRole('button', { name: 'Add Send message' }))
    const inspector = within(editor).getByRole('complementary', { name: 'Step settings' })
    const file = new File(['jpeg'], 'menu.jpg', { type: 'image/jpeg' })
    await user.upload(within(inspector).getByLabelText('Attach an image, video or document'), file)

    expect(upload.calls).toEqual([file])
    expect(await within(inspector).findByText('menu.jpg')).toBeInTheDocument()
    expect(within(inspector).getByLabelText(/^Caption/)).toBeInTheDocument()
    expect(within(editor).getByTestId('flow-node-send_message_1')).toHaveTextContent('menu.jpg')
    await waitFor(
      () => {
        const config = api.patches.at(-1)?.draft_graph?.nodes.find((node) => node.id === 'send_message_1')?.config
        expect(config).toEqual({ text: '', media_id: 'asset-1', media_type: 'image', media_name: 'menu.jpg' })
      },
      { timeout: 3000 },
    )

    await user.click(within(inspector).getByRole('button', { name: 'Remove menu.jpg' }))
    expect(within(inspector).queryByText('menu.jpg')).not.toBeInTheDocument()
    expect(within(inspector).getByRole('button', { name: 'Attach file' })).toBeInTheDocument()
    // Let the last autosave finish so it doesn't land in the next test.
    await waitFor(() => expect(api.patches.at(-1)?.draft_graph?.nodes.find((node) => node.id === 'send_message_1')?.config?.media_id).toBeNull(), { timeout: 3000 })
    await waitFor(() => expect(within(editor).getByRole('status')).toHaveTextContent('Saved'))
  })

  it('runs keyboard shortcuts: duplicate, undo, redo, copy and paste, and the help list', async () => {
    mockFlowsApi()
    const { editor, user } = await openEditor()

    await user.click(within(editor).getByRole('button', { name: 'Add Send message' }))
    expect(within(editor).getByTestId('flow-node-send_message_1')).toBeInTheDocument()

    await user.keyboard('{Control>}d{/Control}')
    expect(within(editor).getByTestId('flow-node-send_message_2')).toBeInTheDocument()

    await user.keyboard('{Control>}z{/Control}')
    expect(within(editor).queryByTestId('flow-node-send_message_2')).not.toBeInTheDocument()
    await user.keyboard('{Control>}z{/Control}')
    expect(within(editor).queryByTestId('flow-node-send_message_1')).not.toBeInTheDocument()
    await user.keyboard('{Control>}{Shift>}z{/Shift}{/Control}')
    expect(within(editor).getByTestId('flow-node-send_message_1')).toBeInTheDocument()

    // The re-added step is selected again, so copy and paste makes another one.
    await user.keyboard('{Control>}c{/Control}{Control>}v{/Control}')
    expect(within(editor).getByTestId('flow-node-send_message_2')).toBeInTheDocument()

    // Typing in a field never triggers shortcuts.
    const inspector = within(editor).getByRole('complementary', { name: 'Step settings' })
    await user.type(within(inspector).getByLabelText(/^Text/), 'd{Control>}a{/Control}')
    expect(within(editor).queryByTestId('flow-node-send_message_3')).not.toBeInTheDocument()

    await user.click(within(editor).getByRole('button', { name: 'Keyboard shortcuts' }))
    const dialog = await screen.findByRole('dialog', { name: 'Keyboard shortcuts' })
    expect(within(dialog).getByText('Fit the whole flow')).toBeInTheDocument()
    expect(within(dialog).getByText('Undo')).toBeInTheDocument()
  })

  it('is read-only below admin', async () => {
    mockFlowsApi()
    setRole('viewer')
    const { editor } = await openEditor()

    expect(within(editor).getByRole('heading', { name: 'Welcome menu' })).toBeInTheDocument()
    expect(within(editor).queryByRole('button', { name: 'Publish' })).not.toBeInTheDocument()
    expect(within(editor).queryByRole('navigation', { name: 'Steps' })).not.toBeInTheDocument()
    expect(within(editor).getByRole('button', { name: 'Versions' })).toBeInTheDocument()
  })
})
