import { env } from '../config/env'
import { ensureAccessToken, refreshAccessToken } from '../lib/auth/refresh'
import { tokenStore } from '../lib/auth/tokens'
import { getActiveWorkspaceId, WORKSPACE_HEADER } from './client'
import { ApiError } from './errors'

export type UploadOptions = { onProgress: (fraction: number) => void; signal?: AbortSignal }

type XhrResult = { status: number; body: unknown }

function xhrUpload(path: string, form: FormData, token: string | null, onProgress: (fraction: number) => void, signal?: AbortSignal) {
  return new Promise<XhrResult>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Upload cancelled', 'AbortError'))
      return
    }
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${env.apiUrl}${path}`)
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    const workspaceId = getActiveWorkspaceId()
    if (workspaceId) xhr.setRequestHeader(WORKSPACE_HEADER, workspaceId)
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total)
    }
    xhr.onload = () => {
      let body: unknown
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null
      } catch {
        body = null
      }
      resolve({ status: xhr.status, body })
    }
    xhr.onerror = () => reject(new TypeError('Network request failed'))
    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'))
    signal?.addEventListener('abort', () => xhr.abort(), { once: true })
    xhr.send(form)
  })
}

/**
 * Multipart `POST` with upload progress. Uses XHR (fetch has no upload progress), with the same
 * auth and workspace headers as the API client and one refresh-and-retry on 401. `buildForm` is
 * called for each attempt, so the body can be sent again after a refresh.
 */
export async function uploadWithProgress<T>(path: string, buildForm: () => FormData, { onProgress, signal }: UploadOptions): Promise<T> {
  await ensureAccessToken()
  const sentWith = tokenStore.getAccess()
  let result = await xhrUpload(path, buildForm(), sentWith, onProgress, signal)
  if (result.status === 401 && tokenStore.mayRefresh()) {
    const refreshed = await refreshAccessToken(sentWith).then(
      () => true,
      () => false,
    )
    if (refreshed) result = await xhrUpload(path, buildForm(), tokenStore.getAccess(), onProgress, signal)
  }
  if (result.status < 200 || result.status >= 300) throw new ApiError(result.status, result.body)
  onProgress(1)
  return result.body as T
}
