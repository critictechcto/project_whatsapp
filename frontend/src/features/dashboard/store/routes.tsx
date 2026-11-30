import { withPlanFeature } from '../billing/planFeature'
import type { AreaRoute } from '../registry/types'

/** Routes under /app/w/:workspaceId/. Store setup is for admins and owners. */
export const routes: AreaRoute[] = [
  {
    path: 'store',
    handle: { title: 'Store setup', minRole: 'admin' },
    lazy: () => withPlanFeature('commerce', 'Store setup', import('./SetupPage').then((m) => m.SetupPage)),
  },
  {
    path: 'store/settings',
    handle: { title: 'Store settings', minRole: 'admin' },
    lazy: () => withPlanFeature('commerce', 'Store setup', import('./StoreSettingsPage').then((m) => m.StoreSettingsPage)),
  },
  {
    path: 'store/payments',
    handle: { title: 'Payments', minRole: 'admin' },
    lazy: () => withPlanFeature('commerce', 'Store setup', import('./PaymentsPage').then((m) => m.PaymentsPage)),
  },
  {
    path: 'store/alerts',
    handle: { title: 'Order alerts', minRole: 'admin' },
    lazy: () => withPlanFeature('commerce', 'Store setup', import('./AlertsPage').then((m) => m.AlertsPage)),
  },
  {
    path: 'store/notifications',
    handle: { title: 'Buyer notifications', minRole: 'admin' },
    lazy: () => withPlanFeature('commerce', 'Store setup', import('./NotificationsPage').then((m) => m.NotificationsPage)),
  },
]
