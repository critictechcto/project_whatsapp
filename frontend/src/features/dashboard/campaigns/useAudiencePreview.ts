import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, unwrap } from '../../../api/client'
import { isApiError } from '../../../api/errors'
import type { Schemas } from '../../../api/types'
import { useEmailVerification } from '../auth/emailVerification'
import { campaignKeys, storeCampaign, type Campaign } from './api'

type Audience = Schemas['CampaignAudienceRequest']

/** `value` once it has stopped changing for `delayMs`. Compares by JSON, so new objects with the same content don't reset it. */
export function useDebouncedJson<T>(value: T, delayMs: number): T {
  const json = JSON.stringify(value)
  const [debounced, setDebounced] = useState(json)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(json), delayMs)
    return () => clearTimeout(timer)
  }, [json, delayMs])
  return JSON.parse(debounced) as T
}

export function audienceIsEmpty(audience: Audience): boolean {
  return !audience.tag_ids?.length && !audience.contact_ids?.length
}

function sameAudience(saved: Campaign['audience'], audience: Audience): boolean {
  const key = ({ tag_ids, match, contact_ids }: Audience) => JSON.stringify([[...(tag_ids ?? [])].sort(), match ?? 'any', [...(contact_ids ?? [])].sort()])
  return key(saved) === key(audience)
}

/**
 * Live audience counts. The preview endpoint counts the campaign's saved audience, so the
 * (still editable) campaign is patched with the audience first. A scheduled campaign can't be patched
 * until the user's email is confirmed; its saved audience can still be counted.
 */
export function useAudiencePreview(workspaceId: string, campaignId: string | undefined, audience: Audience, delayMs = 300) {
  const queryClient = useQueryClient()
  const debounced = useDebouncedJson(audience, delayMs)
  const empty = audienceIsEmpty(debounced)
  const { blocked } = useEmailVerification()

  const query = useQuery({
    queryKey: campaignKeys.custom(workspaceId, 'audience-preview', campaignId ?? '', debounced, { blocked }),
    queryFn: async ({ signal }) => {
      const id = campaignId ?? ''
      try {
        const saved = await unwrap(api.PATCH('/api/v1/campaigns/{id}/', { params: { path: { id } }, body: { audience: debounced }, signal }))
        storeCampaign(queryClient, workspaceId, saved)
      } catch (error) {
        const saved = queryClient.getQueryData<Campaign>(campaignKeys.detail(workspaceId, id))
        if (!isApiError(error, 'email_not_verified') || !saved || !sameAudience(saved.audience, debounced)) throw error
      }
      return unwrap(api.POST('/api/v1/campaigns/{id}/audience-preview/', { params: { path: { id } }, signal }))
    },
    enabled: Boolean(campaignId) && !empty,
    placeholderData: keepPreviousData,
    staleTime: 10_000,
  })

  return { ...query, empty }
}
