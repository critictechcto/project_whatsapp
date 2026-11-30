import { TicketPercent } from 'lucide-react'
import type { NavItem } from '../registry/types'

/** Sidebar entry in E-commerce, after Orders. Everyone can see offers; admins edit them and agents redeem them. */
export const nav: NavItem[] = [
  { id: 'offers', label: 'Offers', to: 'offers', icon: TicketPercent, order: 85, section: 'commerce', minRole: 'viewer' },
]
