import { VERIFY_BANNER_DISMISSED_KEY } from './EmailVerificationBanner'

/** Whether this user dismissed the email reminder in this tab session. */
export function isEmailReminderDismissed(userId: string): boolean {
  try {
    return window.sessionStorage.getItem(VERIFY_BANNER_DISMISSED_KEY) === userId
  } catch {
    return false
  }
}

export function dismissEmailReminder(userId: string) {
  try {
    window.sessionStorage.setItem(VERIFY_BANNER_DISMISSED_KEY, userId)
  } catch {
    // Storage unavailable: the alert banner still hides it for this page load.
  }
}
