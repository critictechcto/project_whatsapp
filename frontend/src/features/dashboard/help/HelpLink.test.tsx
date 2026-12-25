import { render, screen } from '@testing-library/react'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import path from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SetupChecklist } from '../home/components/SetupChecklist'
import { HelpLink } from './HelpLink'

afterEach(() => {
  vi.unstubAllEnvs()
  vi.resetModules()
})

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const file = path.join(dir, name)
    if (statSync(file).isDirectory()) return sourceFiles(file)
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [file] : []
  })
}

describe('dashboard help links', () => {
  it('open the guide on https://upchatz.com/help/ in a new tab', () => {
    render(<HelpLink slug="connect-whatsapp-number">Step-by-step guide</HelpLink>)
    const link = screen.getByRole('link', { name: /Step-by-step guide/ })
    expect(link).toHaveAttribute('href', 'https://upchatz.com/help/connect-whatsapp-number/')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it('point at the public site even when the dashboard runs on its own host', async () => {
    vi.stubEnv('VITE_APP_URL', 'https://app.upchatz.com')
    vi.resetModules()
    const { helpUrl } = await import('../../../config/site')
    expect(helpUrl()).toBe('https://upchatz.com/help/')
    expect(helpUrl('meta-payment-method', 'add-upi')).toBe('https://upchatz.com/help/meta-payment-method/#add-upi')
  })

  it('show "How to" on a setup step that has a guide', () => {
    render(
      <SetupChecklist
        steps={[{ id: 'whatsapp', title: 'Connect WhatsApp', description: '', cta: 'Connect number', state: 'todo', helpSlug: 'connect-whatsapp-number' }]}
      />,
    )
    expect(screen.getByRole('link', { name: /How to: Connect WhatsApp/ })).toHaveAttribute(
      'href',
      'https://upchatz.com/help/connect-whatsapp-number/',
    )
  })

  it('are built only with helpUrl: no dashboard file links to the help centre on its own host', () => {
    const dashboard = path.resolve(__dirname, '..')
    const files = sourceFiles(dashboard)
    for (const file of files) {
      const code = readFileSync(file, 'utf8')
      expect(code, file).not.toMatch(/helpHref\(|site\.links\.help|['"`]\/help\//)
    }
    const linked = files.filter((file) => /<HelpLink\b|helpUrl\(/.test(readFileSync(file, 'utf8'))).map((file) => path.basename(file))
    expect(linked).toEqual(
      expect.arrayContaining(['ConnectWhatsAppDialog.tsx', 'WhatsAppPage.tsx', 'HomePage.tsx', 'SetupChecklist.tsx', 'BillingPage.tsx', 'UserMenu.tsx']),
    )
  })
})
