import { withPlanFeature } from '../billing/planFeature'
import type { AreaRoute } from '../registry/types'

/**
 * Routes under /app/w/:workspaceId/. The list keeps its filters in the URL:
 * `?tab=open&payment=cod_pending&method=cod&from=2026-09-01&to=2026-09-14&q=ananya`.
 */
export const routes: AreaRoute[] = [
  {
    path: 'orders',
    handle: { title: 'Orders' },
    lazy: () => withPlanFeature('commerce', 'Orders', import('./OrdersPage').then((m) => m.OrdersPage)),
  },
  {
    path: 'orders/:orderId',
    handle: { title: 'Order' },
    lazy: () => withPlanFeature('commerce', 'Orders', import('./OrderDetailPage').then((m) => m.OrderDetailPage)),
  },
]
