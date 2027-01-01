import { helpUrl } from '../../../../config/site'
import { SectionCard } from '../../settings/ui/SectionCard'
import { API_GUIDE_SLUG } from './DeveloperFrame'

/** The public endpoint, shown in the quick start and the guide. */
export const MESSAGES_ENDPOINT = 'https://app.upchatz.com/api/v1/developer/messages/'

const example = `curl ${MESSAGES_ENDPOINT} \\
  -H "Authorization: Bearer $UPCHATZ_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "phone": "+919876543210",
    "name": "Asha Rao",
    "template": "welcome",
    "values": ["Asha"],
    "whatsapp_permission": true,
    "reference": "signup-10045"
  }'`

const steps = [
  'Create a key here and save it in your server’s settings, never in a web page or a phone app.',
  'Pick an approved utility template, for example a welcome message, on the Templates page.',
  'When someone signs up and ticks “I agree to receive account updates from [your business name] on WhatsApp”, call the API from your server.',
  'Use your own id as the reference: sending the same reference again never sends a second message.',
]

export function QuickStart() {
  return (
    <SectionCard
      id="api-quick-start"
      title="Quick start"
      description={
        <>
          Accepted means queued, not delivered: the Activity tab shows what happened next.{' '}
          <a
            href={helpUrl(API_GUIDE_SLUG)}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-accent-2 underline underline-offset-2 hover:text-accent"
          >
            Full guide with Node, PHP and Python
          </a>
        </>
      }
    >
      <ol className="mb-4 flex list-decimal flex-col gap-1.5 pl-5 text-sm text-ink">
        {steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      <pre className="overflow-x-auto rounded-lg bg-ink px-4 py-3 font-mono text-[12.5px] leading-relaxed text-paper">
        <code>{example}</code>
      </pre>
    </SectionCard>
  )
}
