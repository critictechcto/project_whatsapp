import { withPlanFeature } from '../billing/planFeature'
import type { AreaRoute } from '../registry/types'

/**
 * Routes under /app/w/:workspaceId/. Any member can read the catalog; writes are admin-only in the
 * API, so the screens hide or disable them for lower roles. Static `products/new` ranks above `:productId`.
 */
export const routes: AreaRoute[] = [
  {
    path: 'catalog',
    handle: { title: 'Catalog' },
    lazy: () => withPlanFeature('commerce', 'Catalog', import('./pages/ProductsPage').then((m) => m.ProductsPage)),
  },
  {
    path: 'catalog/collections',
    handle: { title: 'Collections' },
    lazy: () => withPlanFeature('commerce', 'Catalog', import('./pages/CollectionsPage').then((m) => m.CollectionsPage)),
  },
  {
    path: 'catalog/whatsapp',
    handle: { title: 'WhatsApp catalog' },
    lazy: () => withPlanFeature('commerce', 'Catalog', import('./pages/NativeCatalogPage').then((m) => m.NativeCatalogPage)),
  },
  {
    path: 'catalog/products/new',
    handle: { title: 'Add product', minRole: 'admin' },
    lazy: () => withPlanFeature('commerce', 'Catalog', import('./pages/ProductEditorPage').then((m) => m.ProductEditorPage)),
  },
  {
    path: 'catalog/products/:productId',
    handle: { title: 'Product' },
    lazy: () => withPlanFeature('commerce', 'Catalog', import('./pages/ProductEditorPage').then((m) => m.ProductEditorPage)),
  },
]
