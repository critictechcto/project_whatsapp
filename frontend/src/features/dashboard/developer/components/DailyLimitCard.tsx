import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button, Field, Input, Skeleton, useToast } from '../../../../components/app'
import { useWorkspace } from '../../../../lib/workspace'
import { actionErrorMessage } from '../../settings/ui/hooks'
import { SectionCard } from '../../settings/ui/SectionCard'
import { HelpLink } from '../../help/HelpLink'
import { developerKeys, updateDailyLimit, useApiSettings } from '../queries'
import { API_GUIDE_PAGES } from './DeveloperFrame'

const number = new Intl.NumberFormat('en-IN')

/** The daily cap on accepted API messages: a limit on what a leaked key could send. */
export function DailyLimitCard() {
  const settings = useApiSettings()
  const { workspaceId } = useWorkspace()
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  const [fieldError, setFieldError] = useState<string>()
  const [saving, setSaving] = useState(false)

  if (settings.isPending) return <Skeleton className="h-28" />
  if (settings.isError) return null
  const { daily_limit: limit, daily_limit_max: max, accepted_last_24h: used } = settings.data
  const reached = used >= limit

  const save = async () => {
    const next = Number(value)
    if (!Number.isInteger(next) || next < 1 || next > max) {
      setFieldError(`Enter a whole number from 1 to ${number.format(max)}.`)
      return
    }
    setSaving(true)
    try {
      await updateDailyLimit(next)
      await queryClient.invalidateQueries({ queryKey: developerKeys.custom(workspaceId, 'settings') })
      toast({ title: `Daily limit set to ${number.format(next)}`, tone: 'success' })
      setEditing(false)
    } catch (error) {
      setFieldError(actionErrorMessage(error))
    } finally {
      setSaving(false)
    }
  }

  return (
    <SectionCard
      id="api-daily-limit"
      title="Daily limit"
      description={
        <>
          The most messages your keys can send in any 24 hours. It limits the damage if a key leaks.{' '}
          <HelpLink slug={API_GUIDE_PAGES.activity} hash="limits">
            All the API’s limits
          </HelpLink>
        </>
      }
      actions={
        !editing && (
          <Button
            variant="secondary"
            onClick={() => {
              setValue(String(limit))
              setFieldError(undefined)
              setEditing(true)
            }}
          >
            Change limit
          </Button>
        )
      }
    >
      <p className="text-sm text-ink">
        <span className="font-semibold">{number.format(used)}</span> of {number.format(limit)} sent in the last 24 hours.
      </p>
      {reached && (
        <p role="note" className="mt-2 rounded-lg bg-signal-soft px-3 py-2 text-[13px] text-ink">
          The daily limit is reached: new API messages are refused with daily_limit_reached until older ones are more than 24
          hours old. Raise the limit if this is expected.
        </p>
      )}
      {editing && (
        <form
          className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-end"
          onSubmit={(event) => {
            event.preventDefault()
            void save()
          }}
          noValidate
        >
          <Field label="Messages per 24 hours" hint={`Up to ${number.format(max)}.`} error={fieldError} className="sm:w-64">
            <Input type="number" inputMode="numeric" min={1} max={max} value={value} onChange={(event) => setValue(event.target.value)} />
          </Field>
          <div className="flex gap-2">
            <Button type="submit" loading={saving}>
              Save
            </Button>
            <Button variant="secondary" disabled={saving} onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
    </SectionCard>
  )
}
