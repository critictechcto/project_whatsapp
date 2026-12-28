import { useEffect, useRef, useState } from 'react'
import type { MessageTemplate } from '../../../../api/types'
import { Button, MediaUploadField } from '../../../../components/app'
import { HEADER_IMAGE_TIP, headerImageShapeNote } from '../../../../components/app/whatsapp/headerImage'
import { toSendError, uploadMedia } from '../api'
import {
  checkHeaderFile,
  forgetHeaderFile,
  headerFileKind,
  headerFileNouns,
  headerFileRule,
  rememberHeaderFile,
  type HeaderFileFormat,
} from '../headerFile'
import { trackHeaderUpload } from '../headerUploads'
import { useHeaderFile } from '../useHeaderFile'

type HeaderFileFieldProps = {
  format: HeaderFileFormat
  /** The uploaded file's id (inbox media), or empty. */
  value: string | null | undefined
  onChange: (id: string | null) => void
  error?: string | null
  disabled?: boolean
  inputId?: string
  onBusyChange?: (busy: boolean) => void
  /**
   * The template's kept review sample (`template.sample_media`). When there is one, a button
   * offers it ("Use the template's picture"); it is only used when the sender chooses it.
   */
  templateSample?: MessageTemplate['sample_media']
}

const SAMPLE_PREFIXES: Record<HeaderFileFormat, string> = { IMAGE: 'image/', VIDEO: 'video/', DOCUMENT: 'application/pdf' }

/**
 * The file sent as a template's header (a picture, video or document). It is uploaded once to the
 * workspace's media (the same upload as the inbox) and sent by WhatsApp media id. While it uploads,
 * `useHeaderUploadsBusy()` is true, so the form's Next, Save or Publish waits for the file's id.
 */
export function HeaderFileField({ format, value, onChange, error, disabled, inputId, onBusyChange, templateSample }: HeaderFileFieldProps) {
  const noun = headerFileNouns[format]
  const rule = headerFileRule(format)
  const known = useHeaderFile(value)
  const [uploading, setUploading] = useState(false)
  const sample = templateSample && templateSample.mime_type.startsWith(SAMPLE_PREFIXES[format]) ? templateSample : null
  const offerSample = Boolean(sample) && value !== sample?.id && !disabled && !uploading
  // Counted once per field, and released when the field goes away mid-upload.
  const busyRef = useRef(false)
  const onBusyChangeRef = useRef(onBusyChange)
  useEffect(() => {
    onBusyChangeRef.current = onBusyChange
  })
  const reportRef = useRef((busy: boolean) => {
    if (busyRef.current === busy) return
    busyRef.current = busy
    setUploading(busy)
    trackHeaderUpload(busy)
    onBusyChangeRef.current?.(busy)
  })
  // Unmounting mid-upload (the parent's cleanups run first) must release both the global count
  // and the parent's own busy flag; later calls are no-ops.
  useEffect(() => {
    const report = reportRef.current
    return () => report(false)
  }, [])

  return (
    <div className="flex flex-col gap-2">
      <MediaUploadField
        label={`Header ${noun}`}
        required
        inputId={inputId}
        kind={headerFileKind(format)}
        accept={rule.mimeTypes.join(',')}
        hint={`Sent at the top of the message. ${rule.label}.${format === 'IMAGE' ? ` ${HEADER_IMAGE_TIP}` : ''}`}
        imageNote={format === 'IMAGE' ? headerImageShapeNote : undefined}
        current={value ? { name: known?.name ?? `Header ${noun}`, size: known?.size, previewUrl: known?.url } : null}
        currentNote={known?.missing ? 'This file is no longer available. Upload it again.' : known?.name ? undefined : 'File already added'}
        error={error}
        disabled={disabled}
        check={(file) => checkHeaderFile(format, file)}
        upload={uploadMedia}
        onUploaded={(asset, file) => {
          if (value && value !== asset.id) forgetHeaderFile(value)
          rememberHeaderFile(asset.id, file)
          onChange(asset.id)
        }}
        onRemove={() => {
          forgetHeaderFile(value)
          onChange(null)
        }}
        describeError={(reason) => toSendError(reason).message}
        onBusyChange={(busy) => reportRef.current(busy)}
      />
      {offerSample && sample && (
        <div>
          <Button
            variant="secondary"
            className="min-h-11"
            onClick={() => {
              if (value) forgetHeaderFile(value)
              onChange(sample.id)
            }}
          >
            Use the template&apos;s {noun}
          </Button>
        </div>
      )}
    </div>
  )
}
