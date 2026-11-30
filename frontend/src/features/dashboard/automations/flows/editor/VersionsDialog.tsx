import { useState } from 'react'
import { Button, Dialog, Spinner } from '../../../../../components/app'
import { errorMessage } from '../../../../../api/errors'
import { formatDateTime } from '../../../../../lib/datetime'
import { useWorkspace } from '../../../../../lib/workspace'
import { ConfirmDialog } from '../../../campaigns/components/ConfirmDialog'
import { Notice } from '../../../campaigns/components/Notice'
import { useFlowVersions, type Flow, type FlowVersion } from '../api'

type VersionsDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  flow: Flow
  readOnly: boolean
  /** Restores a version into the draft; resolves when done. */
  onRestore: (version: FlowVersion) => Promise<void>
}

export function VersionsDialog({ open, onOpenChange, flow, readOnly, onRestore }: VersionsDialogProps) {
  const { workspaceId, timeZone } = useWorkspace()
  const versions = useFlowVersions(workspaceId, flow.id, open)
  const [pending, setPending] = useState<FlowVersion | null>(null)
  const [restoring, setRestoring] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const confirm = async () => {
    if (!pending) return
    setRestoring(true)
    setError(null)
    try {
      await onRestore(pending)
      setPending(null)
      onOpenChange(false)
    } catch (caught) {
      setError(errorMessage(caught, 'Couldn’t restore this version. Please try again.'))
      setPending(null)
    } finally {
      setRestoring(false)
    }
  }

  return (
    <>
      <Dialog
        open={open && !pending}
        onOpenChange={onOpenChange}
        title="Published versions"
        description="Each publish saves a version. Restoring copies it into the draft; publish again to make it live."
        size="md"
      >
        {error && (
          <Notice tone="error" className="mb-3">
            {error}
          </Notice>
        )}
        {versions.isPending ? (
          <div className="grid place-items-center py-8">
            <Spinner label="Loading versions" />
          </div>
        ) : versions.isError ? (
          <Notice tone="error">{errorMessage(versions.error, 'Couldn’t load versions.')}</Notice>
        ) : !versions.data.length ? (
          <p className="py-4 text-sm text-muted">Nothing published yet. Publish the flow to save its first version.</p>
        ) : (
          <ul className="divide-y divide-line-2" aria-label="Versions">
            {versions.data.map((version) => {
              const live = flow.published_version?.id === version.id
              return (
                <li key={version.id} className="flex items-center justify-between gap-3 py-2.5">
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-ink">
                      Version {version.number}
                      {live && <span className="ml-2 rounded-full bg-accent-soft px-2 py-0.5 text-[12px] font-normal text-accent-2">Published</span>}
                    </p>
                    <p className="truncate text-[13px] text-muted">
                      {formatDateTime(version.published_at, timeZone)}
                      {version.published_by && ` · ${version.published_by.full_name || version.published_by.email}`}
                    </p>
                  </div>
                  {!readOnly && (
                    <Button variant="secondary" size="sm" onClick={() => setPending(version)} aria-label={`Restore version ${version.number}`}>
                      Restore
                    </Button>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </Dialog>
      <ConfirmDialog
        open={Boolean(pending)}
        onOpenChange={(next) => {
          if (!next && !restoring) setPending(null)
        }}
        title={`Restore version ${pending?.number ?? ''}?`}
        description="Your current draft is replaced by this version. The live flow doesn't change until you publish."
        confirmLabel="Restore"
        loading={restoring}
        onConfirm={() => void confirm()}
      />
    </>
  )
}
