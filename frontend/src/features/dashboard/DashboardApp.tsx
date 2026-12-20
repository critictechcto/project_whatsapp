import { QueryClientProvider, type QueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { createBrowserRouter, RouterProvider } from 'react-router'
import { setActiveWorkspaceId } from '../../api/client'
import { createQueryClient } from '../../api/queryClient'
import { queryKeys } from '../../api/queryKeys'
import { ToastProvider } from '../../components/app/Toast'
import '../../components/app/app.css'
import { syncSessionAcrossTabs, tokenStore } from '../../lib/auth/tokens'
import { endSessionLocally } from './auth/session'
import { dashboardRoutes, routerBasename } from './router'
import { DemoBanner } from './shell/DemoBanner'

function useSessionLifecycle(queryClient: QueryClient) {
  useEffect(() => {
    // Another tab logged out: drop everything here too (guards then redirect to login).
    // Another tab confirmed the email: re-read the user so blocked actions open up.
    const stopSync = syncSessionAcrossTabs(
      () => endSessionLocally(queryClient),
      () => void queryClient.invalidateQueries({ queryKey: queryKeys.me }),
    )
    // This tab lost its session (logout, rejected refresh): never keep tenant data around.
    const stopTokens = tokenStore.subscribe(() => {
      if (!tokenStore.hasSession()) {
        setActiveWorkspaceId(null)
        queryClient.clear()
      }
    })
    return () => {
      stopSync()
      stopTokens()
    }
  }, [queryClient])
}

/** The `/app` application. Loaded lazily by `App.tsx` (after MSW starts in mock mode). */
export default function DashboardApp() {
  const [queryClient] = useState(createQueryClient)
  const [router] = useState(() => createBrowserRouter(dashboardRoutes, { basename: routerBasename }))
  useSessionLifecycle(queryClient)

  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <DemoBanner />
        <RouterProvider router={router} />
      </ToastProvider>
    </QueryClientProvider>
  )
}
