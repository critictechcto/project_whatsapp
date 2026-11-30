import { ReactFlowProvider } from '@xyflow/react'
import { Workflow } from 'lucide-react'
import { Link, useParams } from 'react-router'
import { errorMessage, isApiError } from '../../../../../api/errors'
import { Button, buttonClasses, EmptyState, PageSpinner } from '../../../../../components/app'
import { useWorkspace } from '../../../../../lib/workspace'
import { Notice } from '../../../campaigns/components/Notice'
import { useFlow } from '../api'
import { FlowEditor } from './FlowEditor'

/**
 * Full-width editor: breaks out of the shell's padded, max-width main column (as the inbox does)
 * and fills the viewport below the top bar.
 */
const fullWidth =
  '-mx-4 -my-6 h-[calc(100dvh-3.5rem-var(--demo-banner-height,0px))] min-h-[32rem] sm:-mx-8 sm:-my-8 ' +
  'lg:ml-[calc((100%-100vw+16rem)/2)] lg:h-[calc(100dvh-var(--demo-banner-height,0px))] lg:w-[calc(100vw-16rem)]'

export function FlowEditorPage() {
  const { id } = useParams()
  const { workspaceId } = useWorkspace()
  const flow = useFlow(workspaceId, id)
  const backTo = `/app/w/${workspaceId}/automations/flows`

  if (flow.isPending) return <PageSpinner label="Loading flow" />

  if (flow.isError) {
    if (isApiError(flow.error) && flow.error.status === 404) {
      return (
        <EmptyState
          icon={<Workflow className="size-5" aria-hidden="true" />}
          title="Flow not found"
          description="It may have been deleted."
          action={
            <Link to={backTo} className={buttonClasses('secondary')}>
              Back to flows
            </Link>
          }
        />
      )
    }
    return (
      <Notice
        tone="error"
        title="Couldn’t load the flow"
        action={
          <Button variant="secondary" size="sm" onClick={() => void flow.refetch()}>
            Try again
          </Button>
        }
      >
        {errorMessage(flow.error)}
      </Notice>
    )
  }

  return (
    <div className={fullWidth}>
      <ReactFlowProvider>
        <FlowEditor key={flow.data.id} flow={flow.data} />
      </ReactFlowProvider>
    </div>
  )
}
