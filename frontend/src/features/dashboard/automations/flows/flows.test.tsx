import { act, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { RoleEnum } from '../../../../api/types'
import { db } from '../../../../mocks/db'
import { server } from '../../../../mocks/node'
import { ids, indianName } from '../../../../mocks/seed'
import { errorResponse, http } from '../../../../mocks/utils'
import { findDialog, renderDashboard, signIn } from '../../../../test/render'
import { automationState, flowIds } from '../mockState'

const base = `/app/w/${ids.sharmaSweets}/automations`

function setRole(role: RoleEnum) {
  const membership = db.memberships.find((m) => m.workspace_id === ids.sharmaSweets && m.user_id === ids.demoUser)
  if (!membership) throw new Error('membership missing from seed')
  membership.role = role
}

const flowRecord = (id: string) => automationState().flows.find((record) => record.flow.id === id)
const sessionsOf = (id: string) => automationState().sessions.filter(({ session }) => session.flow.id === id)

describe('flow routes', () => {
  it('renders the flow list at /automations/flows, not the rule editor', async () => {
    signIn()
    renderDashboard(`${base}/flows`)

    expect(await screen.findByRole('heading', { level: 1, name: 'Flows' })).toBeInTheDocument()
    expect(screen.queryByLabelText(/^Rule name/)).not.toBeInTheDocument()
    const tabs = screen.getByRole('navigation', { name: 'Automation sections' })
    expect(within(tabs).getByRole('link', { name: 'Flows' })).toHaveAttribute('aria-current', 'page')
  })

  it('keeps the Flows tab active on the session log', async () => {
    signIn()
    renderDashboard(`${base}/flows/sessions`)

    expect(await screen.findByRole('heading', { level: 1, name: 'Flow sessions' })).toBeInTheDocument()
    const tabs = screen.getByRole('navigation', { name: 'Automation sections' })
    expect(within(tabs).getByRole('link', { name: 'Flows' })).toHaveAttribute('aria-current', 'page')
    expect(within(tabs).getByRole('link', { name: 'Rules' })).not.toHaveAttribute('aria-current')
  })
})

describe('flow list', () => {
  it('lists the seeded flows with status, trigger and counts', async () => {
    signIn()
    renderDashboard(`${base}/flows`)

    const lead = (await screen.findByRole('link', { name: 'Lead capture' })).closest('tr')!
    expect(lead).toHaveTextContent('Active')
    expect(lead).toHaveTextContent('Keyword: lead')
    expect(lead).toHaveTextContent('46')
    expect(within(lead).getByRole('link', { name: '2 live sessions in Lead capture' })).toHaveAttribute(
      'href',
      `${base}/flows/${flowIds.leadCapture}/sessions`,
    )

    const draft = screen.getByRole('link', { name: 'Diwali gift box enquiry' }).closest('tr')!
    expect(draft).toHaveTextContent('Draft')
    expect(draft).toHaveTextContent('Not published yet')
  })

  it('creates a flow and opens the editor', async () => {
    signIn()
    const { user, router } = renderDashboard(`${base}/flows`)

    await user.click(await screen.findByRole('button', { name: 'New flow' }))
    const dialog = await findDialog({ name: 'New flow' })
    await user.click(within(dialog).getByRole('button', { name: 'Create and open' }))
    expect(await within(dialog).findByText('Give the flow a name.')).toBeInTheDocument()

    await user.type(within(dialog).getByLabelText(/^Flow name/), 'Appointment booking')
    await user.click(within(dialog).getByRole('button', { name: 'Create and open' }))

    await waitFor(() => expect(automationState().flows.some((record) => record.flow.name === 'Appointment booking')).toBe(true))
    const created = automationState().flows.find((record) => record.flow.name === 'Appointment booking')!.flow
    expect(created.status).toBe('draft')
    expect(created.priority).toBe(2)
    expect(created.draft_graph.nodes).toEqual([expect.objectContaining({ id: 'start', type: 'start' })])
    await waitFor(() => expect(router.state.location.pathname).toBe(`${base}/flows/${created.id}`))
    expect(screen.queryByLabelText(/^Rule name/)).not.toBeInTheDocument()
  })

  it('pauses and turns a flow back on', async () => {
    signIn()
    const { user } = renderDashboard(`${base}/flows`)

    await user.click(await screen.findByRole('button', { name: 'Actions for “Lead capture”' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Pause' }))
    await waitFor(() => expect(flowRecord(flowIds.leadCapture)?.flow.status).toBe('paused'))
    expect(sessionsOf(flowIds.leadCapture).filter(({ session }) => session.status === 'expired')).toHaveLength(3)
    expect(await screen.findByText('Paused')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Actions for “Lead capture”' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Turn on' }))
    await waitFor(() => expect(flowRecord(flowIds.leadCapture)?.flow.status).toBe('active'))
  })

  it('shows the upgrade panel when turning on answers feature_not_available', async () => {
    server.use(
      http.post('/api/v1/automations/flows/{id}/activate/', ({ response }) =>
        response.untyped(errorResponse(409, 'feature_not_available', 'Chatbot flows are not included in your plan.', { feature: 'chatbot_flows' })),
      ),
    )
    flowRecord(flowIds.leadCapture)!.flow.status = 'paused'
    signIn()
    const { user } = renderDashboard(`${base}/flows`)

    await user.click(await screen.findByRole('button', { name: 'Actions for “Lead capture”' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Turn on' }))
    expect(await screen.findByRole('heading', { name: "Chatbot flows aren't included in your plan" })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New flow' })).not.toBeInTheDocument()
  })

  it('deletes a flow after confirming', async () => {
    signIn()
    const { user } = renderDashboard(`${base}/flows`)

    await user.click(await screen.findByRole('button', { name: 'Actions for “Diwali gift box enquiry”' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    const dialog = await findDialog({ name: 'Delete “Diwali gift box enquiry”?' })
    await user.click(within(dialog).getByRole('button', { name: 'Delete flow' }))

    await waitFor(() => expect(flowRecord(flowIds.giftBox)).toBeUndefined())
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Diwali gift box enquiry' })).not.toBeInTheDocument())
    expect(screen.getByRole('link', { name: 'Lead capture' })).toBeInTheDocument()
  })

  it('shows an upgrade panel when the plan lacks chatbot flows', async () => {
    signIn()
    renderDashboard(`/app/w/${ids.kaveriClinic}/automations/flows`)

    expect(await screen.findByRole('heading', { name: "Chatbot flows aren't included in your plan" })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Compare plans' })).toHaveAttribute('href', `/app/w/${ids.kaveriClinic}/billing/plans`)
    expect(screen.queryByRole('button', { name: 'New flow' })).not.toBeInTheDocument()
  })

  it('keeps viewers read-only', async () => {
    setRole('viewer')
    signIn()
    const { user } = renderDashboard(`${base}/flows`)

    await user.click(await screen.findByRole('button', { name: 'Actions for “Lead capture”' }))
    expect(await screen.findByRole('menuitem', { name: 'View sessions' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Pause' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Delete' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New flow' })).not.toBeInTheDocument()
  })
})

describe('flow sessions', () => {
  it('lists, filters and shows the steps of a session, then ends it', async () => {
    signIn()
    const { user } = renderDashboard(`${base}/flows/${flowIds.leadCapture}/sessions`)

    expect(await screen.findByRole('heading', { level: 1, name: 'Lead capture: sessions' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^Steps of/ })).toHaveLength(8))

    await user.selectOptions(screen.getByLabelText('Status'), 'completed')
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^Steps of/ })).toHaveLength(3))
    await user.selectOptions(screen.getByLabelText('Status'), '')
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^Steps of/ })).toHaveLength(8))

    await user.click(screen.getByRole('button', { name: `Steps of ${indianName(1)}` }))
    const drawer = await screen.findByRole('dialog', { name: indianName(1) })
    const steps = await within(drawer).findByRole('list', { name: 'Steps' })
    expect(within(steps).getAllByRole('listitem')).toHaveLength(4)
    expect(steps).toHaveTextContent('Ask a question')
    expect(steps).toHaveTextContent('ask_city')
    expect(within(drawer).getByRole('link', { name: 'Open conversation' })).toHaveAttribute(
      'href',
      `/app/w/${ids.sharmaSweets}/inbox/c3d4e5f6-a7b8-4c9d-8e0f-000000000001`,
    )

    await user.click(within(drawer).getByRole('button', { name: 'End session' }))
    await user.click(within(drawer).getByRole('button', { name: 'Yes, end session' }))
    const session = () => sessionsOf(flowIds.leadCapture).find(({ session }) => session.contact.name === indianName(1))?.session
    await waitFor(() => expect(session()?.status).toBe('completed'))
    expect(await within(drawer).findByText('Completed')).toBeInTheDocument()
    expect(within(drawer).queryByRole('button', { name: 'End session' })).not.toBeInTheDocument()
  })

  it('filters every flow by flow on the all-sessions page', async () => {
    signIn()
    const { user } = renderDashboard(`${base}/flows/sessions`)

    await waitFor(() => expect(screen.getAllByRole('button', { name: /^Steps of/ })).toHaveLength(8))
    const flowSelect = screen.getByLabelText('Flow')
    await waitFor(() => expect(within(flowSelect).getByRole('option', { name: 'Diwali gift box enquiry' })).toBeInTheDocument())
    await user.selectOptions(flowSelect, flowIds.giftBox)
    expect(await screen.findByText('No sessions match these filters')).toBeInTheDocument()
  })

  it('hides End session from viewers', async () => {
    setRole('viewer')
    signIn()
    const { user } = renderDashboard(`${base}/flows/${flowIds.leadCapture}/sessions`)

    await user.click(await screen.findByRole('button', { name: `Steps of ${indianName(1)}` }))
    const drawer = await screen.findByRole('dialog', { name: indianName(1) })
    await within(drawer).findByRole('list', { name: 'Steps' })
    expect(within(drawer).queryByRole('button', { name: 'End session' })).not.toBeInTheDocument()
  })
})

describe('flow mocks', () => {
  it('rejects publishing an invalid graph and publishes a valid one', async () => {
    signIn()
    renderDashboard(`${base}/flows`)
    await screen.findByRole('link', { name: 'Lead capture' })

    const { flowRequests, flowIssuesFromError } = await import('./api')
    const error = await flowRequests.publish(flowIds.giftBox).catch((caught: unknown) => caught)
    const issues = flowIssuesFromError(error)
    expect(issues?.some((issue) => issue.node_id === 'box_size' && issue.field === 'row:medium')).toBe(true)

    await act(async () => {
      await flowRequests.publish(flowIds.leadCapture)
    })
    const record = flowRecord(flowIds.leadCapture)!
    expect(record.versions).toHaveLength(3)
    expect(record.flow.published_version?.number).toBe(3)
    expect(record.flow.keywords).toEqual(['lead'])
  })
})
