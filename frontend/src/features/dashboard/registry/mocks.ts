/**
 * Mock handlers of every area. Imported only by `src/mocks/handlers.ts`, which loads in mock
 * builds and tests, so none of this ships in a live build.
 */
import type { HttpHandler } from 'msw'
import { handlers as alerts } from '../alerts/mocks'
import { handlers as analytics } from '../analytics/mocks'
import { handlers as automations } from '../automations/mocks'
import { handlers as billing } from '../billing/mocks'
import { handlers as campaigns } from '../campaigns/mocks'
import { handlers as catalog } from '../catalog/mocks'
import { handlers as contacts } from '../contacts/mocks'
import { handlers as developer } from '../developer/mocks'
import { handlers as home } from '../home/mocks'
import { handlers as inbox } from '../inbox/mocks'
import { handlers as offers } from '../offers/mocks'
import { handlers as onboarding } from '../onboarding/mocks'
import { handlers as orders } from '../orders/mocks'
import { handlers as settings } from '../settings/mocks'
import { handlers as store } from '../store/mocks'
import { handlers as team } from '../team/mocks'
import { handlers as templates } from '../templates/mocks'
import { handlers as whatsapp } from '../whatsapp/mocks'

export const areaMockHandlers: HttpHandler[] = [
  ...alerts,
  ...onboarding,
  ...home,
  ...inbox,
  ...contacts,
  ...campaigns,
  ...templates,
  ...automations,
  ...catalog,
  ...orders,
  ...store,
  ...offers,
  ...analytics,
  ...whatsapp,
  ...team,
  ...developer,
  ...billing,
  ...settings,
]
