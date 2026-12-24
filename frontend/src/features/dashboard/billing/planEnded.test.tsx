import { focusManager } from '@tanstack/react-query'
import { act, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ids } from '../../../mocks/seed'
import { renderDashboard, signIn } from '../../../test/render'
import { inboxMockIds, inboxState } from '../inbox/mockData'
import { setMockSubscriptionStatus } from './mocks'

/** The plan has ended (docs/contracts/billing-paid-trial.md, "When access ends"): replies stop. */

const ws = `/app/w/${ids.sharmaSweets}`
const chat = `${ws}/inbox/${inboxMockIds.ananya}`
const slow = { timeout: 20_000 }

function messagesRegion() {
  return screen.findByRole('region', { name: /^Messages with/ }, slow)
}

/** Leaving the tab and coming back, which refetches the subscription. */
function refocus() {
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
}

describe('inbox once the plan has ended', () => {
  it.each(['expired', 'cancelled', 'halted'] as const)(
    'replaces the reply box with a notice and "Choose a plan" for the owner (%s)',
    async (status) => {
      setMockSubscriptionStatus(ids.sharmaSweets, status)
      signIn()
      const { user } = renderDashboard(chat)
      await messagesRegion()

      expect(await screen.findByText('Your plan has ended', undefined, slow)).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Choose a plan' })).toHaveAttribute('href', `${ws}/billing/plans`)
      expect(screen.queryByText(/Ask your workspace owner/)).not.toBeInTheDocument()
      expect(screen.queryByRole('textbox', { name: 'Reply' })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Send message' })).not.toBeInTheDocument()

      // Internal notes still work.
      await user.click(screen.getByRole('button', { name: 'Internal note' }))
      expect(screen.getByRole('textbox', { name: 'Internal note' })).toBeEnabled()
    },
  )

  it('offers "Choose a plan" to an admin too', async () => {
    setMockSubscriptionStatus(ids.sharmaSweets, 'expired')
    signIn(ids.priya)
    renderDashboard(chat)

    expect(await screen.findByText('Your plan has ended', undefined, slow)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Choose a plan' })).toBeInTheDocument()
  })

  it('tells an agent to ask the workspace owner, without a plan button', async () => {
    setMockSubscriptionStatus(ids.sharmaSweets, 'expired')
    signIn(ids.arjun)
    renderDashboard(chat)

    expect(await screen.findByText('Your plan has ended', undefined, slow)).toBeInTheDocument()
    expect(screen.getByText(/Ask your workspace owner to choose a plan/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Choose a plan' })).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Reply' })).not.toBeInTheDocument()
  })

  it('keeps a reply typed while the plan ended: it fails visibly and the notice appears', async () => {
    signIn()
    const { user } = renderDashboard(chat)
    const region = await messagesRegion()
    const composer = await screen.findByRole('textbox', { name: 'Reply' }, slow)
    await waitFor(() => expect(composer).toBeEnabled())

    // The plan ends while the chat is open; the dashboard doesn't know yet.
    setMockSubscriptionStatus(ids.sharmaSweets, 'expired')
    await user.type(composer, 'Aapka order ready hai{Enter}')

    expect(await within(region).findByRole('alert', undefined, slow)).toHaveTextContent(
      'Your plan has ended, so this message was not sent. Choose a plan to reply.',
    )
    expect(within(region).getByText('Aapka order ready hai')).toBeInTheDocument()
    expect(await screen.findByText('Your plan has ended', undefined, slow)).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Reply' })).not.toBeInTheDocument()
  })

  it('unlocks again after a new plan, without signing in again', async () => {
    setMockSubscriptionStatus(ids.sharmaSweets, 'expired')
    signIn()
    renderDashboard(chat)
    expect(await screen.findByText('Your plan has ended', undefined, slow)).toBeInTheDocument()

    setMockSubscriptionStatus(ids.sharmaSweets, 'active')
    refocus()

    const composer = await screen.findByRole('textbox', { name: 'Reply' }, slow)
    await waitFor(() => expect(composer).toBeEnabled())
    expect(screen.queryByText('Your plan has ended')).not.toBeInTheDocument()
  })

  it('labels a message stopped because the plan had ended, not as a WhatsApp error', async () => {
    const messages = inboxState().messages.get(inboxMockIds.ananya)!
    const last = [...messages].reverse().find((message) => message.direction === 'outbound')!
    Object.assign(last, { status: 'failed', error_code: 'plan_ended', error_message: 'Not sent: your plan had ended' })
    signIn()
    renderDashboard(chat)
    await messagesRegion()

    const row = await waitFor(() => {
      const element = document.querySelector<HTMLElement>(`[data-message-id="${last.id}"]`)
      expect(element).not.toBeNull()
      return element!
    }, slow)
    expect(within(row).getByText('Not sent: your plan had ended')).toBeInTheDocument()
    expect(within(row).getByText('Choose a plan to send messages again.')).toBeInTheDocument()
    expect(within(row).queryByText(/Not delivered/)).not.toBeInTheDocument()
    expect(within(row).queryByText('(plan_ended)')).not.toBeInTheDocument()
  })
})

describe('automations once the plan has ended', () => {
  it('says rules and flows send nothing until a plan is active', async () => {
    setMockSubscriptionStatus(ids.sharmaSweets, 'expired')
    signIn()
    renderDashboard(`${ws}/automations/flows`)

    expect(await screen.findByText(/Rules and flows don't send replies until a plan is active/, undefined, slow)).toBeInTheDocument()
  })
})
