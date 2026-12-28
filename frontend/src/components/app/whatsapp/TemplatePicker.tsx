import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '../../../api/client'
import { useCursorQuery } from '../../../api/pagination'
import type { MessageTemplate, TemplateCategory, TemplateStatus } from '../../../api/types'
import { useWorkspace } from '../../../lib/workspace'
import { Combobox } from '../Combobox'
import { StatusBadge } from '../StatusBadge'
import { templatePreview, templateSendProblem, type HeaderFilePreview, type PreviewMessage } from './template'
import { templateKeys } from './templateKeys'
import { WhatsAppMessagePreview } from './WhatsAppMessagePreview'

const categoryLabels: Record<TemplateCategory, string> = {
  MARKETING: 'Marketing',
  UTILITY: 'Utility',
  AUTHENTICATION: 'Authentication',
}

type TemplatePickerProps = {
  value: string | null
  onChange: (template: MessageTemplate | null) => void
  /** Default `APPROVED`: only approved templates can be sent. */
  status?: TemplateStatus
  category?: TemplateCategory
  showPreview?: boolean
  /** The file chosen for a picture, video or document header, shown in the preview. */
  headerPreview?: HeaderFilePreview
  disabled?: boolean
  /**
   * Extra reason a template can't be used here (e.g. the store can't fill it); templates UpChatz
   * can't send at all are always disabled with their reason.
   */
  problemFor?: (template: MessageTemplate) => string | null
  /** Default true: say under the picker why the chosen template can't be used. Off where the page says it itself. */
  showSelectedProblem?: boolean
  id?: string
  'aria-describedby'?: string
  'aria-invalid'?: boolean
  'aria-label'?: string
}

function withHeaderPreview(message: PreviewMessage, header: HeaderFilePreview | undefined): PreviewMessage {
  return message.header && header ? { ...message, header: { ...message.header, ...header } } : message
}

/** Searchable list of the workspace's templates with a preview of the selection. */
export function TemplatePicker({
  value,
  onChange,
  status = 'APPROVED',
  category,
  showPreview = true,
  headerPreview,
  disabled,
  problemFor,
  showSelectedProblem = true,
  ...aria
}: TemplatePickerProps) {
  const { workspaceId } = useWorkspace()
  const [search, setSearch] = useState('')

  const list = useCursorQuery<MessageTemplate>({
    queryKey: templateKeys.list(workspaceId, { status, category, search, page_size: 100 }),
    queryFn: ({ cursor, signal }) =>
      unwrap(
        api.GET('/api/v1/templates/', {
          params: { query: { status, category, search: search || undefined, cursor, page_size: 100 } },
          signal,
        }),
      ),
  })

  // The selected template may not be in the current search results.
  const selected = useQuery({
    queryKey: templateKeys.detail(workspaceId, value ?? ''),
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/templates/{id}/', { params: { path: { id: value ?? '' } }, signal })),
    enabled: Boolean(value) && !list.items.some((template) => template.id === value),
  })

  const selectedTemplate = list.items.find((template) => template.id === value) ?? (value ? selected.data : undefined)

  const options = useMemo(
    () =>
      list.items.map((template) => {
        const problem = templateSendProblem(template) ?? problemFor?.(template) ?? null
        return {
          value: template.id,
          label: template.name,
          description: problem ?? `${categoryLabels[template.category]} · ${template.language}`,
          disabled: Boolean(problem),
        }
      }),
    [list.items, problemFor],
  )
  const sendProblem = selectedTemplate ? templateSendProblem(selectedTemplate) : null
  const selectedProblem = sendProblem ? `${sendProblem} Choose another template.` : selectedTemplate ? (problemFor?.(selectedTemplate) ?? null) : null

  return (
    <div className="flex flex-col gap-3">
      <Combobox
        {...aria}
        options={options}
        value={value}
        onChange={(id) => onChange(list.items.find((template) => template.id === id) ?? null)}
        onSearchChange={setSearch}
        filter={false}
        loading={list.isFetching}
        disabled={disabled}
        placeholder="Search templates"
        emptyText={status === 'APPROVED' ? 'No approved templates found' : 'No templates found'}
        selectedLabels={selectedTemplate ? { [selectedTemplate.id]: selectedTemplate.name } : undefined}
      />
      {showSelectedProblem && selectedProblem && (
        <p role="alert" className="rounded-md border border-amber/30 bg-amber-soft px-3 py-2 text-sm text-ink">
          {selectedProblem}
        </p>
      )}
      {showPreview && selectedTemplate && (
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-muted">
            <span className="font-mono text-ink">{selectedTemplate.name}</span>
            <span>{categoryLabels[selectedTemplate.category]}</span>
            <span>{selectedTemplate.language}</span>
            <StatusBadge status={selectedTemplate.status} />
          </div>
          <WhatsAppMessagePreview message={withHeaderPreview(templatePreview(selectedTemplate), headerPreview)} />
        </div>
      )}
    </div>
  )
}
