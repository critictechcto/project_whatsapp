import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { db } from '../../../mocks/db'
import { ids } from '../../../mocks/seed'
import { findDialog, renderDashboard, signIn } from '../../../test/render'
import { CREATOR_LEFT_WARNING } from './components/KeyList'
import { IP_HELP, IP_SOURCE_HELP } from './DeveloperActivityPage'
import { developerState, keyIds } from './mockState'

const base = `/app/w/${ids.sharmaSweets}/developer`

describe('API keys page', () => {
  it('lists keys with when and from which IP they were last used, and warns about a creator who left', async () => {
    signIn()
    renderDashboard(base)
    const active = within(await screen.findByRole('list', { name: 'Active keys' }))
    const website = active.getByRole('heading', { name: 'Website' }).closest('li')!
    expect(website).toHaveTextContent('upc_live_Xk29pQa7…')
    expect(website).toHaveTextContent(/Last used.*from 203\.0\.113\.24/)
    expect(website).not.toHaveTextContent('Creator has left')

    const agency = active.getByRole('heading', { name: 'Agency test server' }).closest('li')!
    expect(agency).toHaveTextContent('Creator has left')
    expect(within(agency).getByRole('note')).toHaveTextContent(CREATOR_LEFT_WARNING)
    expect(agency).toHaveTextContent('198.51.100.31')

    expect(screen.getByText('Cancelled keys (1)')).toBeInTheDocument()
  })

  it('shows a new key once, with a warning, and keeps it out of storage and the query cache', async () => {
    signIn()
    const { user, queryClient } = renderDashboard(base)
    await user.click(await screen.findByRole('button', { name: 'Create key' }))
    const dialog = within(await findDialog({ name: 'Create an API key' }))
    await user.type(dialog.getByLabelText(/Key name/), 'Shop app')
    await user.click(dialog.getByRole('button', { name: 'Create key' }))

    const shown = within(await findDialog({ name: 'Your new key: Shop app' }))
    const key = shown.getByLabelText('Your new API key').textContent!
    expect(key).toMatch(/^upc_live_[A-Za-z0-9]{43}$/)
    expect(shown.getByText(/Keep it secret, like a password/)).toBeInTheDocument()
    expect(shown.getByRole('button', { name: 'Copy the API key' })).toBeInTheDocument()

    const cached = JSON.stringify(queryClient.getQueryCache().getAll().map((query) => query.state.data))
    expect(cached).not.toContain(key)
    expect(JSON.stringify({ ...localStorage })).not.toContain(key)
    expect(JSON.stringify({ ...sessionStorage })).not.toContain(key)

    // Only "I’ve saved the key" closes it: no close button, Escape and outside clicks do nothing.
    expect(shown.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(document.body)
    expect(screen.getByRole('dialog', { name: 'Your new key: Shop app' })).toBeInTheDocument()

    await user.click(shown.getByRole('button', { name: 'I’ve saved the key' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(document.body).not.toHaveTextContent(key)
    const active = within(await screen.findByRole('list', { name: 'Active keys' }))
    expect(await active.findByRole('heading', { name: 'Shop app' })).toBeInTheDocument()
  })

  it('warns about a key whose creator is no longer an admin', async () => {
    const website = developerState().keys.find((key) => key.id === keyIds.website)!
    website.created_by_is_admin = false
    signIn()
    renderDashboard(base)
    const active = within(await screen.findByRole('list', { name: 'Active keys' }))
    const card = active.getByRole('heading', { name: 'Website' }).closest('li')!
    expect(card).toHaveTextContent('Creator is no longer an admin')
    expect(within(card).getByRole('note')).toHaveTextContent(CREATOR_LEFT_WARNING)
  })

  it('shows Unknown when the last address couldn’t be confirmed', async () => {
    const website = developerState().keys.find((key) => key.id === keyIds.website)!
    website.last_used_ip = ''
    signIn()
    renderDashboard(base)
    const active = within(await screen.findByRole('list', { name: 'Active keys' }))
    const card = active.getByRole('heading', { name: 'Website' }).closest('li')!
    expect(card).toHaveTextContent(/Last used.*IP Unknown/)
  })

  it('needs a name for a new key', async () => {
    signIn()
    const { user } = renderDashboard(base)
    await user.click(await screen.findByRole('button', { name: 'Create key' }))
    const dialog = within(await findDialog({ name: 'Create an API key' }))
    await user.click(dialog.getByRole('button', { name: 'Create key' }))
    expect(await dialog.findByText('Give the key a name, such as Website.')).toBeInTheDocument()
  })

  it('cancels a key after confirming', async () => {
    signIn()
    const { user } = renderDashboard(base)
    await user.click(await screen.findByRole('button', { name: 'Cancel the key Agency test server' }))
    const dialog = within(await findDialog({ name: 'Cancel the key "Agency test server"?' }))
    expect(dialog.getByText(/messages it queued that haven't gone out yet are not sent/)).toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: 'Cancel key' }))
    await waitFor(() => expect(screen.getByText('Cancelled keys (2)')).toBeInTheDocument())
    expect(developerState().keys.find((key) => key.id === keyIds.agency)?.status).toBe('cancelled')
  })

  it('changes the daily limit', async () => {
    signIn()
    const { user } = renderDashboard(base)
    const card = within((await screen.findByRole('heading', { name: 'Daily limit' })).closest('section')!)
    expect(await card.findByText(/of 1,000 sent in the last 24 hours/)).toBeInTheDocument()
    await user.click(card.getByRole('button', { name: 'Change limit' }))
    const input = card.getByLabelText(/Messages per 24 hours/)
    await user.clear(input)
    await user.type(input, '20000')
    await user.click(card.getByRole('button', { name: 'Save' }))
    expect(await card.findByText('Enter a whole number from 1 to 10,000.')).toBeInTheDocument()
    await user.clear(input)
    await user.type(input, '250')
    await user.click(card.getByRole('button', { name: 'Save' }))
    expect(await card.findByText(/of 250 sent in the last 24 hours/)).toBeInTheDocument()
  })

  it('shows a quick start with a fake key placeholder only', async () => {
    signIn()
    renderDashboard(base)
    const quick = (await screen.findByRole('heading', { name: 'Quick start' })).closest('section')!
    expect(quick).toHaveTextContent('https://app.upchatz.com/api/v1/developer/messages/')
    expect(quick).toHaveTextContent('$UPCHATZ_API_KEY')
    expect(quick).toHaveTextContent('+919876543210')
  })

  it('is for owners and admins only', async () => {
    const membership = db.memberships.find((m) => m.workspace_id === ids.sharmaSweets && m.user_id === ids.demoUser)!
    membership.role = 'agent'
    signIn()
    renderDashboard(base)
    expect(await screen.findByRole('heading', { name: "You don't have access to this page" })).toBeInTheDocument()
  })
})

describe('API activity', () => {
  it('shows the IP on every row, marks new IPs and explains the address', async () => {
    signIn()
    renderDashboard(`${base}/activity`)
    const list = within(await screen.findByRole('list', { name: 'API requests' }))
    const rows = list.getAllByRole('listitem')
    expect(rows.length).toBe(developerState().requests.length)
    for (const row of rows) expect(within(row).getByText('IP')).toBeInTheDocument()
    expect(document.body).toHaveTextContent(IP_HELP)

    const cancelled = rows.find((row) => row.textContent?.includes('The key was cancelled.'))!
    expect(cancelled).toHaveTextContent('192.0.2.77')
    expect(cancelled).toHaveTextContent('New IP address')
    expect(cancelled).toHaveTextContent('12 requests')

    const ipv6 = rows.find((row) => row.textContent?.includes('2001:db8::2a'))!
    expect(ipv6).toHaveTextContent('marketing_permission_required')
  })

  it('shows Unknown for an address that couldn’t be confirmed, never as new, and filters by it', async () => {
    signIn()
    const { user } = renderDashboard(`${base}/activity`)
    const list = within(await screen.findByRole('list', { name: 'API requests' }))
    expect(screen.getByLabelText('IP address')).toHaveAccessibleDescription(IP_SOURCE_HELP)
    const unknown = list.getAllByRole('listitem').find((row) => row.textContent?.includes('signup-10046'))!
    expect(within(unknown).getByRole('button', { name: 'Unknown' })).toBeInTheDocument()
    expect(unknown).not.toHaveTextContent('New IP address')

    await user.click(within(unknown).getByRole('button', { name: 'Unknown' }))
    await waitFor(() =>
      expect(within(screen.getByRole('list', { name: 'API requests' })).getAllByRole('listitem')).toHaveLength(1),
    )
    expect(screen.getByRole('list', { name: 'API requests' })).toHaveTextContent('signup-10046')
    expect(screen.getByLabelText('IP address')).toHaveValue('unknown')
  })

  it('links a failed message to the help for its code', async () => {
    signIn()
    renderDashboard(`${base}/activity`)
    const list = within(await screen.findByRole('list', { name: 'API requests' }))
    const failed = list.getAllByRole('listitem').find((row) => row.textContent?.includes('signup-10048'))!
    const link = within(failed).getByRole('link', { name: /See why and what to do/ })
    expect(link.getAttribute('href')).toContain('message-not-delivered/#code-131026')
  })

  it('filters by refused and by IP', async () => {
    signIn()
    const { user } = renderDashboard(`${base}/activity`)
    await screen.findByRole('list', { name: 'API requests' })
    await user.click(screen.getByRole('button', { name: 'Refused' }))
    await waitFor(() =>
      expect(within(screen.getByRole('list', { name: 'API requests' })).getAllByRole('listitem')).toHaveLength(3),
    )

    await user.click(screen.getByRole('button', { name: 'All' }))
    await user.type(screen.getByLabelText('IP address'), '192.0.2.77')
    await user.click(screen.getByRole('button', { name: 'Filter' }))
    await waitFor(() =>
      expect(within(screen.getByRole('list', { name: 'API requests' })).getAllByRole('listitem')).toHaveLength(1),
    )
  })

  it('never shows another workspace’s requests', async () => {
    signIn()
    renderDashboard(`/app/w/${ids.kaveriClinic}/developer/activity`)
    expect(await screen.findByText('No requests yet')).toBeInTheDocument()
  })
})
