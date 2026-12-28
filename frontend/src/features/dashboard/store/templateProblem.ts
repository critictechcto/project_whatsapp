import type { MessageTemplate } from '../../../api/types'
import { templateSendProblem, templateVariables } from '../../../components/app/whatsapp/template'

/** Body variables each update fills (the backend's `TEMPLATE_PARAM_COUNTS`), keyed like the API. */
export const STORE_TEMPLATE_PARAM_COUNTS: Record<string, number> = {
  confirmed: 4,
  packed: 2,
  shipped: 5,
  delivered: 2,
  cancelled: 3,
  payment_reminder: 4,
  booking_confirmed: 4,
  booking_cancelled: 3,
  booking_reminder: 5,
}

const PICK_ANOTHER = 'Pick another template.'

/**
 * Why the store can't send `template` for an update (`confirmed`, `booking_reminder`…), or null.
 * Mirrors the backend's `store_setup.template_problem`, which checks again on save and shows saved
 * mappings' problems in `notification_template_problems`.
 */
export function storeTemplateProblem(template: Pick<MessageTemplate, 'components' | 'category'>, update: string): string | null {
  const sendProblem = templateSendProblem(template)
  if (sendProblem) return `${sendProblem} ${PICK_ANOTHER}`
  const spec = templateVariables(template)
  const expected = STORE_TEMPLATE_PARAM_COUNTS[update]
  if (expected !== undefined && spec.body.names.length !== expected) {
    return `This update fills ${expected} body variables, but the template has ${spec.body.names.length}. ${PICK_ANOTHER}`
  }
  const part = spec.header.names.length
    ? 'a header variable'
    : spec.buttons.some((button) => button.kind === 'url')
      ? 'a website button with a variable'
      : spec.buttons.some((button) => button.kind === 'copy_code')
        ? 'an offer code button'
        : null
  return part ? `This template has ${part} the store can't fill. ${PICK_ANOTHER}` : null
}
