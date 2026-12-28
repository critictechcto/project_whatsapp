import { ArrowLeft, CircleCheckBig, FlaskConical, History, Keyboard, LayoutGrid, Pause, Pencil, Play, Rocket } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { Button, Input, StatusBadge } from '../../../../../components/app'
import { cn } from '../../../../../lib/cn'
import type { Flow } from '../api'
import type { SaveStatus } from './useAutosave'
import { useHeaderUploadsBusy } from '../../../inbox/headerUploads'

export type TopBarActions = {
  onRename: (name: string) => Promise<void>
  onRetrySave: () => void
  onTidy: () => void
  onValidate: () => void
  onPublish: () => void
  onToggleActive: () => void
  onVersions: () => void
  onTest: () => void
  onShortcuts: () => void
}

type TopBarProps = TopBarActions & {
  flow: Flow
  backTo: string
  readOnly: boolean
  saveStatus: SaveStatus
  busy: { validating: boolean; publishing: boolean; toggling: boolean }
}

function SaveIndicator({ status, onRetry }: { status: SaveStatus; onRetry: () => void }) {
  return (
    <span role="status" aria-live="polite" className="flex items-center gap-1.5 text-[12px] text-muted">
      {status === 'saved' && 'Saved'}
      {(status === 'pending' || status === 'saving') && 'Saving…'}
      {status === 'error' && (
        <>
          <span className="text-signal">Couldn’t save</span>
          <span aria-hidden="true">—</span>
          <button type="button" onClick={onRetry} className="touch-target font-medium text-accent-2 underline underline-offset-4">
            retry
          </button>
        </>
      )}
    </span>
  )
}

function NameEditor({ name, readOnly, onRename }: { name: string; readOnly: boolean; onRename: (name: string) => Promise<void> }) {
  const [draft, setDraft] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  if (readOnly) return <h1 className="truncate font-display text-lg font-semibold tracking-tight text-ink">{name}</h1>

  if (draft === null) {
    return (
      <h1 className="min-w-0">
        <button
          type="button"
          onClick={() => setDraft(name)}
          className="group flex min-h-11 max-w-full items-center gap-1.5 rounded-md px-1 text-left font-display text-lg font-semibold tracking-tight text-ink hover:bg-paper-2"
          aria-label={`Rename flow: ${name}`}
        >
          <span className="truncate">{name}</span>
          <Pencil className="size-3.5 shrink-0 text-muted opacity-60 group-hover:opacity-100" aria-hidden="true" />
        </button>
      </h1>
    )
  }

  const commit = async () => {
    const next = draft.trim()
    if (!next || next === name) {
      setDraft(null)
      return
    }
    setSaving(true)
    try {
      await onRename(next)
      setDraft(null)
    } catch {
      // The caller shows the error; keep the field open to try again.
    } finally {
      setSaving(false)
    }
  }

  return (
    <form
      className="min-w-0 flex-1"
      onSubmit={(event) => {
        event.preventDefault()
        void commit()
      }}
    >
      <Input
        aria-label="Flow name"
        value={draft}
        maxLength={120}
        autoFocus
        disabled={saving}
        className="max-w-sm font-display font-semibold"
        onChange={(event) => setDraft(event.target.value)}
        onBlur={() => void commit()}
        onKeyDown={(event) => {
          if (event.key === 'Escape') setDraft(null)
        }}
      />
    </form>
  )
}

function BarButton({ icon, label, className, ...props }: { icon: ReactNode; label: string } & Omit<Parameters<typeof Button>[0], 'icon' | 'children'>) {
  return (
    <Button size="sm" icon={icon} aria-label={label} className={cn('min-h-11 md:min-h-9', className)} {...props}>
      <span className="hidden xl:inline">{label}</span>
    </Button>
  )
}

export function TopBar({ flow, backTo, readOnly, saveStatus, busy, ...actions }: TopBarProps) {
  const uploading = useHeaderUploadsBusy()
  const unpublished = flow.has_unpublished_changes && flow.published_version !== null
  return (
    <header className="flex min-h-14 items-center gap-3 border-b border-line bg-card px-3 py-1.5">
      <Link to={backTo} aria-label="Back to flows" className="touch-target grid size-9 shrink-0 place-items-center rounded-md text-ink-2 hover:bg-paper-2">
        <ArrowLeft className="size-4" aria-hidden="true" />
      </Link>
      <div className="flex min-w-0 flex-1 items-center gap-2.5">
        <NameEditor key={flow.name} name={flow.name} readOnly={readOnly} onRename={actions.onRename} />
        <StatusBadge status={flow.status} />
        {unpublished && <StatusBadge tone="amber">Unpublished changes</StatusBadge>}
        {!readOnly && <SaveIndicator status={saveStatus} onRetry={actions.onRetrySave} />}
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        <Button
          size="sm"
          variant="ghost"
          icon={<Keyboard className="size-4" aria-hidden="true" />}
          aria-label="Keyboard shortcuts"
          title="Keyboard shortcuts (?)"
          onClick={actions.onShortcuts}
          className="min-h-11 md:min-h-9"
        />
        {!readOnly && <BarButton variant="ghost" icon={<LayoutGrid className="size-4" aria-hidden="true" />} label="Tidy up" title="Tidy up (Shift+Alt+T)" onClick={actions.onTidy} />}
        <BarButton variant="ghost" icon={<History className="size-4" aria-hidden="true" />} label="Versions" onClick={actions.onVersions} />
        {!readOnly && (
          <>
            <BarButton variant="ghost" icon={<FlaskConical className="size-4" aria-hidden="true" />} label="Test" onClick={actions.onTest} />
            <BarButton
              variant="secondary"
              icon={<CircleCheckBig className="size-4" aria-hidden="true" />}
              label="Validate"
              loading={busy.validating}
              onClick={actions.onValidate}
            />
            {flow.published_version && (
              <BarButton
                variant="secondary"
                icon={flow.status === 'active' ? <Pause className="size-4" aria-hidden="true" /> : <Play className="size-4" aria-hidden="true" />}
                label={flow.status === 'active' ? 'Pause' : 'Activate'}
                loading={busy.toggling}
                onClick={actions.onToggleActive}
              />
            )}
            <Button
              size="sm"
              icon={<Rocket className="size-4" aria-hidden="true" />}
              loading={busy.publishing}
              disabled={uploading}
              onClick={actions.onPublish}
              className="min-h-11 md:min-h-9"
            >
              Publish
            </Button>
          </>
        )}
      </div>
    </header>
  )
}
