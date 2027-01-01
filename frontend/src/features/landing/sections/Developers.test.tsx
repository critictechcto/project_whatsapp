import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { DEVELOPER_API_URL } from '../../../config/developerApi'
import { helpHref } from '../../../config/site'
import { Developers } from './Developers'

describe('Developers section', () => {
  it('describes the API as it is: live, on every plan, with the real endpoint and the guide', async () => {
    render(<Developers />)
    const section = document.getElementById('developers')!
    expect(within(section).getByRole('heading', { name: /Send WhatsApp messages from your own code/ })).toBeInTheDocument()
    expect(section).toHaveTextContent('On every plan')
    expect(section).toHaveTextContent('marketing templates need a plan with campaigns')
    expect(section).not.toHaveTextContent(/coming soon|not available|webhook|test key|free-form/i)
    expect(within(section).getByRole('link', { name: 'Read the developer guide' })).toHaveAttribute('href', helpHref('developer-api'))

    const code = section.querySelector('pre')!
    expect(code).toHaveTextContent(DEVELOPER_API_URL)
    expect(code).toHaveTextContent('Authorization: Bearer $UPCHATZ_API_KEY')
    expect(code.textContent).toContain('"whatsapp_permission": true')

    await userEvent.setup().click(screen.getByRole('button', { name: 'Response (202)' }))
    expect(section.querySelector('pre')!.textContent).toContain('"status": "accepted"')
  })
})
