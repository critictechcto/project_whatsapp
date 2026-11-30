import { withPlanFeature } from '../billing/planFeature'
import type { AreaRoute } from '../registry/types'

/** Routes under /app/w/:workspaceId/. */
export const routes: AreaRoute[] = [
  {
    path: 'campaigns',
    handle: { title: 'Campaigns' },
    lazy: () => withPlanFeature('campaigns', 'Campaigns', import('./CampaignsPage').then((m) => m.CampaignsPage)),
  },
  {
    path: 'campaigns/new',
    handle: { title: 'New campaign', minRole: 'admin' },
    lazy: () => withPlanFeature('campaigns', 'Campaigns', import('./CampaignWizardPage').then((m) => m.CampaignWizardPage)),
  },
  {
    path: 'campaigns/:id',
    handle: { title: 'Campaign report' },
    lazy: async () => ({ Component: (await import('./CampaignDetailPage')).CampaignDetailPage }),
  },
  {
    path: 'campaigns/:id/edit',
    handle: { title: 'Edit campaign', minRole: 'admin' },
    lazy: () => withPlanFeature('campaigns', 'Campaigns', import('./CampaignWizardPage').then((m) => m.CampaignWizardPage)),
  },
]
