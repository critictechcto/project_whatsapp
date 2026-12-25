import { site } from '../../../config/site'
import { DrawnButton, DrawnField, Highlight, Screen } from './Screen'

/**
 * The sign-up page (`/app/register`, dashboard `auth/RegisterPage.tsx`) filled in, with "Create
 * account" marked. Labels and texts are the page's own; the trial line is shown without numbers.
 */
export function SignUpScreen() {
  return (
    <Screen address="app.upchatz.com/app/register" className="mx-auto max-w-[26rem]">
      <div className="bg-paper px-4 pb-5 pt-3">
        <p className="font-display text-[14px] font-semibold tracking-[-0.02em] text-ink">{site.name}</p>
        <div className="mx-auto mt-3 max-w-[19rem]">
          <p className="font-display text-[18px] font-semibold tracking-[-0.02em] text-ink">Create your account</p>
          <p className="mt-1 text-[12px] leading-snug text-muted">
            Set up your workspace and connect your WhatsApp number, then start your trial.
          </p>
          <span className="mt-3 block space-y-2.5 rounded-lg border border-line bg-card p-3">
            <DrawnField label="Your name" value="Priya Sharma" />
            <DrawnField label="Work email" value="priya@sharmasweets.in" />
            <DrawnField label="Password" value="••••••••••" hint="At least 8 characters." />
            <Highlight className="mt-3">
              <DrawnButton>Create account</DrawnButton>
            </Highlight>
          </span>
          <p className="mt-3 text-center text-[12px] text-muted">
            Already have an account? <span className="font-medium text-accent-2">Log in</span>
          </p>
        </div>
      </div>
    </Screen>
  )
}
