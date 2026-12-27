import { ApiError, errorMessage } from '../../../../api/errors'
import type { Schemas } from '../../../../api/types'
import { uploadWithProgress, type UploadOptions } from '../../../../api/upload'
import type { MediaUploadKind } from '../../../../components/app'

export type MediaSample = Schemas['MediaSample']
export type SampleFormat = 'IMAGE' | 'VIDEO' | 'DOCUMENT'

const MB = 1024 * 1024

/**
 * What Meta's upload for review samples accepts (JPG, PNG, MP4, PDF) and UpChatz's size caps
 * (`backend/apps/message_templates/samples.py`). The server reads the type from the file itself.
 */
export const sampleRules: Record<SampleFormat, { kind: MediaUploadKind; noun: string; mimeTypes: string[]; extensions: string[]; maxBytes: number; types: string }> = {
  IMAGE: { kind: 'image', noun: 'image', mimeTypes: ['image/jpeg', 'image/png'], extensions: ['.jpg', '.jpeg', '.png'], maxBytes: 5 * MB, types: 'JPG or PNG, up to 5 MB' },
  VIDEO: { kind: 'video', noun: 'video', mimeTypes: ['video/mp4'], extensions: ['.mp4'], maxBytes: 16 * MB, types: 'MP4, up to 16 MB' },
  DOCUMENT: { kind: 'document', noun: 'PDF', mimeTypes: ['application/pdf'], extensions: ['.pdf'], maxBytes: 16 * MB, types: 'PDF, up to 16 MB' },
}

export function isSampleFormat(value: string): value is SampleFormat {
  return value === 'IMAGE' || value === 'VIDEO' || value === 'DOCUMENT'
}

export function sampleAccept(format: SampleFormat): string {
  const rule = sampleRules[format]
  return [...rule.mimeTypes, ...rule.extensions].join(',')
}

/** A quick check before uploading; the server checks the content again. */
export function checkSampleFile(format: SampleFormat, file: Pick<File, 'name' | 'type' | 'size'>): string | null {
  const rule = sampleRules[format]
  const name = file.name.toLowerCase()
  const typeOk = rule.mimeTypes.includes(file.type) || (!file.type && rule.extensions.some((extension) => name.endsWith(extension)))
  if (!typeOk) return `${file.name} can't be used here. Choose a ${rule.types.split(',')[0]} file.`
  if (file.size > rule.maxBytes) return `${file.name} is too big. A sample ${rule.noun} can be up to ${rule.maxBytes / MB} MB.`
  return null
}

/** `POST templates/media-samples/`: Meta keeps the file for its review; UpChatz doesn't store it. */
export function uploadTemplateSample(file: File, { format, waba }: { format: SampleFormat; waba: string }, options: UploadOptions): Promise<MediaSample> {
  return uploadWithProgress<MediaSample>(
    '/api/v1/templates/media-samples/',
    () => {
      const form = new FormData()
      form.append('file', file)
      form.append('header_format', format)
      form.append('waba', waba)
      return form
    },
    options,
  )
}

/** Plain words for a failed sample upload. */
export function sampleErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case 'unsupported_file_type':
      case 'file_too_large':
      case 'sample_upload_failed':
        return error.message
      case 'http_413':
        return 'This file is too big for a sample.'
      case 'whatsapp_not_connected':
        return "Your WhatsApp number isn't connected right now. Reconnect it on the WhatsApp page, then try again."
      case 'upstream_unavailable':
        return "Meta didn't answer. Wait a moment and try again."
      case 'throttled':
        return 'Too many uploads in a short time. Wait a few minutes and try again.'
      case 'invalid': {
        const fields = error.fieldErrors
        return fields.file ?? fields.waba ?? fields.header_format ?? errorMessage(error)
      }
    }
  }
  return errorMessage(error, "The file couldn't be uploaded. Try again.")
}
