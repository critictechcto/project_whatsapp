import type { Tone } from '../../../../components/app'
import type { Flow, FlowNodeType, FlowSessionSource, FlowSessionStatus, FlowStatus, FlowStepStatus, FlowTrigger } from './api'

/** Labels and badge tones for the flow list and the session log (the editor keeps its own palette). */

export const flowStatusInfo: Record<FlowStatus, { label: string; tone: Tone }> = {
  draft: { label: 'Draft', tone: 'neutral' },
  active: { label: 'Active', tone: 'green' },
  paused: { label: 'Paused', tone: 'amber' },
}

export const flowTriggerLabels: Record<FlowTrigger, string> = {
  keyword: 'Keyword',
  first_inbound: 'First message',
  new_contact: 'New contact',
  manual: 'Started by a rule or a test',
}

/** One line describing what starts the published flow. */
export function triggerSummary(flow: Pick<Flow, 'trigger' | 'keywords' | 'keyword_match'>): string {
  if (!flow.trigger) return 'Not published yet'
  if (flow.trigger !== 'keyword') return flowTriggerLabels[flow.trigger]
  const keywords = flow.keywords ?? []
  if (!keywords.length) return 'Keyword'
  const shown = keywords.slice(0, 4).join(', ')
  const more = keywords.length > 4 ? ` +${keywords.length - 4}` : ''
  return `${flow.keyword_match === 'contains' ? 'Contains ' : 'Keyword: '}${shown}${more}`
}

export const nodeTypeLabels: Record<FlowNodeType, string> = {
  start: 'Start',
  send_message: 'Send message',
  send_buttons: 'Buttons',
  send_list: 'List',
  ask_question: 'Ask a question',
  condition: 'Condition',
  add_tags: 'Add tags',
  remove_tags: 'Remove tags',
  set_contact_field: 'Set contact field',
  assign: 'Assign',
  handover: 'Hand over to team',
  opt_in_request: 'Ask to opt in',
  send_template: 'Send template',
  send_store: 'Send store',
  wait: 'Wait',
  go_to_flow: 'Go to flow',
  end: 'End',
}

export const sessionStatusInfo: Record<FlowSessionStatus, { label: string; tone: Tone }> = {
  active: { label: 'Running', tone: 'blue' },
  waiting_reply: { label: 'Waiting for reply', tone: 'blue' },
  waiting_timer: { label: 'Waiting on timer', tone: 'blue' },
  completed: { label: 'Completed', tone: 'green' },
  handed_over: { label: 'Handed over', tone: 'neutral' },
  expired: { label: 'Expired', tone: 'neutral' },
  replaced: { label: 'Replaced', tone: 'neutral' },
  failed: { label: 'Failed', tone: 'red' },
}

export const stepStatusInfo: Record<FlowStepStatus, { label: string; tone: Tone }> = {
  succeeded: { label: 'Done', tone: 'green' },
  waiting: { label: 'Waiting', tone: 'blue' },
  skipped: { label: 'Skipped', tone: 'neutral' },
  failed: { label: 'Failed', tone: 'red' },
}

export const sessionSourceLabels: Record<FlowSessionSource, string> = {
  trigger: 'Trigger',
  rule: 'Rule',
  test: 'Test',
  flow: 'Another flow',
}
