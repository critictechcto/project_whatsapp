import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../api/client'
import { isApiError } from '../../../api/errors'
import { useObjectUrl } from '../../../components/app/mediaUpload'
import { useWorkspace } from '../../../lib/workspace'
import { fetchMediaAssetFile, inboxKeys } from './api'
import { uploadedHeaderFile, type HeaderFileInfo } from './headerFile'

/** A missing or foreign file answers 404; retrying can't help. Other errors get one retry. */
const retryUnlessGone = (failures: number, error: unknown) => !(isApiError(error) && error.status === 404) && failures < 1

/**
 * A header file (or attachment) by its id, for previews and the upload field.
 *
 * A file uploaded in this tab is known at once (its picture is a local object URL). A saved one
 * (a rule, flow, campaign or store setting opened after a reload) is read from
 * `GET /api/v1/inbox/media/{id}/` and, for pictures, its bytes from `.../file/` with the access
 * token, shown through an object URL that is revoked when the preview goes away. Nothing is a
 * public or expiring link, so there is nothing to refresh; files never change, so the details stay
 * cached for the session.
 */
export function useHeaderFile(id: string | null | undefined): HeaderFileInfo | null {
  const { workspaceId } = useWorkspace()
  const assetId = id || ''
  const local = uploadedHeaderFile(assetId)
  const details = useQuery({
    queryKey: inboxKeys.mediaAsset(workspaceId, assetId),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/inbox/media/{id}/', { params: { path: { id: assetId } }, signal })),
    enabled: Boolean(assetId) && !local,
    staleTime: Infinity,
    retry: retryUnlessGone,
  })
  const mimeType = local?.type || details.data?.mime_type || null
  const isImage = Boolean(mimeType?.startsWith('image/'))
  const picture = useQuery({
    queryKey: inboxKeys.mediaAssetFile(workspaceId, assetId),
    queryFn: ({ signal }) => fetchMediaAssetFile(assetId, signal),
    enabled: Boolean(assetId) && !local && isImage,
    staleTime: Infinity,
    retry: retryUnlessGone,
  })
  const pictureUrl = useObjectUrl(local ? null : picture.data)

  if (!assetId) return null
  if (local) return { name: local.name, size: local.size, mimeType: local.type || null, url: local.url, loading: false, missing: false }
  return {
    name: details.data?.file_name ?? null,
    size: details.data?.size ?? null,
    mimeType,
    url: pictureUrl,
    loading: details.isPending || (isImage && picture.isPending),
    missing: details.isError || picture.isError,
  }
}
