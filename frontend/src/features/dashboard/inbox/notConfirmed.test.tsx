import { screen, waitFor, within } from '@testing-library/react'
import { http as mswHttp } from 'msw'
import { describe, expect, it } from 'vitest'
import { server } from '../../../mocks/node'
import { ids } from '../../../mocks/seed'
import { apiUrl } from '../../../mocks/utils'
import { renderDashboard, signIn } from '../../../test/render'
import { inboxMockIds, inboxState } from './mockData'

const base = `/app/w/${ids.sharmaSweets}/inbox`
const slow = { timeout: 5000 }
const WARNING = 'This message may already have arrived. Sending again could send it twice.'

/** Ananya's delivered reply, failed with `code` instead. */
function failWith(code: string, detail: string) {
  const message = inboxState()
    .messages.get(inboxMockIds.ananya)!
    .find((candidate) => candidate.id === inboxMockIds.ananyaDelivered)!
  Object.assign(message, { status: 'failed', error_code: code, error_message: detail, delivered_at: null })
}

/** Records the texts the inbox sends, then lets the mock handle the request. */
function recordSends() {
  const sent: string[] = []
  server.use(
    mswHttp.post(apiUrl('/api/v1/inbox/conversations/:id/messages/'), async ({ request }) => {
      const body = (await request.clone().json()) as { text?: string }
      sent.push(body.text ?? '')
      return undefined
    }),
  )
  return sent
}

async function failedRow() {
  await screen.findByRole('region', { name: /^Messages with/ }, slow)
  return waitFor(() => {
    const row = document.querySelector<HTMLElement>(`[data-message-id="${inboxMockIds.ananyaDelivered}"]`)
    expect(row).not.toBeNull()
    return row!
  }, slow)
}

describe('a Not confirmed message in the inbox', () => {
  it('says Meta did not confirm it, without calling it delivered or showing an internal code', async () => {
    failWith('network_unknown', 'No clear answer from Meta; delivery is unknown.')
    signIn()
    renderDashboard(`${base}/${inboxMockIds.ananya}`)

    const row = await failedRow()
    expect(within(row).getByText("Not confirmed: Meta didn't confirm this message.")).toBeInTheDocument()
    expect(within(row).getByText('It may or may not have arrived. Check before sending again.')).toBeInTheDocument()
    expect(row).not.toHaveTextContent(/Not delivered|network_unknown/)
    expect(within(row).getByRole('link', { name: /See why and what to do/ })).toHaveAttribute(
      'href',
      'https://upchatz.com/help/message-not-delivered/#not-confirmed',
    )
  })

  it("shows Meta's code 1 in the answer to the send as Not confirmed too", async () => {
    failWith('meta_unconfirmed', 'Invalid request or possible server error. (code=1)')
    signIn()
    renderDashboard(`${base}/${inboxMockIds.ananya}`)

    const row = await failedRow()
    expect(within(row).getByText("Not confirmed: Meta didn't confirm this message.")).toBeInTheDocument()
    expect(row).not.toHaveTextContent(/temporary problem at Meta|meta_unconfirmed/)
  })

  it('shows a code 1 that Meta reported after accepting the message as a plain failure, without the warning', async () => {
    failWith('1', 'Possible server error')
    const sent = recordSends()
    signIn()
    const { user } = renderDashboard(`${base}/${inboxMockIds.ananya}`)

    const row = await failedRow()
    expect(within(row).getByText(/^Not delivered: a temporary problem at Meta\./)).toBeInTheDocument()
    expect(row).not.toHaveTextContent(/Not confirmed/)
    await user.click(within(row).getByRole('button', { name: 'Retry as a new message' }))
    expect(screen.queryByText(WARNING)).not.toBeInTheDocument()
    await waitFor(() => expect(sent).toEqual(['Haan ji, kal shaam tak delivery ho jayegi']), slow)
  })

  it('warns before sending it again, and sends only after Send again', async () => {
    failWith('network_unknown', 'No clear answer from Meta; delivery is unknown.')
    const sent = recordSends()
    signIn()
    const { user } = renderDashboard(`${base}/${inboxMockIds.ananya}`)
    const row = await failedRow()

    await user.click(within(row).getByRole('button', { name: 'Retry as a new message' }))
    expect(within(row).getByText(WARNING)).toBeInTheDocument()
    expect(sent).toEqual([])

    await user.click(within(row).getByRole('button', { name: 'Cancel' }))
    expect(within(row).queryByText(WARNING)).not.toBeInTheDocument()
    expect(sent).toEqual([])

    await user.click(within(row).getByRole('button', { name: 'Retry as a new message' }))
    await user.click(within(row).getByRole('button', { name: 'Send again' }))
    await waitFor(() => expect(sent).toEqual(['Haan ji, kal shaam tak delivery ho jayegi']), slow)
    expect(within(row).queryByText(WARNING)).not.toBeInTheDocument()
  })

  it('sends a message that never left UpChatz again without the warning', async () => {
    failWith('not_sent_connection', 'Could not connect to the Graph API (ConnectError); nothing was sent.')
    const sent = recordSends()
    signIn()
    const { user } = renderDashboard(`${base}/${inboxMockIds.ananya}`)
    const row = await failedRow()
    expect(within(row).getByText("Not sent: UpChatz couldn't connect to Meta")).toBeInTheDocument()

    await user.click(within(row).getByRole('button', { name: 'Retry as a new message' }))

    expect(screen.queryByText(WARNING)).not.toBeInTheDocument()
    await waitFor(() => expect(sent).toEqual(['Haan ji, kal shaam tak delivery ho jayegi']), slow)
  })
})
