import { useQueryClient } from '@tanstack/react-query'
import { isApiError } from '../../../api/errors'
import { queryKeys } from '../../../api/queryKeys'
import type { Me } from '../../../api/types'
import { refreshMe, useMe } from './session'

/**
 * Some actions need a confirmed email: connecting a WhatsApp number (or finishing a connection),
 * launching, scheduling or resuming a campaign, changing a scheduled one, and sending a team
 * invitation. The API decides (`email_verification_required` on the user, 403 `email_not_verified`
 * on the action); an unconfirmed email alone blocks nothing. Show `EmailVerificationNotice` or
 * `EmailVerificationDialog` where `blocked` stops an action.
 */
export function useEmailVerification() {
  const queryClient = useQueryClient()
  const blocked = useMe().data?.email_verification_required === true

  return {
    blocked,
    /**
     * Call with the error of a failed action. For 403 `email_not_verified` the cached user was out
     * of date: marks it blocked at once, re-reads it, and returns true (the notice explains it).
     */
    handleRejection(error: unknown): boolean {
      if (!isApiError(error, 'email_not_verified')) return false
      queryClient.setQueryData<Me>(queryKeys.me, (me) => me && { ...me, email_verification_required: true })
      refreshMe(queryClient).catch(() => undefined)
      return true
    },
  }
}
