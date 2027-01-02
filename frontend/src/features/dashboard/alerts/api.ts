import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { api, unwrap } from '../../../api/client'
import { workspaceKeys } from '../../../api/queryKeys'
import type { Schemas } from '../../../api/types'
import { useRealtimeEvent } from '../../../lib/realtime/hooks'
import { useWorkspace } from '../../../lib/workspace'
import { useMe } from '../auth/session'
import { useSubscription } from '../billing/queries'

export type WorkspaceAlert = Schemas['Alert']
export type AlertLevel = Schemas['AlertLevelEnum']
export type AlertArea = Schemas['AlertAreaEnum']
export type AlertKind = Schemas['AlertKindEnum']
export type WorkspaceAlerts = Schemas['Alerts']

export const alertKeys = workspaceKeys('alerts')

/** How often the shell rechecks alerts while the tab is open (they also refresh on realtime events). */
export const ALERTS_REFETCH_MS = 60_000
/** Realtime events arrive in bursts while a campaign sends: one refetch after a short pause. */
const REFRESH_DEBOUNCE_MS = 4_000

/**
 * The workspace's active alerts (`GET /api/v1/analytics/alerts/`), shared by the banner, the nav
 * marks and the alerts list. Every member may read it on any plan.
 */
export function useWorkspaceAlerts() {
  const { workspaceId } = useWorkspace()
  return useQuery({
    queryKey: alertKeys.list(workspaceId),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/analytics/alerts/', { signal })),
    refetchInterval: ALERTS_REFETCH_MS,
    staleTime: 15_000,
  })
}

/**
 * Refetches alerts when something that changes them happens: a campaign pauses or finishes, or a
 * message fails (Meta's payment or account problems show up as failed messages). The API caches
 * the workspace's alerts for 30 seconds. Mounted once, in the shell.
 */
export function useAlertsRefresh() {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current)
    },
    [],
  )

  const refresh = () => {
    if (timer.current) return
    timer.current = setTimeout(() => {
      timer.current = null
      void queryClient.invalidateQueries({ queryKey: alertKeys.all(workspaceId) })
    }, REFRESH_DEBOUNCE_MS)
  }

  // A plan bought or ended, or the email confirmed: the billing and email alerts follow.
  const subscriptionStatus = useSubscription().data?.status
  const verified = Boolean(useMe().data?.email_verified_at)
  const seen = useRef<string | null>(null)
  useEffect(() => {
    const state = `${subscriptionStatus ?? ''}:${verified}`
    if (seen.current !== null && seen.current !== state) {
      void queryClient.invalidateQueries({ queryKey: alertKeys.all(workspaceId) })
    }
    seen.current = state
  }, [subscriptionStatus, verified, queryClient, workspaceId])

  useRealtimeEvent('campaign.progress', ({ status }) => {
    if (status !== 'running') refresh()
  })
  // Only failures can raise an alert; a cleared one shows on the next minute's refetch.
  useRealtimeEvent('message.status', ({ status }) => {
    if (status === 'failed') refresh()
  })
}

/** Marks an alert with a `seen_key` as seen by this member (a finished campaign's failures). */
export function useMarkAlertSeen() {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (key: string) => unwrap(api.POST('/api/v1/analytics/alerts/seen/', { body: { key } })),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: alertKeys.all(workspaceId) }),
  })
}

/** Posts the seen key of the alert about `subjectId` once, when this page opens with one. */
export function useSeenOnOpen(subjectId: string) {
  useSeenOnOpenWhere((alert) => alert.subject?.id === subjectId)
}

/**
 * Posts the seen key of the alert of `kind` once, when this page opens with one: for alerts without
 * a subject, such as order alerts that didn't reach the seller's WhatsApp (cleared by opening Orders).
 */
export function useSeenKindOnOpen(kind: AlertKind) {
  useSeenOnOpenWhere((alert) => alert.kind === kind)
}

function useSeenOnOpenWhere(match: (alert: WorkspaceAlert) => boolean) {
  const alerts = useWorkspaceAlerts()
  const mark = useMarkAlertSeen()
  const sent = useRef(new Set<string>())
  const key = alerts.data?.alerts.find((alert) => alert.seen_key && match(alert))?.seen_key
  const { mutate } = mark
  useEffect(() => {
    if (!key || sent.current.has(key)) return
    sent.current.add(key)
    mutate(key)
  }, [key, mutate])
}
