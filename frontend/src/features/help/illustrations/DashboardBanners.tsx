import { MailWarning } from 'lucide-react'
import { DrawnButton, Highlight, Screen } from './Screen'

/**
 * The top of the dashboard for a new account, over a faint Home page. The dashboard shows one strip
 * (`alerts/AlertBanner`): first the yellow "Confirm your email" one (`shell/EmailVerificationBanner`)
 * with "and … more" (the alerts list, where the trial is too), then, once the email is confirmed, the green trial strip
 * (`billing/TrialGate.tsx`, `TrialReminder`). `mark` chooses which strip and button are drawn. The
 * trial strip's headline is drawn without numbers: the real one shows its days and price from the API.
 */
export function DashboardBanners({ mark }: { mark: 'resend-email' | 'start-trial' }) {
  return (
    <Screen address="app.upchatz.com/app/w/…" className="mx-auto max-w-[36rem]">
      {mark === 'resend-email' ? (
        <div className="border-b border-amber/20 bg-amber-soft px-3 py-2.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <MailWarning className="size-4 shrink-0 text-amber" />
            <p className="min-w-0 flex-1 basis-48 text-[12.5px] leading-snug text-ink">
              <strong className="font-medium">Confirm your email</strong> — we sent a link to{' '}
              <span className="break-all font-medium">priya@sharmasweets.in</span>.
            </p>
            <Highlight on className="shrink-0">
              <DrawnButton variant="secondary">Resend email</DrawnButton>
            </Highlight>
            <span className="shrink-0 text-[12.5px] font-medium text-ink underline underline-offset-2">and 2 more</span>
          </div>
        </div>
      ) : (
        <div className="border-b border-accent/20 bg-accent-soft/60 px-3 py-2.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <p className="min-w-0 flex-1 basis-48 text-[12.5px] leading-snug text-ink">
              <strong className="font-medium">Start your trial</strong> — until then you can look around and connect your
              WhatsApp number, but nothing can be sent.
            </p>
            <Highlight on className="shrink-0">
              <DrawnButton>Start trial</DrawnButton>
            </Highlight>
          </div>
        </div>
      )}
      {/* The page underneath, drawn faintly: it is not what the step is about. */}
      <div className="flex gap-3 bg-paper px-3 py-3 opacity-60">
        <span className="hidden w-24 shrink-0 space-y-2 sm:block">
          {['Home', 'Inbox', 'Contacts', 'Analytics'].map((item, index) => (
            <span key={item} className={`block rounded px-2 py-1 text-[12px] ${index === 0 ? 'bg-ink/5 font-medium text-ink' : 'text-muted'}`}>
              {item}
            </span>
          ))}
        </span>
        <span className="block min-w-0 flex-1">
          <span className="block font-display text-[15px] font-semibold text-ink">Home</span>
          <span className="mt-2 block h-2 w-3/4 rounded bg-line" />
          <span className="mt-1.5 block h-2 w-1/2 rounded bg-line" />
          <span className="mt-3 block h-12 rounded-md border border-line bg-card" />
        </span>
      </div>
    </Screen>
  )
}
