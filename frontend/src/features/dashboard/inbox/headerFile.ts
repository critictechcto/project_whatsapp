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
const uploaded = new Map<string, { name: string; size: number; type: string; url: string | null }>()
/** Previews kept at most; the oldest is dropped (and its object URL revoked) past this. */
export const MAX_REMEMBERED_HEADER_FILES = 20

export function rememberHeaderFile(id: string, file: File) {
  forgetHeaderFile(id)
  const url = file.type.startsWith('image/') && typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null
  uploaded.set(id, { name: file.name, size: file.size, type: file.type, url })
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

/** What a preview knows about a header file: its name and size, and a picture for images. */
export type HeaderFileInfo = {
  name: string | null
  size: number | null
  mimeType: string | null
  /** A picture to show (an object URL), for images only. */
  url: string | null
  /** Details or picture still loading. */
  loading: boolean
  /** The file can't be read any more (deleted, or not in this workspace). */
  missing: boolean
}

/** Adds the header file's picture, name and size to a template preview. */
export function withHeaderFile(preview: PreviewMessage, file: HeaderFileInfo | null | undefined): PreviewMessage {
  if (!preview.header || !file) return preview
  return { ...preview, header: { ...preview.header, ...headerPreviewOf(file) } }
}

/** The preview fields of a header file (for `TemplatePicker`'s and `TemplateVariableForm`'s `headerPreview`). */
export function headerPreviewOf(file: HeaderFileInfo | null | undefined) {
  if (!file) return undefined
  return { mediaUrl: file.url, fileName: file.name, fileSize: file.size, loading: file.loading }
}
