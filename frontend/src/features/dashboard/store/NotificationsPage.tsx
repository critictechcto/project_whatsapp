import { useMutation, useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { useState, type Dispatch, type SetStateAction } from 'react'
import { api, unwrap } from '../../../api/client'
import { errorMessage, isApiError } from '../../../api/errors'
import type { Schemas } from '../../../api/types'
import { Button, PageSpinner, TemplatePicker, templateKeys, useToast } from '../../../components/app'
import { useWorkspace } from '../../../lib/workspace'
import { useTemplate } from '../campaigns/wizard/queries'
import { HeaderFileField } from '../inbox/components/HeaderFileField'
import { headerFileFormat } from '../inbox/headerFile'
import { Notice } from '../settings/ui/Notice'
import { SectionCard } from '../settings/ui/SectionCard'
import {
  fetchStoreSettings,
  patchStoreSettings,
  storeQueryKeys,
  useStoreSettings,
  type BookingTemplateField,
  type NotificationKey,
  type StoreSettings,
  type StoreSettingsPatch,
} from './api'
import { StoreFrame } from './components/StoreNav'
import { storeTemplateProblem } from './templateProblem'

type RowKey = NotificationKey | BookingTemplateField
type TemplateMap = Record<RowKey, string | null>
type Row = { key: RowKey; label: string; description: string }

const orderRows: { key: NotificationKey; label: string; description: string }[] = [
  { key: 'confirmed', label: 'Order confirmed', description: 'After checkout, with the total and how the buyer is paying.' },
  { key: 'packed', label: 'Packed', description: 'When you mark the order packed.' },
  { key: 'shipped', label: 'Shipped', description: 'With the courier, AWB number and tracking link.' },
  { key: 'delivered', label: 'Delivered', description: 'When you mark the order delivered.' },
  { key: 'cancelled', label: 'Cancelled', description: 'With the reason for cancelling.' },
  { key: 'payment_reminder', label: 'Payment reminder', description: 'With the payment link, if the buyer hasn’t paid after 15 minutes. Left empty, the default upc_payment_reminder template is used once Meta approves it (it’s created in your account automatically).' },
]

/** Bookings keep their template ids as top-level store settings, not in `notification_templates`. */
const bookingRows: { key: BookingTemplateField; label: string; description: string }[] = [
  { key: 'booking_confirmed_template_id', label: 'Booking confirmed', description: 'When you confirm a booking or change its time, with the appointment time.' },
  { key: 'booking_cancelled_template_id', label: 'Booking cancelled', description: 'When a booking is cancelled.' },
  { key: 'booking_reminder_template_id', label: 'Booking reminder', description: 'Before the appointment, as set under Bookings in Store settings.' },
]

const allRows: Row[] = [...orderRows, ...bookingRows]

function toMap(settings: StoreSettings): TemplateMap {
  const templates = settings.notification_templates ?? {}
  return {
    ...(Object.fromEntries(orderRows.map(({ key }) => [key, templates[key] ?? null])) as Record<NotificationKey, string | null>),
    ...(Object.fromEntries(bookingRows.map(({ key }) => [key, settings[key] ?? null])) as Record<BookingTemplateField, string | null>),
  }
}

/** The API's key for a row: order keys as they are, booking fields without `_template_id`. */
function apiKey(key: RowKey): string {
  return key.replace(/_template_id$/, '')
}

/** Uploaded header files (inbox media ids) for rows whose template has a picture, video or document header. */
function toFiles(settings: StoreSettings): TemplateMap {
  const files = settings.notification_header_media ?? {}
  return Object.fromEntries(allRows.map(({ key }) => [key, files[apiKey(key)] ?? null])) as TemplateMap
}

export function NotificationsPage() {
  const { workspaceId } = useWorkspace()
  const settings = useStoreSettings(workspaceId)

  return (
    <StoreFrame description="The WhatsApp updates buyers get as their order or booking moves along.">
      <Notice title="When a template is used">
        Inside the buyer's 24-hour window, updates go as a normal WhatsApp message. Outside it, WhatsApp only allows approved templates, so we
        send the template you pick here; without one, that update isn't sent. Under Meta's current pricing, templates may be charged to your
        WhatsApp Business Account.
      </Notice>
      {settings.isPending ? (
        <PageSpinner />
      ) : settings.isError ? (
        <Notice tone="danger" role="alert" title="Couldn't load store settings">
          {errorMessage(settings.error)}
        </Notice>
      ) : (
        <TemplatesEditor settings={settings.data} />
      )}
    </StoreFrame>
  )
}

function TemplatesEditor({ settings }: { settings: StoreSettings }) {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const [templates, setTemplates] = useState<TemplateMap>(() => toMap(settings))
  const [files, setFiles] = useState<TemplateMap>(() => toFiles(settings))
  const savedFiles = toFiles(settings)
  const [starterResult, setStarterResult] = useState<Schemas['StarterTemplatesResult'] | null>(null)
  const saved = toMap(settings)

  const starter = useMutation({
    mutationFn: () => unwrap(api.POST('/api/v1/store/starter-templates/')),
    onSuccess: async (result) => {
      setStarterResult(result)
      void queryClient.invalidateQueries({ queryKey: storeQueryKeys.checklist(workspaceId) })
      void queryClient.invalidateQueries({ queryKey: templateKeys.all(workspaceId) })
      // The API maps new templates onto empty rows; keep the seller's unsaved picks for the others.
      const fresh = await queryClient.fetchQuery({
        queryKey: storeQueryKeys.settings(workspaceId),
        queryFn: ({ signal }) => fetchStoreSettings(signal),
        staleTime: 0,
      })
      const mapped = toMap(fresh)
      setTemplates((current) => Object.fromEntries(allRows.map(({ key }) => [key, current[key] ?? mapped[key]])) as TemplateMap)
    },
  })

  return (
    <div className="flex flex-col gap-6">
      <SectionCard
        id="starter-templates"
        title="Starter templates"
        description="Creates ready-made order and booking templates (Utility, English) in your WhatsApp Business Account and fills in empty rows below. Meta reviews new templates before they can be sent."
        actions={
          <Button variant="secondary" loading={starter.isPending} onClick={() => starter.mutate()}>
            Create starter templates
          </Button>
        }
      >
        {starter.isError ? (
          <Notice tone="danger" role="alert">
            {errorMessage(starter.error)}
          </Notice>
        ) : starterResult ? (
          <div role="status" className="grid gap-4 text-sm sm:grid-cols-2">
            <div>
              <p className="font-medium text-ink">Created</p>
              {starterResult.created.length ? (
                <ul aria-label="Created templates" className="mt-1 flex flex-col gap-0.5 font-mono text-[12.5px] text-ink">
                  {starterResult.created.map((name) => (
                    <li key={name}>{name}</li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1 text-muted">Nothing new; you already have them all.</p>
              )}
            </div>
            <div>
              <p className="font-medium text-ink">Already in your account</p>
              {starterResult.existing.length ? (
                <ul aria-label="Existing templates" className="mt-1 flex flex-col gap-0.5 font-mono text-[12.5px] text-muted">
                  {starterResult.existing.map((name) => (
                    <li key={name}>{name}</li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1 text-muted">None.</p>
              )}
            </div>
          </div>
        ) : (
          <p className="text-[13px] text-muted">
            Templates in review show up in the pickers below once Meta approves them. You can also pick any approved Utility template of your
            own.
          </p>
        )}
      </SectionCard>

      <TemplateRowsCard
        id="order-templates"
        title="Order update templates"
        description="Approved Utility templates used outside the 24-hour window."
        saveLabel="Save templates"
        successMessage="Notification templates saved"
        rows={orderRows}
        templates={templates}
        saved={saved}
        setTemplates={setTemplates}
        files={files}
        savedFiles={savedFiles}
        setFiles={setFiles}
        problems={settings.notification_template_problems ?? {}}
        toPatch={(map) => ({
          notification_templates: Object.fromEntries(orderRows.map(({ key }) => [key, map[key]])) as Record<NotificationKey, string | null>,
        })}
      />

      <TemplateRowsCard
        id="booking-templates"
        title="Booking update templates"
        description="For services. Approved Utility templates used outside the 24-hour window."
        saveLabel="Save booking templates"
        successMessage="Booking templates saved"
        rows={bookingRows}
        templates={templates}
        saved={saved}
        setTemplates={setTemplates}
        files={files}
        savedFiles={savedFiles}
        setFiles={setFiles}
        problems={settings.notification_template_problems ?? {}}
        toPatch={(map) => Object.fromEntries(bookingRows.map(({ key }) => [key, map[key]])) as StoreSettingsPatch}
      />
    </div>
  )
}

type TemplateRowsCardProps = {
  id: string
  title: string
  description: string
  saveLabel: string
  successMessage: string
  rows: readonly Row[]
  templates: TemplateMap
  saved: TemplateMap
  setTemplates: Dispatch<SetStateAction<TemplateMap>>
  files: TemplateMap
  savedFiles: TemplateMap
  setFiles: Dispatch<SetStateAction<TemplateMap>>
  /** Saved mappings the store can't send, keyed like the API (`booking_reminder`…), with what to do. */
  problems: Record<string, string>
  toPatch: (map: TemplateMap) => StoreSettingsPatch
}

/** One card of template pickers with its own save, so saving orders never sends unsaved booking picks. */
function TemplateRowsCard({
  id,
  title,
  description,
  saveLabel,
  successMessage,
  rows,
  templates,
  saved,
  setTemplates,
  files,
  savedFiles,
  setFiles,
  problems,
  toPatch,
}: TemplateRowsCardProps) {
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [uploading, setUploading] = useState(0)
  const dirty = rows.some(({ key }) => templates[key] !== saved[key] || files[key] !== savedFiles[key])

  const save = useMutation({
    mutationFn: () =>
      patchStoreSettings({
        ...toPatch(templates),
        notification_header_media: Object.fromEntries(rows.map(({ key }) => [apiKey(key), files[key]])),
      }),
    onSuccess: (next) => {
      queryClient.setQueryData(storeQueryKeys.settings(workspaceId), next)
      void queryClient.invalidateQueries({ queryKey: storeQueryKeys.checklist(workspaceId) })
      const mapped = toMap(next)
      setTemplates((current) => ({ ...current, ...Object.fromEntries(rows.map(({ key }) => [key, mapped[key]])) }))
      const mappedFiles = toFiles(next)
      setFiles((current) => ({ ...current, ...Object.fromEntries(rows.map(({ key }) => [key, mappedFiles[key]])) }))
      toast({ title: successMessage, tone: 'success' })
    },
  })

  const discard = () => {
    setTemplates((current) => ({ ...current, ...Object.fromEntries(rows.map(({ key }) => [key, saved[key]])) }))
    setFiles((current) => ({ ...current, ...Object.fromEntries(rows.map(({ key }) => [key, savedFiles[key]])) }))
  }
  const fileErrors = isApiError(save.error, 'invalid') ? save.error.fieldErrors : {}

  return (
    <SectionCard
      id={id}
      title={title}
      description={description}
      footer={
        <>
          {save.isError && (
            <p role="alert" className="mr-auto text-[13px] text-signal">
              {errorMessage(save.error)}
            </p>
          )}
          <Button variant="secondary" disabled={!dirty || save.isPending} onClick={discard}>
            Discard
          </Button>
          <Button disabled={!dirty || uploading > 0} loading={save.isPending} onClick={() => save.mutate()}>
            {saveLabel}
          </Button>
        </>
      }
    >
      <ul className="-mx-5 -my-4 divide-y divide-line-2">
        {rows.map(({ key, label, description: rowDescription }) => (
          <li key={key} className="grid gap-3 px-5 py-4 md:grid-cols-[minmax(0,14rem)_minmax(0,1fr)]">
            <div>
              <p className="font-medium text-ink">{label}</p>
              <p className="text-[13px] text-muted">{rowDescription}</p>
            </div>
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <TemplatePicker
                  aria-label={`Template for ${label}`}
                  category="UTILITY"
                  showPreview={false}
                  value={templates[key]}
                  problemFor={(template) => storeTemplateProblem(template, apiKey(key))}
                  showSelectedProblem={false}
                  onChange={(template) => {
                    setTemplates((current) => ({ ...current, [key]: template?.id ?? null }))
                    setFiles((current) => ({ ...current, [key]: null }))
                  }}
                />
                {templates[key] && templates[key] === saved[key] && problems[apiKey(key)] && (
                  <p role="alert" className="mt-2 rounded-md border border-signal/30 bg-signal-soft px-3 py-2 text-[13px] text-ink">
                    {`This update can't be sent. ${problems[apiKey(key)]}`}
                  </p>
                )}
                <RowHeaderFile
                  templateId={templates[key]}
                  label={label}
                  value={files[key]}
                  onChange={(fileId) => setFiles((current) => ({ ...current, [key]: fileId }))}
                  error={fileErrors[`notification_header_media.${apiKey(key)}`]}
                  onBusyChange={(busy) => setUploading((count) => Math.max(0, count + (busy ? 1 : -1)))}
                />
              </div>
              {templates[key] && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="mt-1"
                  aria-label={`Clear template for ${label}`}
                  icon={<X className="size-4" aria-hidden="true" />}
                  onClick={() => {
                    setTemplates((current) => ({ ...current, [key]: null }))
                    setFiles((current) => ({ ...current, [key]: null }))
                  }}
                />
              )}
            </div>
          </li>
        ))}
      </ul>
    </SectionCard>
  )
}

type RowHeaderFileProps = {
  templateId: string | null
  label: string
  value: string | null
  onChange: (id: string | null) => void
  error?: string
  onBusyChange: (busy: boolean) => void
}

/** For a template with a picture, video or document header: the file sent with every update. */
function RowHeaderFile({ templateId, label, value, onChange, error, onBusyChange }: RowHeaderFileProps) {
  const { workspaceId } = useWorkspace()
  const template = useTemplate(workspaceId, templateId ?? undefined)
  const format = headerFileFormat(template.data)
  if (!templateId || !format) return null
  return (
    <div className="mt-3" aria-label={`Header file for ${label}`} role="group">
      <HeaderFileField
        format={format}
        value={value}
        onChange={onChange}
        error={error}
        onBusyChange={onBusyChange}
        templateSample={template.data?.sample_media}
      />
    </div>
  )
}
