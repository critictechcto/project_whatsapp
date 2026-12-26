import { render } from '@testing-library/react'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { numberRule } from './config/site'
import { Faq } from './features/landing/sections/Faq'
import { GettingConnected } from './features/landing/sections/GettingConnected'
import { checklistSections, setupChecklistFaq } from './features/setup-checklist/content'

/*
 * UpChatz doesn't offer keeping the WhatsApp Business app on a connected number ("coexistence"): the
 * dashboard always connects without it. No page may promise it.
 */
const CLAIM = /coexist|keep(s)? (using )?the (WhatsApp Business )?app (and|while|on (the same|your connected))|stay(s)? on the (WhatsApp Business )?app while/i

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const file = path.join(dir, name)
    if (statSync(file).isDirectory()) return sourceFiles(file)
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [file] : []
  })
}

describe('the "same number" claim', () => {
  it('is gone from the landing FAQ and Getting connected, which state the rule instead', () => {
    const faq = render(<Faq />).container.textContent ?? ''
    const connected = render(<GettingConnected />).container.textContent ?? ''
    expect(faq).not.toMatch(CLAIM)
    expect(connected).not.toMatch(CLAIM)
    expect(faq).toContain(numberRule.rule)
    expect(connected).toMatch(/use another number/i)
  })

  it('is gone from the setup checklist and its FAQ data', () => {
    const text = JSON.stringify([checklistSections, setupChecklistFaq])
    expect(text).not.toMatch(CLAIM)
    expect(text).toContain(numberRule.rule)
  })

  it('appears in no page text: only code identifiers named after the API field remain', () => {
    const src = path.resolve(__dirname)
    // The API field and its readers (`is_coexistence`, `coexistence: false`, `body.coexistence`) are code,
    // not words a customer reads. Anything else that mentions it is page text and must go.
    const identifiers = /\bis_coexistence\b|\bcoexistence\s*[:?]|\.coexistence\b/g
    const offenders = sourceFiles(src)
      .map((file) => path.relative(src, file).replaceAll('\\', '/'))
      .filter((file) => /coexist/i.test(readFileSync(path.join(src, file), 'utf8').replace(identifiers, '')))
    expect(offenders).toEqual([])
  })
})
