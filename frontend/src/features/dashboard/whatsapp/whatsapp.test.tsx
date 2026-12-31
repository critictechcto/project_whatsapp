import { screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { EmbeddedSignupCancelled, EmbeddedSignupFailed, EmbeddedSignupUnfinished } from '../../../lib/integrations/facebook'
import { ids } from '../../../mocks/seed'
import { findDialog, renderDashboard, signIn } from '../../../test/render'
import { whatsappState } from './mockState'
import { accountsRefetchInterval } from './queries'

const launch = vi.hoisted(() => vi.fn())
const signupResult = {
  code: 'test-code',
  waba_id: '109283746501928',
  phone_number_id: '110293847561029',
  business_id: '564738291056473',
}

// Tests run in live API mode, so replace the Facebook SDK with a launcher that succeeds at once.
vi.mock('../../../lib/integrations/facebook', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/integrations/facebook')>()
  return {
    ...actual,
    useFacebookSdk: () => ({
      ready: true,
      error: null,
      launcher: { launch },
    }),
  }
})

beforeEach(() => {
  launch.mockReset().mockResolvedValue(signupResult)
})

/** Opens the dialog and starts Meta's signup. */
async function startSignup() {
  signIn()
  const { user } = renderDashboard(`/app/w/${ids.kaveriClinic}/whatsapp`)
  await user.click(await screen.findByRole('button', { name: 'Connect WhatsApp' }))
  const dialog = await findDialog({ name: 'Connect WhatsApp' })
  const start = within(dialog).getByRole('button', { name: 'Continue with Facebook' })
  await vi.waitFor(() => expect(start).toBeEnabled())
  await user.click(start)
  return { user, dialog: within(dialog) }
}

describe('WhatsApp', () => {
  it('shows connected numbers with quality and limits', async () => {
    signIn()
    renderDashboard(`/app/w/${ids.sharmaSweets}/whatsapp`)
    expect(await screen.findByRole('heading', { level: 1, name: 'WhatsApp' })).toBeInTheDocument()
    expect((await screen.findAllByText('+91 98290 11223')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Default').length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: 'Actions for +91 98290 11223' })).toBeInTheDocument()
  })

  it('offers Retry registration once Meta confirmed the number is not registered (133010)', async () => {
    signIn()
    const seeded = whatsappState().numbers.find((number) => number.workspace_id === ids.sharmaSweets)!
    // What the backend writes after Meta's 133010 and its own check of the number with Meta.
    Object.assign(seeded, {
      registration_status: 'failed',
      last_error: "Meta says this number isn't registered on WhatsApp any more. Choose Retry registration in the number's menu to register it again.",
      last_error_code: 133010,
    })
    const { user } = renderDashboard(`/app/w/${ids.sharmaSweets}/whatsapp`)

    expect((await screen.findAllByText(/isn't registered on WhatsApp any more/)).length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: 'Enter the two-step PIN' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: `Actions for ${seeded.display_phone_number}` }))
    expect(await screen.findByRole('menuitem', { name: 'Retry registration' })).toBeInTheDocument()
  })

  it('offers no Retry registration while the number is still registered', async () => {
    signIn()
    const seeded = whatsappState().numbers.find((number) => number.workspace_id === ids.sharmaSweets)!
    expect(seeded.registration_status).toBe('registered')
    const { user } = renderDashboard(`/app/w/${ids.sharmaSweets}/whatsapp`)

    await user.click(await screen.findByRole('button', { name: `Actions for ${seeded.display_phone_number}` }))
    expect(await screen.findByRole('menuitem', { name: 'Refresh from Meta' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Retry registration' })).not.toBeInTheDocument()
  })

  it('connects a number with Embedded Signup and follows setup to completion', async () => {
    signIn()
    const { user } = renderDashboard(`/app/w/${ids.kaveriClinic}/whatsapp`)
    await user.click(await screen.findByRole('button', { name: 'Connect WhatsApp' }))

    const dialog = await findDialog({ name: 'Connect WhatsApp' })
    const start = within(dialog).getByRole('button', { name: 'Continue with Facebook' })
    await vi.waitFor(() => expect(start).toBeEnabled())
    await user.click(start)

    expect(await within(dialog).findByText('WhatsApp is connected', {}, { timeout: 10_000 })).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Done' }))

    expect(await screen.findByText('Kaveri Dental Clinic', { selector: 'h2, h3' })).toBeInTheDocument()
  })

  it('names the chosen number and asks for a payment method with Meta once connected', async () => {
    const { dialog } = await startSignup()
    await vi.waitFor(() => expect(whatsappState().numbers.some((number) => number.phone_number_id === signupResult.phone_number_id)).toBe(true))
    // An older number on the same account, listed first and not registered.
    const numbers = whatsappState().numbers
    const chosen = numbers.find((number) => number.phone_number_id === signupResult.phone_number_id)!
    numbers.unshift({ ...chosen, id: 'older-number', phone_number_id: '1', display_phone_number: '+91 90000 00001', is_default: false })

    expect(await dialog.findByText('WhatsApp is connected', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(dialog.getByText(new RegExp(chosen.display_phone_number.replace('+', '\\+')))).toBeInTheDocument()
    expect(dialog.queryByText(/90000 00001/)).not.toBeInTheDocument()
    expect(dialog.getByText(/Without a working payment method there, Meta may stop delivering your messages/)).toBeInTheDocument()
    expect(dialog.getByRole('link', { name: /Open WhatsApp Manager/ })).toHaveAttribute('href', 'https://business.facebook.com/wa/manage/')
  })

  it('stops waiting when the account is disconnected during setup', async () => {
    const { dialog } = await startSignup()
    await vi.waitFor(() => expect(whatsappState().accounts.some((account) => account.waba_id === signupResult.waba_id)).toBe(true))
    const account = whatsappState().accounts.find((candidate) => candidate.waba_id === signupResult.waba_id)!
    account.status = 'disconnected'
    expect(await dialog.findByText('WhatsApp was disconnected', {}, { timeout: 5_000 })).toBeInTheDocument()
    expect(dialog.getByRole('button', { name: 'Start again' })).toBeEnabled()
  })

  it('asks for the two-step PIN when Meta refused ours (133005)', async () => {
    signIn()
    const seeded = whatsappState().numbers.find((number) => number.workspace_id === ids.sharmaSweets)!
    Object.assign(seeded, { registration_status: 'failed', last_error: 'Two-step verification PIN incorrect.', last_error_code: 133005 })
    const { user } = renderDashboard(`/app/w/${ids.sharmaSweets}/whatsapp`)

    await user.click(await screen.findByRole('button', { name: 'Enter the two-step PIN' }))
    const dialog = within(await findDialog({ name: "Meta needs this number's two-step PIN" }))
    expect(dialog.getByText(/Enter the six-digit PIN set for this number/)).toBeInTheDocument()
    expect(dialog.getByText(/Turn it off, or change the PIN there/)).toBeInTheDocument()
    expect(dialog.getByRole('link', { name: /Help with the two-step PIN/ })).toHaveAttribute('href', expect.stringContaining('/help/setup-problems/#number-and-code'))

    const field = dialog.getByLabelText('Two-step verification PIN')
    // Not offered SMS codes by the phone's keyboard: this is the number's PIN.
    expect(field).toHaveAttribute('autocomplete', 'off')
    await user.type(field, '12a4')
    expect(field).toHaveValue('124')
    await user.click(dialog.getByRole('button', { name: 'Register with this PIN' }))
    expect(await dialog.findByText('Enter the six digits of the PIN.')).toBeInTheDocument()
    expect(seeded.registration_status).toBe('failed')

    await user.type(field, '680')
    await user.click(dialog.getByRole('button', { name: 'Register with this PIN' }))
    await vi.waitFor(() => expect(seeded.registration_status).toBe('registered'))
    expect(seeded.last_error_code).toBeNull()
    await vi.waitFor(() => expect(screen.queryByRole('dialog', { name: "Meta needs this number's two-step PIN" })).not.toBeInTheDocument())
  })

  it('keeps checking while a number is being registered, but not for ever', () => {
    const now = Date.parse('2026-12-25T10:00:00Z')
    const number = { registration_status: 'pending', is_coexistence: false, updated_at: '2026-12-25T09:50:00Z' } as const
    const account = { status: 'active', onboarding_status: 'completed', phone_numbers: [number] } as const
    expect(accountsRefetchInterval([{ ...account, onboarding_status: 'registering' }], now)).toBe(3000)
    expect(accountsRefetchInterval([account], now)).toBe(10_000)
    expect(accountsRefetchInterval([account], now + 3_600_000)).toBe(false)
    expect(accountsRefetchInterval([{ ...account, phone_numbers: [{ ...number, registration_status: 'failed' }] }], now)).toBe(false)
    expect(accountsRefetchInterval([{ ...account, status: 'disconnected', onboarding_status: 'registering' }], now)).toBe(false)
  })

  it('says to click the last button when the window was closed on the final screen', async () => {
    launch.mockRejectedValue(new EmbeddedSignupUnfinished())
    const { dialog } = await startSignup()
    expect(await dialog.findByText(/Meta finished its part, but the window was closed too early.*click the last button/)).toBeInTheDocument()
    expect(dialog.queryByText(/nothing was connected/)).not.toBeInTheDocument()
    expect(dialog.getByRole('button', { name: 'Continue with Facebook' })).toBeEnabled()
  })

  it('keeps the message for a real cancel', async () => {
    launch.mockRejectedValue(new EmbeddedSignupCancelled('PHONE_NUMBER_SETUP'))
    const { dialog } = await startSignup()
    expect(await dialog.findByText(/closed before signup finished, so nothing was connected/)).toBeInTheDocument()
  })

  it.each([3441070, 3441072])('explains a number that is already on WhatsApp (%i)', async (code) => {
    launch.mockRejectedValue(new EmbeddedSignupFailed({ error_message: 'Raw text from Meta', error_code: code, session_id: 'abc-123' }))
    const { dialog } = await startSignup()
    const alert = await dialog.findByRole('alert')
    expect(alert).toHaveTextContent('This number is already on WhatsApp')
    expect(alert).toHaveTextContent(/Use another number.*back up your chats, delete the WhatsApp account on that number, wait a few minutes/)
    expect(alert).toHaveTextContent(`error code ${code}`)
    expect(alert).toHaveTextContent('session ID abc-123')
    expect(alert).not.toHaveTextContent('Raw text from Meta')
    expect(dialog.getByRole('button', { name: 'Try again' })).toBeEnabled()
  })

  it("shows other Meta errors as plain text with the code", async () => {
    launch.mockRejectedValue(new EmbeddedSignupFailed({ error_message: '<img src=x> Portfolio limit reached', error_code: 3441110 }))
    const { dialog } = await startSignup()
    const alert = await dialog.findByRole('alert')
    expect(alert).toHaveTextContent("Meta's message: <img src=x> Portfolio limit reached")
    expect(alert.querySelector('img')).toBeNull()
    expect(alert).toHaveTextContent('error code 3441110')
  })
})
