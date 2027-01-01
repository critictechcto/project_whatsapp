import type { AreaRoute } from '../registry/types'

/** Routes under /app/w/:workspaceId/. The server refuses members below admin as well. */
export const routes: AreaRoute[] = [
  {
    path: 'developer',
    handle: { title: 'API', minRole: 'admin' },
    lazy: async () => ({ Component: (await import('./DeveloperKeysPage')).DeveloperKeysPage }),
  },
  {
    path: 'developer/activity',
    handle: { title: 'API activity', minRole: 'admin' },
    lazy: async () => ({ Component: (await import('./DeveloperActivityPage')).DeveloperActivityPage }),
  },
]
