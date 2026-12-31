import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { failureCodes } from '../../../components/app/whatsapp/failureCodes'
import { FailureHelpLink } from './FailureHelpLink'

const guide = 'https://upchatz.com/help/message-not-delivered/'

describe('failure help links', () => {
  it("open the code's section of the guide in a new tab, named with the reason", () => {
    render(<FailureHelpLink code="131049" reason="Not delivered: Meta held this message back for this customer." />)
    const link = screen.getByRole('link', {
      name: 'See why and what to do about “Not delivered: Meta held this message back for this customer” (code 131049), opens in a new tab',
    })
    expect(link).toHaveAttribute('href', `${guide}#code-131049`)
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    // A 44 px target on touch screens.
    expect(link).toHaveClass('touch-target')
  })

  it('send codes that share a section, UpChatz codes and unknown codes to the right place', () => {
    const { rerender } = render(<FailureHelpLink code="368" reason="Not delivered" />)
    expect(screen.getByRole('link')).toHaveAttribute('href', `${guide}#code-131031`)
    rerender(<FailureHelpLink code="plan_ended" reason="Not sent: your plan had ended" />)
    expect(screen.getByRole('link')).toHaveAttribute('href', `${guide}#plan-ended`)
    expect(screen.getByRole('link')).not.toHaveAccessibleName(/plan_ended/)
    rerender(<FailureHelpLink code="999999" reason="Not delivered" />)
    expect(screen.getByRole('link')).toHaveAttribute('href', `${guide}#other-code`)
    rerender(<FailureHelpLink code="" reason="Not delivered" />)
    expect(screen.getByRole('link')).toHaveAttribute('href', `${guide}#other-code`)
  })

  it('link every listed code to its own anchor', () => {
    for (const entry of failureCodes) {
      for (const code of entry.codes) {
        const { unmount } = render(<FailureHelpLink code={code} reason="Not delivered" />)
        expect(screen.getByRole('link')).toHaveAttribute('href', `${guide}#${entry.anchor}`)
        unmount()
      }
    }
  })
})
