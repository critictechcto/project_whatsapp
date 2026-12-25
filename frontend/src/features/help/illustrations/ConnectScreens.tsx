import { Check } from 'lucide-react'
import { cn } from '../../../lib/cn'
import { DrawnButton, Highlight, Screen } from './Screen'

/** A faint line standing in for text the drawing doesn't need to show. */
function Line({ className }: { className?: string }) {
  return <span className={cn('block h-2 rounded bg-line', className)} />
}

/**
 * UpChatz's Connect WhatsApp dialog (`whatsapp/ConnectWhatsAppDialog.tsx`) over the WhatsApp page, with
 * "Continue with Facebook" marked. The dialog's own explanation is drawn as faint lines: only the title
 * and the buttons matter for the step.
 */
export function ConnectDialogScreen() {
  return (
    <Screen address="app.upchatz.com/app/w/…/whatsapp" className="mx-auto max-w-[30rem]">
      <div className="bg-ink/10 px-3 py-5 sm:px-6">
        <span className="block rounded-lg border border-line bg-card p-4 shadow-[0_12px_30px_-20px_rgb(16_39_31/0.5)]">
          <span className="block font-display text-[16px] font-semibold text-ink">Connect WhatsApp</span>
          <span className="mt-1 block text-[12.5px] text-muted">Connect a number through Meta’s Embedded Signup.</span>
          <span className="mt-4 block space-y-2">
            <Line className="w-11/12" />
            <Line className="w-4/5" />
            <Line className="w-3/4" />
            <Line className="w-2/3" />
          </span>
          <span className="mt-5 flex flex-wrap justify-end gap-2">
            <DrawnButton variant="secondary">Cancel</DrawnButton>
            <Highlight>
              <DrawnButton>Continue with Facebook</DrawnButton>
            </Highlight>
          </span>
        </span>
      </div>
    </Screen>
  )
}

const metaSteps = ['Your phone number', 'The code Meta sends', 'Business portfolio and account', 'Permissions'] as const

/**
 * Meta's signup window on its last screen: the earlier screens done, the final button marked. A
 * drawing of a Meta screen with no Meta logo; its caption says Meta's screen may look different. The
 * button text is the one Meta's documentation gives for the success screen.
 */
export function MetaSignupWindow() {
  return (
    <Screen address="facebook.com" className="mx-auto max-w-[26rem]">
      <div className="bg-white px-4 pb-5 pt-4">
        <ol className="space-y-2.5">
          {metaSteps.map((step) => (
            <li key={step} className="flex items-center gap-2.5 text-[13px] text-ink">
              <span className="grid size-5 shrink-0 place-items-center rounded-full bg-accent text-white">
                <Check className="size-3" />
              </span>
              {step}
            </li>
          ))}
        </ol>
        <span className="mt-4 block border-t border-line-2 pt-4">
          <Line className="w-1/2" />
          <Line className="mt-2 w-5/6" />
          <Highlight className="mt-4 w-fit">
            <DrawnButton>Continue to feature setup</DrawnButton>
          </Highlight>
        </span>
      </div>
    </Screen>
  )
}

/** WhatsApp Manager's overview with Meta's "Add payment method" button marked. A drawing of a Meta screen. */
export function MetaPaymentScreen() {
  return (
    <Screen address="business.facebook.com/wa/manage/home/" className="mx-auto max-w-[30rem]">
      <div className="bg-white px-4 pb-5 pt-4">
        <span className="block text-[15px] font-semibold text-ink">Overview</span>
        <span className="mt-3 block rounded-md border border-line p-3">
          <span className="block text-[13px] font-medium text-ink">Payment method</span>
          <Line className="mt-2 w-4/5" />
          <Line className="mt-1.5 w-2/3" />
          <Highlight className="mt-3 w-fit">
            <DrawnButton>Add payment method</DrawnButton>
          </Highlight>
        </span>
        <span className="mt-3 block rounded-md border border-line p-3">
          <Line className="w-1/3" />
          <Line className="mt-2 w-3/4" />
        </span>
      </div>
    </Screen>
  )
}
