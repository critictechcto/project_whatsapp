import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../api/client'
import { workspaceKeys } from '../../../api/queryKeys'
import type { Schemas } from '../../../api/types'
import { useWorkspace } from '../../../lib/workspace'

export type WhatsAppAccount = Schemas['WhatsAppBusinessAccount']

/** Query keys for this area: `['ws', workspaceId, 'whatsapp', ...]`. */
export const whatsappKeys = workspaceKeys('whatsapp')

export function isOnboardingInProgress(account: Pick<WhatsAppAccount, 'onboarding_status' | 'status'>) {
  return account.status !== 'disconnected' && account.onboarding_status !== 'completed' && account.onboarding_status !== 'failed'
}

type PolledAccount = Pick<WhatsAppAccount, 'onboarding_status' | 'status'> & {
  phone_numbers: readonly Pick<Schemas['PhoneNumber'], 'registration_status' | 'is_coexistence' | 'updated_at'>[]
}

/** The server's retries for one number end well within this time. */
const REGISTERING_MS = 30 * 60_000

/** Fast while a setup runs, slower while a connected account's other number is being registered. */
export function accountsRefetchInterval(accounts: readonly PolledAccount[] | undefined, now = Date.now()) {
  if (accounts?.some(isOnboardingInProgress)) return 3000
  const registering = accounts?.some(
    (account) =>
      account.status !== 'disconnected' &&
      account.phone_numbers.some(
        (number) => number.registration_status === 'pending' && !number.is_coexistence && now - Date.parse(number.updated_at) < REGISTERING_MS,
      ),
  )
  return registering ? 10_000 : false
}

/** Connected WhatsApp Business Accounts with their numbers. Polls while a setup or registration is still running. */
export function useWhatsAppAccounts() {
  const { workspaceId } = useWorkspace()
  return useQuery({
    queryKey: whatsappKeys.custom(workspaceId, 'accounts'),
    queryFn: async ({ signal }) => {
      const page = await unwrap(api.GET('/api/v1/whatsapp/accounts/', { params: { query: { page_size: 50 } }, signal }))
      return page.results
    },
    refetchInterval: (query) => accountsRefetchInterval(query.state.data),
  })
}

export function useSignupConfig(enabled: boolean) {
  const { workspaceId } = useWorkspace()
  return useQuery({
    queryKey: whatsappKeys.custom(workspaceId, 'signup-config'),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/whatsapp/signup-config/', { signal })),
    enabled,
    staleTime: 10 * 60_000,
  })
}
