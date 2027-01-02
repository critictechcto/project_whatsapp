import { FAILURE_GUIDE_SLUG, failureCodeInfo, failureHelpAnchor, isUpchatzCode } from '../../../components/app/whatsapp/failureCodes'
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
  /** A second page for owners and admins only (the alerts list shows it next to `action`). */
  adminAction?: AlertAction
}

export type AlertCopyContext = {
  /** Connected WhatsApp Business Accounts: the account is named only when there are several. */
  accountCount: number
  can: (role: Role) => boolean
  /** The member's email, for the "confirm your email" step. */
  email?: string
  /** The workspace time zone, for dates such as a trial's end. */
  timeZone?: string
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
  catalog: 'catalog',
  orders: 'orders',
}

/** Alerts that stop everything until they are fixed: the banner offers no "hide" for them. */
export const unhideableKinds: ReadonlySet<WorkspaceAlert['kind']> = new Set(['trial_not_started', 'plan_ended'])

const ASK_ADMIN = 'Ask an owner or admin of this workspace to fix it.'

function failureHelp(code: string, label = 'See what to do'): AlertAction {
  return { label, href: helpUrl(FAILURE_GUIDE_SLUG, failureHelpAnchor(code)) }
}

function quoted(name: string) {
  return `“${name}”`
}

function day(iso: string | null, timeZone?: string) {
  if (!iso) return 'soon'
  return `on ${new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone })}`
}

/**
 * Why a campaign was paused, in the shared failure list's words: "there is a problem with your
 * payment method at Meta (131042)", UpChatz's own codes without a number. "" when no code is stored.
 */
export function pauseReason(code: string): string {
  if (!code) return ''
  const entry = failureCodeInfo(code)
  if (!entry) return /^\d+$/.test(code) ? `Meta returned error ${code}` : ''
  return isUpchatzCode(code) ? entry.reason : `${entry.reason} (${code})`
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
      case 'campaign_paused': {
        const reason = pauseReason(alert.code)
        return {
          title: 'Campaign paused',
          body: reason
            ? `${campaign} is paused: ${reason}. Nothing more is sent until it is resumed.`
            : `${campaign} is paused because of a problem. Nothing more is sent until it is resumed.`,
          action: { label: 'Open campaign', to: `campaigns/${alert.subject?.id ?? ''}` },
        }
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
      case 'plan_ended':
        return {
          title: canAct
            ? 'Your plan has ended: nothing can be sent until you choose a plan.'
            : 'Your plan has ended: nothing can be sent until a plan is chosen.',
          body: 'Your chats, contacts and history stay here.',
          action: { label: 'See plans', to: 'billing/plans' },
        }
      case 'trial_not_started':
        return {
          title: 'Start your trial',
          body: 'A step to finish: nothing can be sent until the trial or a plan is paid.',
          action: { label: 'See plans', to: 'billing/plans' },
        }
      case 'email_not_verified':
        return {
          title: 'Confirm your email',
          body: context.email ? `A step to finish: we sent a link to ${context.email}.` : 'A step to finish: open the link we emailed you.',
          action: null,
        }
      case 'autopay_failed':
        return {
          title: 'Auto-pay hasn’t gone through yet',
          body: `The payment isn't confirmed yet. Check your card or UPI mandate if it doesn't go through; your plan stays active until ${day(alert.since, context.timeZone).replace(/^on /, '')}.`,
          action: { label: 'Open billing', to: 'billing' },
        }
      case 'trial_ending':
        return {
          title: 'Your trial ends soon',
          body: `The trial ends ${day(alert.since, context.timeZone)}. Choose a plan to keep sending.`,
          action: { label: 'See plans', to: 'billing/plans' },
        }
      case 'plan_ending':
        return {
          title: 'Your plan ends soon',
          body: `The plan ends ${day(alert.since, context.timeZone)} and doesn't renew by itself. Renew it to keep sending.`,
          action: { label: 'Open billing', to: 'billing' },
        }
      case 'template_paused':
        return {
          title: 'Template paused by Meta',
          body: `Meta paused the template ${quoted(name)} for low quality, and ${count(alert.count, 'campaign or automation still sends', 'campaigns or automations still send')} it. They can't send it until Meta allows it again.`,
          action: { label: 'Open template', to: `templates/${alert.subject?.id ?? ''}` },
        }
      case 'template_disabled':
        return {
          title: 'Template turned off by Meta',
          body: `Meta turned off the template ${quoted(name)}, and ${count(alert.count, 'campaign or automation still sends', 'campaigns or automations still send')} it. Switch them to another template.`,
          action: { label: 'Open template', to: `templates/${alert.subject?.id ?? ''}` },
        }
      case 'template_rejected':
        return {
          title: 'Template rejected',
          body: `Meta rejected the template ${quoted(name)}. Open it to see why and edit it.`,
          action: { label: 'Open template', to: `templates/${alert.subject?.id ?? ''}` },
        }
      case 'store_payment_invalid':
        return {
          title: 'Store payments need new keys',
          body: "Your payment gateway rejected the store's API keys, so buyers can't pay online. Check the keys in store payments.",
          action: { label: 'Open payments', to: 'store/payments' },
        }
      case 'catalog_problem':
        return {
          title: 'Catalog connection problem',
          body:
            alert.code === 'permissions_missing'
              ? `UpChatz no longer has Meta's permission to manage the catalog ${quoted(name)}. Connect it again.`
              : `Meta reported a problem with the catalog ${quoted(name)}, so products may not sync.`,
          action: { label: 'Open catalog', to: 'catalog/whatsapp' },
        }
      case 'order_alert_unsent': {
        const alertCount = count(alert.count, 'order alert', 'order alerts')
        // `network_unknown`: Meta gave no clear answer, so the alert may have been delivered.
        const unsure = alert.code === 'network_unknown'
        const one = alert.count === 1
        return {
          title: unsure
            ? `${one ? 'An order alert' : 'Order alerts'} may not have reached you`
            : `${one ? 'Order alert' : 'Order alerts'} not sent`,
          body: unsure
            ? `${alertCount} may not have reached your WhatsApp. Check Orders.`
            : `${alertCount} ${one ? "wasn't" : "weren't"} sent to your WhatsApp. Check Orders.`,
          action: { label: 'Check orders', to: 'orders' },
          // Alerts that keep failing are fixed on the numbers that get them (Store > Alerts, admins).
          ...(context.can('admin') ? { adminAction: { label: 'Check alert numbers', to: 'store/alerts' } } : {}),
        }
      }
      case 'whatsapp_not_connected':
        return {
          title: 'Connect your WhatsApp number',
          body: 'A step to finish: connect a number to send and receive messages.',
          action: { label: 'Connect WhatsApp', to: 'whatsapp' },
        }
    }
  })()
  // Campaigns this account or number problem paused, folded into its alert (names in the list).
  const paused = alert.campaigns.length
  if (paused) {
    copy.body = `${copy.body} UpChatz paused ${count(paused, 'campaign', 'campaigns')} because of this: resume ${paused === 1 ? 'it' : 'them'} once it's fixed.`
  }

  if (canAct) return copy
  // Members who can't act: the same facts, and who can fix it. A help guide still explains it.
  const askAdmin =
    alert.kind === 'trial_not_started'
      ? 'Ask the workspace owner to start the trial.'
      : alert.kind === 'plan_ended'
        ? 'Ask the workspace owner to choose a plan.'
        : alert.action_role === 'owner'
        ? 'Ask the workspace owner to fix it.'
        : ASK_ADMIN
  return { ...copy, action: 'href' in (copy.action ?? {}) ? copy.action : null, askAdmin }
}

/** Whether the shell banner may show the alert: urgent ones, and setup steps that need attention. */
export function isBannerAlert(alert: Pick<WorkspaceAlert, 'level' | 'setup'>): boolean {
  return alert.level === 'urgent' || (alert.setup && alert.level === 'attention')
}
