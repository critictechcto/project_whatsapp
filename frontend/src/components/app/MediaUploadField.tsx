import { CloudUpload, FileText, Image, RefreshCw, Trash2, Video } from 'lucide-react'
import { useEffect, useId, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { cn } from '../../lib/cn'
import { Button } from './Button'
import { formatFileSize } from './mediaUpload'
import { buttonClasses } from './styles'

export type MediaUploadKind = 'image' | 'video' | 'document'

/** What is attached now. `previewUrl` (an object URL or link) shows a thumbnail for images. */
export type AttachedMedia = { name: string; size?: number | null; previewUrl?: string | null }

export type MediaUploadOptions = { onProgress: (fraction: number) => void; signal?: AbortSignal }

type MediaUploadFieldProps<T> = {
  label: string
  required?: boolean
  /** Accepted types and size, in plain words. */
  hint?: ReactNode
  /** Input `accept`, e.g. `image/jpeg,image/png`. */
  accept: string
  kind: MediaUploadKind
  current: AttachedMedia | null
  /** Shown under the name of an attached file, e.g. "Sample already added". */
  currentNote?: ReactNode
  disabled?: boolean
  /** An error from the surrounding form (for example "Add a sample image"). */
  error?: string | null
  /** Id of the file input, so a form can move focus to it. */
  inputId?: string
  /** A quick check in the browser; return a message to refuse the file. The server checks again. */
  check?: (file: File) => string | null
  upload: (file: File, options: MediaUploadOptions) => Promise<T>
  onUploaded: (result: T, file: File) => void
  onRemove: () => void
  /** Plain words for a failed upload. */
  describeError: (error: unknown) => string
  onBusyChange?: (busy: boolean) => void
  /** For pictures: a gentle note from the attached picture's natural size (e.g. a square header). Never blocks. */
  imageNote?: (size: { width: number; height: number }) => ReactNode | null
}

const kindIcons = { image: Image, video: Video, document: FileText }

type Progress = { name: string; size: number; fraction: number }

/**
 * Upload one file with a button or by drag and drop: shows the name, size, progress and, for
 * images, a preview; offers Replace and Remove. The real file input stays keyboard-focusable,
 * and progress, success and errors are announced to screen readers.
 */
export function MediaUploadField<T>({
  label,
  required = false,
  hint,
  accept,
  kind,
  current,
  currentNote,
  disabled = false,
  error,
  inputId,
  check,
  upload,
  onUploaded,
  onRemove,
  describeError,
  onBusyChange,
  imageNote,
}: MediaUploadFieldProps<T>) {
  const generatedId = useId()
  const id = inputId ?? `${generatedId}-file`
  const labelId = `${generatedId}-label`
  const hintId = `${generatedId}-hint`
  const errorId = `${generatedId}-error`
  const [progress, setProgress] = useState<Progress | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const [dragging, setDragging] = useState(false)
  const [imageSize, setImageSize] = useState<{ url: string; width: number; height: number } | null>(null)
  const controllerRef = useRef<AbortController | null>(null)
  const busyRef = useRef(onBusyChange)
  useEffect(() => {
    busyRef.current = onBusyChange
  })

  // Leaving (for example when the header type changes) cancels a running upload.
  useEffect(
    () => () => {
      if (controllerRef.current) {
        controllerRef.current.abort()
        busyRef.current?.(false)
      }
    },
    [],
  )

  const finish = () => {
    controllerRef.current = null
    setProgress(null)
    onBusyChange?.(false)
  }

  const choose = (file: File) => {
    if (disabled) return
    const refusal = check?.(file) ?? null
    if (refusal) {
      setUploadError(refusal)
      return
    }
    setUploadError(null)
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setProgress({ name: file.name, size: file.size, fraction: 0 })
    setAnnouncement(`Uploading ${file.name}.`)
    onBusyChange?.(true)
    upload(file, {
      signal: controller.signal,
      onProgress: (fraction) => {
        if (!controller.signal.aborted) setProgress({ name: file.name, size: file.size, fraction })
      },
    })
      .then((result) => {
        if (controller.signal.aborted) return
        finish()
        setAnnouncement(`${file.name} added.`)
        onUploaded(result, file)
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        finish()
        const message = describeError(reason)
        setUploadError(message)
        setAnnouncement('')
      })
  }

  const cancel = () => {
    controllerRef.current?.abort()
    finish()
    setAnnouncement('Upload cancelled.')
  }

  const remove = () => {
    setUploadError(null)
    setAnnouncement(`${current?.name ?? 'File'} removed.`)
    onRemove()
  }

  const onDragOver = (event: DragEvent) => {
    event.preventDefault()
    if (!disabled && !progress) setDragging(true)
  }
  const onDrop = (event: DragEvent) => {
    event.preventDefault()
    setDragging(false)
    if (progress) return
    const file = event.dataTransfer.files?.[0]
    if (file) choose(file)
  }

  const shownError = uploadError ?? error ?? null
  const shapeNote =
    imageNote && !progress && kind === 'image' && current?.previewUrl && imageSize?.url === current.previewUrl ? imageNote(imageSize) : null
  const describedBy = [hint ? hintId : null, shownError ? errorId : null].filter(Boolean).join(' ') || undefined
  const Icon = kindIcons[kind]

  const fileInput = (name: string) => (
    <input
      id={id}
      type="file"
      accept={accept}
      disabled={disabled}
      aria-label={name}
      aria-describedby={describedBy}
      aria-invalid={shownError ? true : undefined}
      className="sr-only"
      onChange={(event) => {
        const file = event.target.files?.[0]
        event.target.value = ''
        if (file) choose(file)
      }}
    />
  )

  return (
    <div className="flex flex-col gap-1.5" role="group" aria-labelledby={labelId}>
      <span id={labelId} className="text-[13px] font-medium text-ink">
        {label}
        {required && (
          <span aria-hidden="true" className="ml-0.5 text-signal">
            *
          </span>
        )}
      </span>

      {progress ? (
        <div className="flex flex-col gap-2 rounded-lg border border-line bg-paper px-3 py-3">
          <div className="flex items-center gap-3">
            <Icon className="size-5 shrink-0 text-muted" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm text-ink" title={progress.name}>
                Uploading {progress.name}…
              </p>
              <p className="text-xs text-muted">
                {formatFileSize(progress.size)} · {Math.round(progress.fraction * 100)}%
              </p>
            </div>
            <Button variant="ghost" className="min-h-11" onClick={cancel}>
              Cancel
            </Button>
          </div>
          <div
            role="progressbar"
            aria-label={`Uploading ${progress.name}`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(progress.fraction * 100)}
            className="h-1.5 overflow-hidden rounded-full bg-line"
          >
            <div className="h-full bg-accent transition-[width]" style={{ width: `${Math.round(progress.fraction * 100)}%` }} />
          </div>
        </div>
      ) : current ? (
        <div
          className={cn('flex flex-wrap items-center gap-3 rounded-lg border bg-paper px-3 py-3', dragging ? 'border-accent' : 'border-line')}
          onDragOver={onDragOver}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          {current.previewUrl && kind === 'image' ? (
            <img
              src={current.previewUrl}
              alt={`Preview of ${current.name}`}
              className="size-14 shrink-0 rounded-md border border-line object-cover"
              onLoad={(event) => {
                const { naturalWidth: width, naturalHeight: height } = event.currentTarget
                if (current.previewUrl) setImageSize({ url: current.previewUrl, width, height })
              }}
            />
          ) : (
            <span className="grid size-14 shrink-0 place-items-center rounded-md bg-ink/5 text-muted">
              <Icon className="size-6" aria-hidden="true" />
            </span>
          )}
          <div className="min-w-0 flex-1 basis-40">
            <p className="truncate text-sm font-medium text-ink" title={current.name}>
              {current.name}
            </p>
            <p className="text-xs text-muted">
              {[current.size ? formatFileSize(current.size) : null, currentNote].filter(Boolean).map((part, index) => (
                <span key={index}>
                  {index > 0 && ' · '}
                  {part}
                </span>
              ))}
            </p>
          </div>
          {!disabled && (
            <div className="flex gap-2">
              <label
                className={cn(buttonClasses('secondary', 'md'), 'min-h-11 cursor-pointer focus-within:ring-2 focus-within:ring-accent/40')}
              >
                <RefreshCw className="size-4" aria-hidden="true" />
                Replace
                {fileInput(`Replace ${current.name}`)}
              </label>
              <Button variant="ghost" className="min-h-11" icon={<Trash2 className="size-4" aria-hidden="true" />} onClick={remove}>
                Remove
              </Button>
            </div>
          )}
        </div>
      ) : (
        <label
          onDragOver={onDragOver}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={cn(
            'flex min-h-11 cursor-pointer flex-col items-center gap-1.5 rounded-lg border border-dashed px-4 py-5 text-center transition-colors',
            'focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/25',
            dragging ? 'border-accent bg-accent-soft/50' : shownError ? 'border-signal bg-card' : 'border-line bg-card hover:border-ink/30',
            disabled && 'cursor-not-allowed opacity-60',
          )}
        >
          <CloudUpload className="size-6 text-muted" aria-hidden="true" />
          <span className="text-sm font-medium text-ink">
            Choose a file <span className="font-normal text-muted">or drag it here</span>
          </span>
          {fileInput(`${label}: choose a file`)}
        </label>
      )}

      {shapeNote && <p className="text-[13px] text-amber">{shapeNote}</p>}
      {hint && (
        <p id={hintId} className="text-[13px] text-muted">
          {hint}
        </p>
      )}
      {shownError && (
        <p id={errorId} role="alert" className="text-[13px] text-signal">
          {shownError}
        </p>
      )}
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
    </div>
  )
}
