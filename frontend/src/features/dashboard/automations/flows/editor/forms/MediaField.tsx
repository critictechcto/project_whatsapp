import { FileText, Image, Paperclip, Video, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useFormContext, useWatch, type FieldValues } from 'react-hook-form'
import { Button, FieldError } from '../../../../../../components/app'
import { attachmentRules, toSendError, uploadMedia, validateAttachment } from '../../../../inbox/api'
import { MEDIA_KINDS, type MediaKind } from '../nodeTypes'
import { useFieldError } from './useFieldError'

const rules = attachmentRules.filter((rule): rule is (typeof attachmentRules)[number] & { kind: MediaKind } =>
  (MEDIA_KINDS as readonly string[]).includes(rule.kind),
)
const accept = rules.flatMap((rule) => rule.mimeTypes).join(',')
const kindLabels: Record<MediaKind, string> = { image: 'Image', video: 'Video', document: 'Document' }
const kindIcons: Record<MediaKind, typeof Image> = { image: Image, video: Video, document: FileText }

type Upload = { name: string; progress: number }

/**
 * Attaches an image, video or document to a Send message step. The file is uploaded once to the
 * workspace's media storage (the same upload as the inbox) and sent as a real WhatsApp attachment.
 */
export function MediaField({ readOnly }: { readOnly: boolean }) {
  const { control, setValue } = useFormContext<FieldValues>()
  const [mediaId, mediaType, mediaName] = useWatch({ control, name: ['media_id', 'media_type', 'media_name'] }) as [unknown, unknown, unknown]
  const [upload, setUpload] = useState<Upload | null>(null)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const controllerRef = useRef<AbortController | null>(null)
  const fieldError = useFieldError('media_id')

  useEffect(() => () => controllerRef.current?.abort(), [])

  const setMedia = (id: string | null, kind: MediaKind | null, name: string) => {
    const options = { shouldDirty: true, shouldValidate: true }
    setValue('media_id', id, options)
    setValue('media_type', kind, options)
    setValue('media_name', name, options)
  }

  const choose = (file: File) => {
    const check = validateAttachment(file)
    if (!check.ok || check.kind === 'audio') {
      setError(check.ok ? 'Voice notes and audio files can’t be attached here. Use an image, a video or a document.' : check.reason)
      return
    }
    const kind = check.kind
    setError(null)
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setUpload({ name: file.name, progress: 0 })
    uploadMedia(file, { signal: controller.signal, onProgress: (progress) => setUpload({ name: file.name, progress }) })
      .then((asset) => {
        if (controller.signal.aborted) return
        setMedia(asset.id, kind, asset.file_name || file.name)
        setUpload(null)
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        setUpload(null)
        setError(toSendError(reason).message)
      })
  }

  const cancel = () => {
    controllerRef.current?.abort()
    setUpload(null)
  }

  const kind = (MEDIA_KINDS as readonly unknown[]).includes(mediaType) ? (mediaType as MediaKind) : 'document'
  const Icon = kindIcons[kind]
  const attached = typeof mediaId === 'string' && mediaId !== ''
  const name = typeof mediaName === 'string' && mediaName ? mediaName : kindLabels[kind]

  return (
    <div className="flex flex-col gap-2">
      {attached && !upload && (
        <div className="flex items-center gap-3 rounded-md border border-line bg-paper px-3 py-2">
          <Icon className="size-5 shrink-0 text-muted" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-ink" title={name}>
              {name}
            </p>
            <p className="text-xs text-muted">{kindLabels[kind]} · sent as a WhatsApp attachment</p>
          </div>
          {!readOnly && (
            <Button
              size="sm"
              variant="ghost"
              icon={<X className="size-4" aria-hidden="true" />}
              aria-label={`Remove ${name}`}
              onClick={() => setMedia(null, null, '')}
            />
          )}
        </div>
      )}
      {upload && (
        <div className="flex flex-col gap-1.5 rounded-md border border-line bg-paper px-3 py-2" role="status" aria-label={`Uploading ${upload.name}`}>
          <div className="flex items-center gap-2">
            <p className="min-w-0 flex-1 truncate text-sm text-ink">Uploading {upload.name}…</p>
            <Button size="sm" variant="ghost" onClick={cancel}>
              Cancel
            </Button>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-line" aria-hidden="true">
            <div className="h-full bg-accent transition-[width]" style={{ width: `${Math.round(upload.progress * 100)}%` }} />
          </div>
        </div>
      )}
      {!readOnly && !upload && (
        <div>
          <Button size="sm" variant="secondary" icon={<Paperclip className="size-4" aria-hidden="true" />} onClick={() => inputRef.current?.click()}>
            {attached ? 'Replace file' : 'Attach file'}
          </Button>
          <input
            ref={inputRef}
            type="file"
            accept={accept}
            className="sr-only"
            tabIndex={-1}
            aria-label="Attach an image, video or document"
            onChange={(event) => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (file) choose(file)
            }}
          />
        </div>
      )}
      {!attached && !upload && <p className="text-[13px] text-muted">Optional. {rules.map((rule) => rule.label).join('; ')}.</p>}
      {(error ?? fieldError) && <FieldError>{error ?? fieldError}</FieldError>}
    </div>
  )
}
