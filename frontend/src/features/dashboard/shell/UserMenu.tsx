import { ChevronsUpDown, CircleHelp, Compass, ExternalLink, ListChecks, LogOut } from 'lucide-react'
import { useNavigate } from 'react-router'
import { Avatar, DropdownMenu } from '../../../components/app'
import { helpUrl, site } from '../../../config/site'
import { useWorkspace } from '../../../lib/workspace'
import { useLogout, useMe } from '../auth/session'
import { useUpdateOnboarding } from '../onboarding/api'
import { useTour } from '../onboarding/tour/useTour'

export function UserMenu() {
  const me = useMe()
  const logout = useLogout()
  const navigate = useNavigate()
  const { workspaceId } = useWorkspace()
  const tour = useTour()
  const updateOnboarding = useUpdateOnboarding()
  const name = me.data?.full_name || me.data?.email || 'Account'

  return (
    <DropdownMenu
      placement="top-start"
      triggerVariant="ghost"
      triggerClassName="h-auto w-full justify-start gap-2.5 px-2 py-2 text-left"
      menuClassName="w-60"
      header={
        <div className="border-b border-line-2 px-2.5 pb-2 pt-1.5">
          <p className="truncate text-sm font-medium text-ink">{name}</p>
          <p className="truncate text-[12.5px] text-muted">{me.data?.email}</p>
        </div>
      }
      trigger={
        <>
          <Avatar name={name} size="sm" />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm text-ink">
              <span className="sr-only">Account menu for </span>
              {name}
            </span>
            {me.data?.email && me.data.email !== name && (
              <span className="block truncate text-xs text-muted">{me.data.email}</span>
            )}
          </span>
          <ChevronsUpDown className="size-4 shrink-0 text-muted" aria-hidden="true" />
        </>
      }
      items={[
        { id: 'tour', label: 'Take the tour', icon: <Compass />, onSelect: () => tour.start() },
        {
          id: 'setup-guide',
          label: 'Show setup guide',
          icon: <ListChecks />,
          onSelect: () => {
            updateOnboarding.mutate({ checklist_dismissed: false })
            navigate(`/app/w/${workspaceId}`)
          },
        },
        {
          id: 'help-centre',
          label: 'Help Centre',
          srHint: '(opens in a new tab)',
          icon: <CircleHelp />,
          onSelect: () => window.open(helpUrl(), '_blank', 'noopener'),
        },
        {
          id: 'help',
          label: 'Contact support',
          icon: <ExternalLink />,
          onSelect: () => window.open(`mailto:${site.email.support}`, '_blank', 'noopener'),
        },
        { type: 'separator', id: 'sep' },
        {
          id: 'logout',
          label: 'Log out',
          icon: <LogOut />,
          onSelect: () => {
            void logout().then(() => navigate('/app/login', { replace: true }))
          },
        },
      ]}
    />
  )
}
