import type { HttpHandler } from 'msw'
import { areaMockHandlers } from '../features/dashboard/registry/mocks'
import { authHandlers } from './handlers/auth'
import { entitlementHandlers } from './handlers/entitlements'
import { sharedHandlers } from './handlers/shared'
import { workspaceHandlers } from './handlers/workspaces'

/**
 * Plan gates come first: like the backend, a feature the plan lacks answers 409 before the area's
 * view runs (otherwise they fall through). Area handlers come next so a feature area can override a
 * shared fallback (e.g. the templates area replacing the basic template list used by `TemplatePicker`).
 */
export const handlers: HttpHandler[] = [...entitlementHandlers, ...areaMockHandlers, ...authHandlers, ...workspaceHandlers, ...sharedHandlers]
