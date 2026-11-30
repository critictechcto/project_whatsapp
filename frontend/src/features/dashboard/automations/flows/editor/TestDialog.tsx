import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { Button, buttonClasses, Combobox, Dialog, Field } from '../../../../../components/app'
import { errorMessage, isApiError } from '../../../../../api/errors'
import { useWorkspace } from '../../../../../lib/workspace'
import { Notice } from '../../../campaigns/components/Notice'
import { useDebouncedJson } from '../../../campaigns/useAudiencePreview'
import { useContactOptions } from '../../../campaigns/wizard/queries'
import { flowRequests, type Flow } from '../api'

type TestDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  flow: Flow
}

function testError(error: unknown): string {
  if (isApiError(error, 'flow_not_active')) return 'Publish the flow first. Tests run the published version.'
  if (isApiError(error, 'no_conversation')) return 'This contact has no chat on your number yet. Pick someone who has messaged you.'
  return errorMessage(error, 'Couldn’t start the test. Please try again.')
}

export function TestDialog({ open, onOpenChange, flow }: TestDialogProps) {
  const { workspaceId } = useWorkspace()
  const [search, setSearch] = useState('')
  const [contactId, setContactId] = useState<string | null>(null)
  const [labels, setLabels] = useState<Record<string, string>>({})
  const contacts = useContactOptions(workspaceId, useDebouncedJson(search, 250))
  const test = useMutation({ mutationFn: (id: string) => flowRequests.test(flow.id, id) })

  const options = (contacts.data ?? []).map((contact) => ({ value: contact.id, label: contact.name || contact.phone_e164, description: contact.phone_e164 }))
  const close = (next: boolean) => {
    onOpenChange(next)
    if (!next) {
      test.reset()
      setContactId(null)
      setSearch('')
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title="Test this flow"
      description="Starts the published flow for one contact, as if it was triggered. Messages are really sent."
      size="md"
      footer={
        test.isSuccess ? (
          <Button variant="secondary" onClick={() => close(false)}>
            Done
          </Button>
        ) : (
          <>
            <Button variant="secondary" onClick={() => close(false)} disabled={test.isPending}>
              Cancel
            </Button>
            <Button loading={test.isPending} disabled={!contactId} onClick={() => contactId && test.mutate(contactId)}>
              Start test
            </Button>
          </>
        )
      }
    >
      <div className="flex flex-col gap-4">
        {flow.status !== 'active' && !test.isSuccess && (
          <Notice tone="warning">The flow isn't active. Publish or activate it before testing.</Notice>
        )}
        {flow.has_unpublished_changes && flow.status === 'active' && !test.isSuccess && (
          <Notice>The test runs the published version, not your unpublished changes.</Notice>
        )}
        {test.isSuccess ? (
          <Notice
            title="Test started"
            action={
              <Link to={`/app/w/${workspaceId}/automations/flows/${flow.id}/sessions`} className={buttonClasses('secondary', 'sm')}>
                Open the session log
              </Link>
            }
          >
            The flow is running for {contactId ? (labels[contactId] ?? 'the contact') : 'the contact'}. Follow each step in the session log.
          </Notice>
        ) : (
          <Field label="Contact" required>
            <Combobox
              options={options}
              value={contactId}
              onChange={(value) => {
                setContactId(value)
                const option = options.find((item) => item.value === value)
                if (value && option) setLabels((current) => ({ ...current, [value]: option.label }))
              }}
              onSearchChange={setSearch}
              filter={false}
              loading={contacts.isFetching}
              selectedLabels={labels}
              placeholder="Search by name or phone"
              emptyText="No contacts found"
            />
          </Field>
        )}
        {test.isError && <Notice tone="error">{testError(test.error)}</Notice>}
      </div>
    </Dialog>
  )
}
