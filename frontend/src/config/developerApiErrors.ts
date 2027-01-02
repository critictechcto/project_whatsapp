/**
 * The error codes the public developer API answers with (docs/contracts/developer-api.md, "Errors"),
 * with their HTTP status: the help page /help/api-error-codes/ explains each one at `#error-<code>`,
 * and the dashboard's API activity list links a refused request there. Codes and statuses only: the
 * explanations stay in the help centre's own chunk. Keep it import-free.
 */
export const DEVELOPER_API_ERRORS = [
  { status: 400, code: 'invalid' },
  { status: 400, code: 'invalid_phone' },
  { status: 400, code: 'permission_required' },
  { status: 400, code: 'marketing_permission_required' },
  { status: 400, code: 'api_key_in_wrong_place' },
  { status: 400, code: 'workspace_header_not_allowed' },
  { status: 400, code: 'language_required' },
  { status: 400, code: 'template_category_not_supported' },
  { status: 400, code: 'template_not_supported' },
  { status: 400, code: 'wrong_value_count' },
  { status: 401, code: 'invalid_api_key' },
  { status: 404, code: 'template_not_found' },
  { status: 404, code: 'phone_number_not_found' },
  { status: 409, code: 'reference_conflict' },
  { status: 409, code: 'trial_required' },
  { status: 409, code: 'plan_ended' },
  { status: 409, code: 'feature_not_available' },
  { status: 409, code: 'template_not_approved' },
  { status: 409, code: 'whatsapp_not_connected' },
  { status: 409, code: 'phone_number_not_registered' },
  { status: 409, code: 'contact_opted_out' },
  { status: 409, code: 'quota_exceeded' },
  { status: 411, code: 'length_required' },
  { status: 413, code: 'request_too_large' },
  { status: 415, code: 'unsupported_media_type' },
  { status: 429, code: 'throttled' },
  { status: 429, code: 'daily_limit_reached' },
  { status: 500, code: 'server_error' },
] as const

export type DeveloperApiErrorCode = (typeof DEVELOPER_API_ERRORS)[number]['code']

/** The help guide with every error code, and the anchor of one code on it. */
export const API_ERRORS_GUIDE_SLUG = 'api-error-codes'

/** `error-<code>` for a code the API answers with, or null for anything else. */
export function apiErrorAnchor(code: string | null | undefined): string | null {
  return code && DEVELOPER_API_ERRORS.some((error) => error.code === code) ? `error-${code}` : null
}
