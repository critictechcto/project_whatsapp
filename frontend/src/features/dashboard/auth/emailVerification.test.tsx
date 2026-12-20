import { focusManager } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AUTH_CHANNEL_NAME } from '../../../lib/auth/tokens'
import { db } from '../../../mocks/db'
import { MOCK_UNCONFIRMED_KEY } from '../../../mocks/emailVerification'
import { VERIFY_TOKEN_PREFIX } from '../../../mocks/handlers/auth'
import { server } from '../../../mocks/node'
import { DEMO_EMAIL, ids } from '../../../mocks/seed'
import { errorResponse, http, nowIso } from '../../../mocks/utils'
import { fill, findDialog, renderDashboard, signIn } from '../../../test/render'
import { campaignIds, findCampaign } from '../campaigns/mockState'
import { actionCopy } from '../campaigns/status'
import DashboardApp from '../DashboardApp'
import { VERIFY_BANNER_DISMISSED_KEY } from '../shell/EmailVerificationBanner'
import { phoneNumbersFor } from '../whatsapp/mockState'

const launchPopup = vi.hoisted(() => vi.fn())

vi.mock('../../../lib/integrations/facebook', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/integrations/facebook')>()
  return { ...actual, useFacebookSdk: () => ({ ready: true, error: null, launcher: { launch: launchPopup } }) }
})

const workspace = `/app/w/${ids.sharmaSweets}`
const connectPath = `/app/w/${ids.kaveriClinic}/whatsapp`
const reviewPath = `${workspace}/campaigns/${campaignIds.wholesaleDraft}/edit?step=review`
const inviteEmail = 'neha.gupta@sharmasweets.in'

function demoUser() {
  const user = db.users.find((candidate) => candidate.id === ids.demoUser)
  if (!user) throw new Error('seed user missing')
  return user
}

const unconfirm = () => void (demoUser().email_verified_at = null)
const confirmElsewhere = () => void (demoUser().email_verified_at = nowIso())
const notice = (action: string) => screen.findByRole('group', { name: `Confirm your email to ${action}` })
const openInvitations = () => db.invitations.filter((i) => i.workspace_id === ids.sharmaSweets && i.status === 'pending')

/** Leaves the tab and comes back to it. */
function returnToTab() {
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
}

beforeEach(() => {
  launchPopup.mockReset().mockResolvedValue({
    code: 'test-code',
    waba_id: '109283746501928',
    phone_number_id: '110293847561029',
    business_id: '564738291056473',
  })
})

afterEach(() => {
  focusManager.setFocused(undefined)
  window.sessionStorage.clear()
})

describe('connecting a number with an unconfirmed email', () => {
  it('explains the block, also after the banner was dismissed, and never opens the popup', async () => {
    unconfirm()
    window.sessionStorage.setItem(VERIFY_BANNER_DISMISSED_KEY, ids.demoUser)
    signIn()
    const { user } = renderDashboard(connectPath)
    await user.click(await screen.findByRole('button', { name: 'Connect WhatsApp' }))

    const dialog = await findDialog({ name: 'Connect WhatsApp' })
    const explanation = await notice('connect a WhatsApp number')
    expect(dialog).toContainElement(explanation)
    expect(explanation).toHaveFocus()
    expect(explanation).toHaveTextContent(DEMO_EMAIL)
    expect(explanation).toHaveTextContent(/spam folder/)
    expect(within(explanation).getByRole('link', { name: 'support@upchatz.com' })).toHaveAttribute('href', 'mailto:support@upchatz.com')

    const start = within(dialog).getByRole('button', { name: 'Continue with Facebook' })
    expect(start).toBeDisabled()
    await user.click(start)
    expect(launchPopup).not.toHaveBeenCalled()
  })

  it('continues after the email is confirmed elsewhere and the user comes back', async () => {
    unconfirm()
    signIn()
    const { user } = renderDashboard(connectPath)
    await user.click(await screen.findByRole('button', { name: 'Connect WhatsApp' }))
    const dialog = await findDialog({ name: 'Connect WhatsApp' })
    act(() => within(dialog).getByRole('button', { name: 'Resend email' }).focus())

    confirmElsewhere()
    returnToTab()

    expect(await within(dialog).findByText('Your email is confirmed. You can continue.')).toBeInTheDocument()
    expect(dialog).toContainElement(document.activeElement as HTMLElement)
    const start = within(dialog).getByRole('button', { name: 'Continue with Facebook' })
    await waitFor(() => expect(start).toBeEnabled())
    await user.click(start)
    expect(await within(dialog).findByText('WhatsApp is connected', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(launchPopup).toHaveBeenCalledTimes(1)
  })

  it("explains the API's refusal when the cached user is out of date", async () => {
    signIn()
    const { user } = renderDashboard(connectPath)
    await user.click(await screen.findByRole('button', { name: 'Connect WhatsApp' }))
    const dialog = await findDialog({ name: 'Connect WhatsApp' })
    const start = within(dialog).getByRole('button', { name: 'Continue with Facebook' })
    await waitFor(() => expect(start).toBeEnabled())

    unconfirm()
    await user.click(start)

    const explanation = await notice('connect a WhatsApp number')
    expect(within(explanation).getByRole('alert')).toBeInTheDocument()
    expect(within(dialog).queryByText("Couldn't connect")).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Continue with Facebook' })).toBeDisabled()
  })

  it('explains a refused sync while a number has not finished connecting, and only then', async () => {
    unconfirm()
    const number = phoneNumbersFor(ids.sharmaSweets)[0]
    signIn()
    const { user } = renderDashboard(`${workspace}/whatsapp`)
    const sync = async () => {
      await user.click((await screen.findAllByRole('button', { name: /^Actions for (?!\+)/ }))[0])
      await user.click(await screen.findByRole('menuitem', { name: 'Sync with Meta' }))
    }
    await sync()
    expect(await screen.findByText('Synced with Meta')).toBeInTheDocument()

    number.registration_status = 'failed'
    await sync()
    expect(await findDialog({ name: 'Confirm your email first' })).toContainElement(await notice('finish connecting this account'))
    expect(screen.queryByText("Couldn't sync with Meta")).not.toBeInTheDocument()
  })

  it('explains a refused registration retry', async () => {
    unconfirm()
    const number = phoneNumbersFor(ids.sharmaSweets)[0]
    number.registration_status = 'failed'
    signIn()
    const { user } = renderDashboard(`${workspace}/whatsapp`)
    await user.click(await screen.findByRole('button', { name: `Actions for ${number.display_phone_number}` }))
    await user.click(await screen.findByRole('menuitem', { name: 'Retry registration' }))

    expect(await findDialog({ name: 'Confirm your email first' })).toContainElement(await notice('register this number'))
    expect(number.registration_status).toBe('failed')
  })
})

describe('campaigns with an unconfirmed email', () => {
  it('saves a draft but does not launch it', async () => {
    unconfirm()
    signIn()
    const { user } = renderDashboard(`${workspace}/campaigns/new`)
    await user.type(await screen.findByLabelText(/^Campaign name/), 'Festive offer')
    await user.click(screen.getByRole('combobox', { name: /^Template/ }))
    await user.click(await screen.findByRole('option', { name: /diwali_early_access/ }))
    expect(screen.queryByRole('group', { name: /^Confirm your email to/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))
    expect(await screen.findByRole('heading', { name: 'Choose who receives it' })).toBeInTheDocument()
  })

  it('explains the block on the review step', async () => {
    unconfirm()
    signIn()
    renderDashboard(reviewPath)
    expect(await notice('launch this campaign')).toHaveTextContent('Your draft is saved.')
    expect(screen.getByRole('button', { name: 'Launch campaign' })).toBeDisabled()
  })

  it('explains a refused launch when the cached user is out of date, then recovers', async () => {
    let launches = 0
    server.use(
      http.post('/api/v1/campaigns/{id}/launch/', ({ response }) => {
        launches += 1
        return response.untyped(errorResponse(403, 'email_not_verified', 'Confirm your email address first.'))
      }),
    )
    const campaign = findCampaign(ids.sharmaSweets, campaignIds.monsoon)!.campaign
    campaign.status = 'draft'
    signIn()
    const { user } = renderDashboard(`${workspace}/campaigns/${campaign.id}/edit?step=review`)
    await user.click(await screen.findByLabelText('I confirm these contacts agreed to receive WhatsApp messages from us'))
    unconfirm()
    await user.click(screen.getByRole('button', { name: 'Launch campaign' }))

    const explanation = await notice('launch this campaign')
    expect(launches).toBe(1)
    await waitFor(() => expect(explanation).toHaveFocus())
    expect(screen.getByRole('button', { name: 'Launch campaign' })).toBeDisabled()

    confirmElsewhere()
    await user.click(within(explanation).getByRole('button', { name: "I've confirmed it" }))
    expect(await screen.findByText('Your email is confirmed. You can continue.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Launch campaign' })).toBeEnabled()
  })

  it('explains that a scheduled campaign cannot be changed, and still shows its audience', async () => {
    unconfirm()
    signIn()
    const { user, router } = renderDashboard(`${workspace}/campaigns/${campaignIds.navratri}/edit`)
    const explanation = await notice('change this scheduled campaign')
    const name = await screen.findByLabelText(/^Campaign name/)
    await user.clear(name)
    await fill(user, name, 'Renamed')
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))

    await waitFor(() => expect(explanation).toHaveFocus())
    expect(screen.getByRole('heading', { name: 'Choose a template' })).toBeInTheDocument()
    expect(findCampaign(ids.sharmaSweets, campaignIds.navratri)!.campaign.name).not.toBe('Renamed')

    await act(() => router.navigate(`${workspace}/campaigns/${campaignIds.navratri}/edit?step=review`))
    expect(await screen.findByText(/will receive it/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^(Schedule|Launch) campaign$/ })).toBeDisabled()
  })

  it("explains the API's refusal to change a scheduled campaign when the cached user is out of date", async () => {
    signIn()
    const { user } = renderDashboard(`${workspace}/campaigns/${campaignIds.navratri}/edit`)
    const name = await screen.findByLabelText(/^Campaign name/)
    unconfirm()
    await user.clear(name)
    await fill(user, name, 'Renamed')
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))

    const explanation = await notice('change this scheduled campaign')
    expect(within(explanation).getByRole('alert')).toBeInTheDocument()
    confirmElsewhere()
    await user.click(within(explanation).getByRole('button', { name: "I've confirmed it" }))
    expect(await screen.findByText('Your email is confirmed. You can continue.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save and continue' }))
    expect(await screen.findByRole('heading', { name: 'Choose who receives it' })).toBeInTheDocument()
    expect(findCampaign(ids.sharmaSweets, campaignIds.navratri)!.campaign.name).toBe('Renamed')
  })

  it('blocks resuming but not cancelling', async () => {
    unconfirm()
    signIn()
    const { user } = renderDashboard(`${workspace}/campaigns/${campaignIds.monsoon}`)
    await user.click(await screen.findByRole('button', { name: actionCopy.resume.label }))
    let dialog = await findDialog({ name: actionCopy.resume.title })
    expect(dialog).toContainElement(await notice('resume this campaign'))
    expect(within(dialog).getByRole('button', { name: actionCopy.resume.confirm })).toBeDisabled()
    await user.click(within(dialog).getByRole('button', { name: 'Go back' }))

    await user.click(screen.getByRole('button', { name: actionCopy.cancel.label }))
    dialog = await findDialog({ name: actionCopy.cancel.title })
    await user.click(within(dialog).getByRole('button', { name: actionCopy.cancel.confirm }))
    expect(await screen.findByText(actionCopy.cancel.success)).toBeInTheDocument()
  })

  it('keeps the resume dialog open when the API refuses', async () => {
    signIn()
    const { user } = renderDashboard(`${workspace}/campaigns/${campaignIds.monsoon}`)
    await user.click(await screen.findByRole('button', { name: actionCopy.resume.label }))
    const dialog = await findDialog({ name: actionCopy.resume.title })
    unconfirm()
    await user.click(within(dialog).getByRole('button', { name: actionCopy.resume.confirm }))
    expect(dialog).toContainElement(await notice('resume this campaign'))
    expect(findCampaign(ids.sharmaSweets, campaignIds.monsoon)!.campaign.status).toBe('paused')
  })

  it('resumes with a confirmed email', async () => {
    signIn()
    const { user } = renderDashboard(`${workspace}/campaigns/${campaignIds.monsoon}`)
    await user.click(await screen.findByRole('button', { name: actionCopy.resume.label }))
    const dialog = await findDialog({ name: actionCopy.resume.title })
    await user.click(within(dialog).getByRole('button', { name: actionCopy.resume.confirm }))
    expect(await screen.findByText(actionCopy.resume.success)).toBeInTheDocument()
  })
})

describe('team invitations with an unconfirmed email', () => {
  it('explains the block in the invite dialog', async () => {
    unconfirm()
    signIn()
    const { user } = renderDashboard(`${workspace}/team`)
    await user.click(await screen.findByRole('button', { name: 'Invite teammate' }))
    const dialog = await findDialog({ name: 'Invite a teammate' })
    expect(await notice('invite teammates')).toHaveFocus()
    expect(within(dialog).getByRole('button', { name: 'Send invitation' })).toBeDisabled()
  })

  it('keeps what was typed when the API refuses, and sends it after confirming', async () => {
    signIn()
    const { user } = renderDashboard(`${workspace}/team`)
    await user.click(await screen.findByRole('button', { name: 'Invite teammate' }))
    const dialog = await findDialog({ name: 'Invite a teammate' })
    await fill(user, within(dialog).getByLabelText(/^Email/), inviteEmail)
    unconfirm()
    await user.click(within(dialog).getByRole('button', { name: 'Send invitation' }))

    const explanation = await notice('invite teammates')
    const send = within(dialog).getByRole('button', { name: 'Send invitation' })
    expect(send).toBeDisabled()
    await user.click(within(explanation).getByRole('button', { name: "I've confirmed it" }))
    expect(await within(explanation).findByText(/^Not confirmed yet/)).toBeInTheDocument()

    confirmElsewhere()
    await user.click(within(explanation).getByRole('button', { name: "I've confirmed it" }))
    await waitFor(() => expect(send).toBeEnabled())
    expect(within(dialog).getByLabelText(/^Email/)).toHaveValue(inviteEmail)
    await user.click(send)
    expect(await screen.findByText(`Invitation sent to ${inviteEmail}`)).toBeInTheDocument()
  })

  it('explains the block for resending and for a new role, and still revokes', async () => {
    unconfirm()
    signIn()
    const before = openInvitations()
    const { user } = renderDashboard(`${workspace}/team`)
    await user.click(await screen.findByRole('tab', { name: /Invitations/ }))

    await user.click(await screen.findByRole('button', { name: 'Actions for kavya.iyer@gmail.com' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Resend invitation' }))
    let dialog = await findDialog({ name: 'Confirm your email first' })
    expect(dialog).toContainElement(await notice('resend this invitation'))
    await user.click(within(dialog).getAllByRole('button', { name: 'Close' })[0])

    await user.click(screen.getByRole('button', { name: 'Change role for kavya.iyer@gmail.com, currently Agent' }))
    dialog = await findDialog({ name: 'Change invited role' })
    expect(dialog).toContainElement(await notice('send a new invitation'))
    await user.click(within(dialog).getByRole('radio', { name: /^Admin/ }))
    expect(within(dialog).getByRole('button', { name: 'Send new invitation' })).toBeDisabled()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(openInvitations()).toEqual(before)

    await user.click(screen.getByRole('button', { name: 'Actions for kavya.iyer@gmail.com' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Revoke invitation' }))
    await user.click(within(await findDialog()).getByRole('button', { name: 'Revoke' }))
    expect(await screen.findByText(/kavya\.iyer@gmail\.com revoked/)).toBeInTheDocument()
  })

  it('explains a refused resend when the cached user is out of date', async () => {
    signIn()
    const { user } = renderDashboard(`${workspace}/team`)
    await user.click(await screen.findByRole('tab', { name: /Invitations/ }))
    await user.click(await screen.findByRole('button', { name: 'Actions for kavya.iyer@gmail.com' }))
    unconfirm()
    await user.click(await screen.findByRole('menuitem', { name: 'Resend invitation' }))
    expect(await findDialog({ name: 'Confirm your email first' })).toContainElement(await notice('resend this invitation'))
    expect(screen.queryByText("Couldn't resend the invitation")).not.toBeInTheDocument()
  })
})

describe('resending from the explanation', () => {
  async function openNotice() {
    unconfirm()
    signIn()
    const { user } = renderDashboard(reviewPath)
    const explanation = await notice('launch this campaign')
    return { user, explanation, button: within(explanation).getByRole('button', { name: 'Resend email' }) }
  }

  it('sends the email once and then waits', async () => {
    const { user, explanation, button } = await openNotice()
    await user.click(button)
    expect(await screen.findByText('Sent — check your inbox')).toBeInTheDocument()
    expect(button).toBeDisabled()
    expect(within(explanation).getByText('You can resend it again in a minute.')).toBeInTheDocument()
  })

  it.each([
    [429, 'throttled', 'Request was throttled.', 'Too many requests, try again later'],
    [503, 'email_unavailable', "The email couldn't be sent.", "The email couldn't be sent."],
  ])('explains a %i and can be pressed again', async (status, code, message, shown) => {
    server.use(http.post('/api/v1/auth/email/verify/request/', ({ response }) => response.untyped(errorResponse(status, code, message))))
    const { user, button } = await openNotice()
    await user.click(button)
    expect(await screen.findByText(shown)).toBeInTheDocument()
    expect(button).toBeEnabled()
  })
})

describe('following the confirmation', () => {
  it('tells other tabs when this one confirms the email', async () => {
    unconfirm()
    const otherTab = new BroadcastChannel(AUTH_CHANNEL_NAME)
    const messages: unknown[] = []
    otherTab.addEventListener('message', (event) => messages.push((event as MessageEvent).data))
    try {
      renderDashboard(`/app/verify-email?token=${VERIFY_TOKEN_PREFIX}${ids.demoUser}`)
      expect(await screen.findByRole('heading', { name: 'Email confirmed' })).toBeInTheDocument()
      await waitFor(() => expect(messages).toContainEqual({ type: 'email-verified' }))
    } finally {
      otherTab.close()
    }
  })

  it('opens the blocked action when another tab confirms the email', async () => {
    unconfirm()
    signIn()
    window.history.pushState(null, '', `${workspace}/team`)
    const user = userEvent.setup()
    render(<DashboardApp />)
    await user.click(await screen.findByRole('button', { name: 'Invite teammate' }))
    const dialog = await findDialog({ name: 'Invite a teammate' })
    await notice('invite teammates')

    confirmElsewhere()
    const otherTab = new BroadcastChannel(AUTH_CHANNEL_NAME)
    try {
      otherTab.postMessage({ type: 'email-verified' })
      await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Send invitation' })).toBeEnabled())
    } finally {
      otherTab.close()
      window.history.pushState(null, '', '/')
    }
  })

  it('keeps the page when re-reading the user fails', async () => {
    unconfirm()
    signIn()
    const { user, queryClient } = renderDashboard(reviewPath)
    const explanation = await notice('launch this campaign')
    server.use(http.get('/api/v1/auth/me/', ({ response }) => response.untyped(errorResponse(400, 'unavailable', 'Try again soon.'))))
    await user.click(within(explanation).getByRole('button', { name: "I've confirmed it" }))
    expect(await within(explanation).findByText('Try again soon.')).toBeInTheDocument()
    expect(queryClient.getQueryState(['me'])?.status).toBe('error')
    expect(screen.getByRole('heading', { name: 'Review and launch' })).toBeInTheDocument()
  })
})

describe('with the rule off', () => {
  it('blocks nothing for an unconfirmed email', async () => {
    unconfirm()
    db.emailVerificationRule = false
    signIn()
    const { user, router } = renderDashboard(connectPath)
    // The reminder stays, the block doesn't.
    expect(await screen.findByText('Confirm your email')).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Connect WhatsApp' }))
    const dialog = await findDialog({ name: 'Connect WhatsApp' })
    const start = within(dialog).getByRole('button', { name: 'Continue with Facebook' })
    await waitFor(() => expect(start).toBeEnabled())
    await user.click(start)
    expect(await within(dialog).findByText('WhatsApp is connected', {}, { timeout: 10_000 })).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Done' }))

    await act(() => router.navigate(`${workspace}/campaigns/${campaignIds.monsoon}`))
    await user.click(await screen.findByRole('button', { name: actionCopy.resume.label }))
    await user.click(within(await findDialog()).getByRole('button', { name: actionCopy.resume.confirm }))
    expect(await screen.findByText(actionCopy.resume.success)).toBeInTheDocument()

    await act(() => router.navigate(`${workspace}/team`))
    await user.click(await screen.findByRole('button', { name: 'Invite teammate' }))
    const invite = await findDialog({ name: 'Invite a teammate' })
    await fill(user, within(invite).getByLabelText(/^Email/), inviteEmail)
    await user.click(within(invite).getByRole('button', { name: 'Send invitation' }))
    expect(await screen.findByText(`Invitation sent to ${inviteEmail}`)).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: /^Confirm your email to/ })).not.toBeInTheDocument()
  })
})

describe('mock mode switch', () => {
  it('makes the demo user unconfirmed until the email is confirmed', async () => {
    window.localStorage.setItem(MOCK_UNCONFIRMED_KEY, '1')
    signIn()
    const { user } = renderDashboard(reviewPath)
    const explanation = await notice('launch this campaign')

    // What opening the link in another tab leaves behind.
    window.localStorage.removeItem(MOCK_UNCONFIRMED_KEY)
    await user.click(within(explanation).getByRole('button', { name: "I've confirmed it" }))
    expect(await screen.findByText('Your email is confirmed. You can continue.')).toBeInTheDocument()
  })
})
