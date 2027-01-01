import { KeyRound } from 'lucide-react'
import type { NavItem } from '../registry/types'

/** Sidebar entries for this area: owners and admins only (the API refuses everyone else too). */
export const nav: NavItem[] = [
  { id: 'developer', label: 'API', to: 'developer', icon: KeyRound, order: 125, section: 'workspace', minRole: 'admin' },
]
