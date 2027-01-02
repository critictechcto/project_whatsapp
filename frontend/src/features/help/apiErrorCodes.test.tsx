import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { apiErrorAnchor, API_ERRORS_GUIDE_SLUG, DEVELOPER_API_ERRORS } from '../../config/developerApiErrors'
import { helpHref } from '../../config/site'
import HelpApp from './HelpApp'
import { guideBySlug } from './registry'

afterEach(() => {
  window.history.replaceState(null, '', '/')
})

/** The section of the error codes page that lists a status. */
const sectionOf = (status: number) => ([411, 413, 415].includes(status) ? 'status-body' : `status-${status}`)

describe('the API error codes page', () => {
  it('explains every code once, at #error-<code>, under its HTTP status', async () => {
    const guide = guideBySlug(API_ERRORS_GUIDE_SLUG)!
    window.history.replaceState(null, '', helpHref(guide.slug))
    render(<HelpApp pathname={helpHref(guide.slug)} />)
    await screen.findByRole('heading', { level: 2, name: guide.headings[0].title })
    for (const { status, code } of DEVELOPER_API_ERRORS) {
      const card = document.getElementById(apiErrorAnchor(code)!)
      expect(card, code).not.toBeNull()
      expect(card, code).toHaveTextContent(code)
      expect(card, code).toHaveTextContent(String(status))
      expect(card, code).toHaveTextContent('What to do')
      expect(card!.closest('section')?.getAttribute('aria-labelledby'), code).toBe(sectionOf(status))
    }
    expect(document.querySelectorAll('main [id^="error-"]')).toHaveLength(DEVELOPER_API_ERRORS.length)
  })
})
