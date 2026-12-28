import type { MessageTemplate } from '../../../api/types'
import { findComponent, type PreviewMessage } from '../../../components/app/whatsapp/template'
import { attachmentRules, validateAttachment, type AttachmentKind } from './api'

/** A template header that carries a file chosen when sending (not text, not a location). */
export type HeaderFileFormat = 'IMAGE' | 'VIDEO' | 'DOCUMENT'

const KINDS: Record<HeaderFileFormat, Exclude<AttachmentKind, 'audio'>> = { IMAGE: 'image', VIDEO: 'video', DOCUMENT: 'document' }
export const headerFileNouns: Record<HeaderFileFormat, string> = { IMAGE: 'picture', VIDEO: 'video', DOCUMENT: 'document' }

export function headerFileFormat(template: Pick<MessageTemplate, 'components'> | null | undefined): HeaderFileFormat | null {
  if (!template) return null
  const format = String(findComponent(template, 'HEADER')?.format ?? '').toUpperCase()
  return format === 'IMAGE' || format === 'VIDEO' || format === 'DOCUMENT' ? format : null
}

export function headerFileKind(format: HeaderFileFormat) {
  return KINDS[format]
}

export function headerFileRule(format: HeaderFileFormat) {
  return attachmentRules.find((rule) => rule.kind === KINDS[format])!
}

/** A quick check in the browser; the server checks the file's content again. */
export function checkHeaderFile(format: HeaderFileFormat, file: File): string | null {
  const check = validateAttachment(file)
  if (!check.ok) return check.reason
  if (check.kind !== KINDS[format]) return `${file.name} isn't a ${headerFileNouns[format]}. This template's header needs ${headerFileRule(format).label}.`
  return null
}

/** Files uploaded in this tab, so forms can show their name and a picture preview by id. */
const uploaded = new Map<string, { name: string; size: number; url: string | null }>()
/** Previews kept at most; the oldest is dropped (and its object URL revoked) past this. */
export const MAX_REMEMBERED_HEADER_FILES = 20

export function rememberHeaderFile(id: string, file: File) {
  forgetHeaderFile(id)
  const url = file.type.startsWith('image/') && typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null
  uploaded.set(id, { name: file.name, size: file.size, url })
  while (uploaded.size > MAX_REMEMBERED_HEADER_FILES) forgetHeaderFile(uploaded.keys().next().value)
}

/** Drops a remembered file and revokes its preview URL (on replace or remove). */
export function forgetHeaderFile(id: string | null | undefined) {
  if (!id) return
  const entry = uploaded.get(id)
  if (entry?.url && typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(entry.url)
  uploaded.delete(id)
}

export function uploadedHeaderFile(id: string | null | undefined) {
  return id ? uploaded.get(id) : undefined
}

/** Adds the header file's picture (or name) to a template preview. */
export function withHeaderFile(preview: PreviewMessage, id: string | null | undefined): PreviewMessage {
  const file = uploadedHeaderFile(id)
  if (!preview.header || !file) return preview
  return { ...preview, header: { ...preview.header, mediaUrl: file.url, fileName: file.name } }
}
