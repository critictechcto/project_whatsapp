import { LayoutTemplate, Lock } from 'lucide-react'
import { DrawnButton, Highlight, Screen } from './Screen'

/**
 * A conversation in the UpChatz inbox after the 24-hour window closed (`inbox/components/Composer.tsx`):
 * the customer's last message, the composer's "24h window closed" label and its notice, with
 * "Send template" marked. The texts are the composer's own.
 */
export function InboxClosedWindowScreen() {
  return (
    <Screen address="app.upchatz.com/app/w/…/inbox" className="mx-auto max-w-[32rem]">
      <div className="bg-wallpaper px-3 py-4">
        <span className="block max-w-[75%] rounded-lg rounded-tl-sm bg-white px-3 py-2 text-[13px] text-ink">
          Hi, is the shop open on Sunday?
          <span className="mt-0.5 block text-right text-[12px] text-muted">Yesterday</span>
        </span>
      </div>
      <div className="border-t border-line bg-card">
        <div className="flex flex-col gap-2 border-b border-line-2 bg-paper-2/70 px-3 py-2.5">
          <p className="flex items-start gap-2 text-[12.5px] leading-snug text-ink-2">
            <Lock className="mt-0.5 size-3.5 shrink-0 text-muted" />
            <span>
              WhatsApp only allows template messages 24 hours after the customer’s last message. Free-form replies open again
              when they write to you.
            </span>
          </p>
          <Highlight className="self-start">
            <DrawnButton>
              <LayoutTemplate className="size-3.5" />
              Send template
            </DrawnButton>
          </Highlight>
        </div>
        <div className="flex items-center justify-between px-3 py-2.5">
          <span className="text-[12.5px] font-medium text-ink">Reply</span>
          <span className="inline-flex items-center gap-1 font-mono text-[12px] text-muted">
            <Lock className="size-3" />
            24h window closed
          </span>
        </div>
      </div>
    </Screen>
  )
}
