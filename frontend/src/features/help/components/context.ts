import { createContext, use } from 'react'
import type { HelpGuide } from '../registry'

/** The guide being shown, so its sections take their titles from the registry. */
export const CurrentGuide = createContext<HelpGuide | null>(null)

/** The number of the step a drawing sits in, so `Highlight` can mark the button with the same number. */
export const StepNumber = createContext<number | null>(null)

export function useStepNumber() {
  return use(StepNumber)
}

/** Goes to a search result. An object, so tests can watch navigation (jsdom has none). */
export const helpNavigation = {
  go(href: string) {
    window.location.assign(href)
  },
  /** Forwards an old link to its new page without leaving the old address in the history. */
  replace(href: string) {
    window.location.replace(href)
  },
}
