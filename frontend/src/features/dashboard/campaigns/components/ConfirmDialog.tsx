import type { ReactNode, RefObject } from 'react'
import { Button, Dialog } from '../../../../components/app'

type ConfirmDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: ReactNode
  description?: ReactNode
  confirmLabel: string
  onConfirm: () => void
  loading?: boolean
  /** Keeps the dialog open but unconfirmable; say why in `children`. */
  confirmDisabled?: boolean
  initialFocus?: RefObject<HTMLElement | null>
  danger?: boolean
  children?: ReactNode
}

export function ConfirmDialog({ open, onOpenChange, title, description, confirmLabel, onConfirm, loading, confirmDisabled, initialFocus, danger, children }: ConfirmDialogProps) {
  return (
    <Dialog
      size="sm"
      open={open}
      onOpenChange={onOpenChange}
      dismissible={!loading}
      title={title}
      description={description}
      initialFocus={initialFocus}
      footer={
        <>
          <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={loading}>
            Go back
          </Button>
          <Button variant={danger ? 'danger' : 'primary'} loading={loading} disabled={confirmDisabled} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      {children}
    </Dialog>
  )
}
