import { FAILURE_GUIDE_SLUG, failureHelpAnchor } from '../../../components/app/whatsapp/failureCodes'
import { helpUrl } from '../../../config/site'
import { formatNumber } from '../../../lib/format'
import type { Role } from '../../../lib/roles'
import type { AlertArea, AlertLevel, WorkspaceAlert } from './api'

/**
 * Plain words for each alert kind: a title, one sentence or two, and ONE action. Copy about Meta
 * stays hedged: UpChatz only knows what Meta reported, and Meta's rules change.
 */

export type AlertAction =
  /** A page of the dashboard, relative to `/app/w/:workspaceId/`. */
  | { label: string; to: string }
  /** A help guide or Meta page, opened in a new tab. */
  | { label: string; href: string }

export type AlertCopy = {
  title: string
  body: string
  /** Null when the member can't act on it: `askAdmin` says who can. */
  action: AlertAction | null
  askAdmin?: string
}

export type AlertCopyContext = {
  /** Connected WhatsApp Business Accounts: the account is named only when there are several. */
  accountCount: number
  can: (role: Role) => boolean
}

export const levelLabels: Record<AlertLevel, string> = {
  urgent: 'Urgent',
  attention: 'Needs attention',
  info: 'Good to know',
}

/** Where the nav marks of an area sit: the nav item with this id. Account alerts have no nav item. */
export const areaNavItem: Partial<Record<AlertArea, string>> = {
  whatsapp: 'whatsapp',
  campaigns: 'campaigns',
  templates: 'templates',
  billing: 'billing',
  store: 'store',
}

const ASK_ADMIN = 'Ask an owner or admin of this workspace to fix it.'

function failureHelp(code: string, label = 'See what to do'): AlertAction {
  return { label, href: helpUrl(FAILURE_GUIDE_SLUG, failureHelpAnchor(code)) }
}

function quoted(name: string) {
  return `“${name}”`
}

function count(value: number, one: string, many: string) {
  return value === 1 ? `1 ${one}` : `${formatNumber(value)} ${many}`
}

export function describeAlert(alert: WorkspaceAlert, context: AlertCopyContext): AlertCopy {
  const name = alert.subject?.name ?? ''
  // "your WhatsApp account", or the account's name when the workspace has more than one.
  const account = context.accountCount > 1 && alert.subject?.type === 'waba' ? `the WhatsApp account ${quoted(name)}` : 'your WhatsApp account'
  const number = alert.subject?.type === 'phone_number' ? name : 'your number'
  const campaign = quoted(name)
  const canAct = context.can(alert.action_role)

  const copy = ((): AlertCopy => {
    switch (alert.kind) {
      case 'meta_payment':
        return {
          title: context.accountCount > 1 ? `Fix payment for ${quoted(name)}` : 'Fix your payment at Meta',
          body: `Meta can't take payment for ${account}. Messages may not send until you fix it.`,
          action: { label: 'Fix payment', href: helpUrl('meta-payment-method') },
        }
      case 'access_lost':
        return {
          title: 'Reconnect WhatsApp',
          body: `Meta no longer accepts UpChatz's access to ${account}, so messages can't be sent. Connect it again.`,
          action: { label: 'Reconnect', to: 'whatsapp' },
        }
      case 'account_restricted':
        return {
          title: 'WhatsApp account restricted',
          body: `Meta has restricted or locked ${account}. Messages may not send. Check its status in WhatsApp Manager.`,
          action: failureHelp(alert.code || '131031'),
        }
      case 'whatsapp_setup_failed':
        return {
          title: 'WhatsApp setup didn’t finish',
          body: `Connecting ${account} stopped with a problem Meta reported. Open the WhatsApp page to see it and try again.`,
          action: { label: 'Open WhatsApp', to: 'whatsapp' },
        }
      case 'number_not_registered':
        return {
          title: 'Number not registered for sending',
          body: `Meta says ${number} isn't registered for sending, so messages from it won't go out.`,
          action: { label: 'Open WhatsApp', to: 'whatsapp' },
        }
      case 'display_name_not_approved':
        return {
          title: 'Display name not approved',
          body: `Meta hasn't approved the display name of ${number}, so it can't send yet.`,
          action: failureHelp('131037'),
        }
      case 'campaign_paused':
        return {
          title: 'Campaign paused',
          body: `${campaign} is paused because of a problem. Nothing more is sent until it is resumed.`,
          action: { label: 'Open campaign', to: `campaigns/${alert.subject?.id ?? ''}` },
        }
      case 'number_limited':
        return {
          title: 'Meta limited sending',
          body: `Meta limited how many messages ${number} can send, for example after many blocks or spam reports.`,
          action: failureHelp('131048'),
        }
      case 'template_category_limit':
        return {
          title: 'Meta limited your messages',
          body: `Meta limited ${account} because some templates seem to be in the wrong category. Meta may lift it after a while.`,
          action: failureHelp('131064'),
        }
      case 'quality_low':
        return {
          title: 'Low quality rating',
          body: `Meta rates ${number} as low quality after customer feedback, such as blocks or reports. Meta may limit sending if it doesn't improve.`,
          action: { label: 'Open WhatsApp', to: 'whatsapp' },
        }
      case 'quality_medium':
        return {
          title: 'Quality rating is medium',
          body: `Meta has seen some negative feedback on ${number}. Review who you message and how often.`,
          action: { label: 'Open WhatsApp', to: 'whatsapp' },
        }
      case 'display_name_declined':
        return {
          title: 'Display name declined',
          body: `Meta declined or expired the display name of ${number}. Customers may not see your business name.`,
          action: { label: 'See how to fix it', href: helpUrl('whatsapp-display-name') },
        }
      case 'campaign_speed_limit':
        return {
          title: 'Meta’s message speed limit',
          body: `While sending ${campaign}, Meta said your number reached its message speed limit (${count(alert.count, 'message', 'messages')}). It can also happen when another app uses the number. Wait, test one message, then resend only to the failed contacts.`,
          action: { label: 'Open campaign', to: `campaigns/${alert.subject?.id ?? ''}` },
        }
      case 'campaign_failures':
        return {
          title: 'Many messages failed',
          body: `${count(alert.count, 'message', 'messages')} of ${campaign} failed. See why on the campaign page.`,
          action: { label: 'See why', to: `campaigns/${alert.subject?.id ?? ''}#failure-reasons` },
        }
      case 'whatsapp_not_connected':
        return {
          title: 'Connect your WhatsApp number',
          body: 'A step to finish: connect a number to send and receive messages.',
          action: { label: 'Connect WhatsApp', to: 'whatsapp' },
        }
    }
  })()

  if (canAct) return copy
  // Agents and viewers: the same facts, and who can fix it. A help guide still explains it.
  return { ...copy, action: 'href' in (copy.action ?? {}) ? copy.action : null, askAdmin: ASK_ADMIN }
}

/** Whether the shell banner may show the alert: urgent ones, and setup steps that need attention. */
export function isBannerAlert(alert: Pick<WorkspaceAlert, 'level' | 'setup'>): boolean {
  return alert.level === 'urgent' || (alert.setup && alert.level === 'attention')
}
