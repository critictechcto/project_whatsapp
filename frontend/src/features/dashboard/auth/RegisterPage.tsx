import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { useNavigate, useSearchParams } from 'react-router'
import { z } from 'zod'
import { api, unwrap } from '../../../api/client'
import { applyApiErrorToForm } from '../../../api/errors'
import { Button } from '../../../components/app/Button'
import { Field } from '../../../components/app/Field'
import { Input } from '../../../components/app/Input'
import { plans, trialPlanId } from '../../../config/site'
import { formatPlanPrice } from '../billing/money'
import { AuthLayout, AuthLink } from './AuthLayout'
import { FormError } from './FormError'
import { PasswordInput } from './PasswordInput'
import { safeNext, startSession } from './session'

const schema = z.object({
  full_name: z.string().trim().min(1, 'Enter your name.').max(150, 'Use 150 characters or fewer.'),
  email: z.email('Enter a valid email address.'),
  password: z.string().min(8, 'Use at least 8 characters.'),
})

type RegisterValues = z.infer<typeof schema>

const trialPlanName = plans.find((plan) => plan.id === trialPlanId)?.name ?? 'Complete'

/**
 * What signing up costs: nothing, and what the trial costs when the workspace wants to send
 * (docs/contracts/billing-paid-trial.md). The price and days come from the public plans response; until it
 * answers, when it fails or while the trial is off sale, the same sentence reads without numbers.
 */
function useTrialTerms(enabled: boolean): string {
  const publicPlans = useQuery({
    // Public data, read signed out: no workspace in the key.
    queryKey: ['public', 'billing', 'public-plans'],
    queryFn: ({ signal }) => unwrap(api.GET('/api/v1/billing/public-plans/', { signal })),
    enabled,
    staleTime: 10 * 60_000,
    retry: false,
  })
  const trial = publicPlans.data?.trial
  const gstRate = publicPlans.data?.gst_rate_percent ?? 0
  const trialOf =
    trial && trial.days > 0 && trial.price_paise > 0
      ? `a ${trial.days}-day trial of the ${trialPlanName} plan for ${formatPlanPrice(trial.price_paise)}${gstRate > 0 ? ' plus GST' : ''}`
      : `a paid trial of the ${trialPlanName} plan`
  return `Nothing is charged when you sign up. When you’re ready to send messages, start ${trialOf}: one payment, with no automatic charge after it.`
}

export function RegisterPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const next = safeNext(params.get('next'))

  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<RegisterValues>({ resolver: zodResolver(schema), defaultValues: { full_name: '', email: '', password: '' } })

  const onSubmit = handleSubmit(async (values) => {
    try {
      const { access } = await unwrap(api.POST('/api/v1/auth/register/', { body: values }))
      await startSession(queryClient, access)
      navigate(next ?? '/app/workspaces/new', { replace: true })
    } catch (error) {
      applyApiErrorToForm(error, setError, { fields: ['full_name', 'email', 'password'] })
    }
  })

  const loginHref = next ? `/app/login?next=${encodeURIComponent(next)}` : '/app/login'
  const joiningWorkspace = Boolean(next?.startsWith('/app/invitations/accept'))
  // People joining a workspace don't buy anything, so they get no trial terms.
  const trialTerms = useTrialTerms(!joiningWorkspace)

  return (
    <AuthLayout
      title="Create your account"
      description={
        joiningWorkspace ? (
          'Use the email address your invitation was sent to.'
        ) : (
          <>
            Set up your workspace and connect your WhatsApp number, then start your trial.
            <span data-testid="register-trial-terms" className="mt-1.5 block">
              {trialTerms}
            </span>
          </>
        )
      }
      footer={
        <>
          Already have an account? <AuthLink to={loginHref}>Log in</AuthLink>
        </>
      }
    >
      <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4" aria-busy={isSubmitting || undefined}>
        <FormError message={errors.root?.server?.message} />
        <Field label="Your name" error={errors.full_name?.message} required>
          <Input autoComplete="name" {...register('full_name')} />
        </Field>
        <Field label="Work email" error={errors.email?.message} required>
          <Input type="email" autoComplete="email" inputMode="email" {...register('email')} />
        </Field>
        <Field label="Password" hint="At least 8 characters." error={errors.password?.message} required>
          <PasswordInput autoComplete="new-password" {...register('password')} />
        </Field>
        <Button type="submit" loading={isSubmitting} className="mt-1 w-full">
          Create account
        </Button>
      </form>
    </AuthLayout>
  )
}
