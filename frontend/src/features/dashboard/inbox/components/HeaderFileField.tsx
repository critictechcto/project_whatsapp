import { MediaUploadField } from '../../../../components/app'
import { toSendError, uploadMedia } from '../api'
import { checkHeaderFile, headerFileKind, headerFileNouns, headerFileRule, rememberHeaderFile, uploadedHeaderFile, type HeaderFileFormat } from '../headerFile'

type HeaderFileFieldProps = {
  format: HeaderFileFormat
  /** The uploaded file's id (inbox media), or empty. */
  value: string | null | undefined
  onChange: (id: string | null) => void
  error?: string | null
  disabled?: boolean
  inputId?: string
  onBusyChange?: (busy: boolean) => void
}

/**
 * The file sent as a template's header (a picture, video or document). It is uploaded once to the
 * workspace's media (the same upload as the inbox) and sent by WhatsApp media id.
 */
export function HeaderFileField({ format, value, onChange, error, disabled, inputId, onBusyChange }: HeaderFileFieldProps) {
  const noun = headerFileNouns[format]
  const rule = headerFileRule(format)
  const known = uploadedHeaderFile(value)
  return (
    <MediaUploadField
      label={`Header ${noun}`}
      required
      inputId={inputId}
      kind={headerFileKind(format)}
      accept={rule.mimeTypes.join(',')}
      hint={`Sent at the top of the message. ${rule.label}.`}
      current={value ? { name: known?.name ?? `Header ${noun}`, size: known?.size, previewUrl: known?.url } : null}
      currentNote={known ? undefined : 'File already added'}
      error={error}
      disabled={disabled}
      check={(file) => checkHeaderFile(format, file)}
      upload={uploadMedia}
      onUploaded={(asset, file) => {
        rememberHeaderFile(asset.id, file)
        onChange(asset.id)
      }}
      onRemove={() => onChange(null)}
      describeError={(reason) => toSendError(reason).message}
      onBusyChange={onBusyChange}
    />
  )
}
