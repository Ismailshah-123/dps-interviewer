import type { AppNotification, NotificationEvent } from '@/lib/types'

/** Where a notification's resource lives, if it can be opened. */
export function linkFor(n: AppNotification): string | null {
  if (!n.resource_id) return null
  if (n.resource_type === 'interview') return `/interviews/${n.resource_id}`
  return null
}

/** Events that mean something needs attention rather than something went well. */
export const ATTENTION: ReadonlySet<NotificationEvent> = new Set([
  'ai.processing_failed',
  'review.correction_requested',
  'review.rejected',
  'account.security',
])

export function formatWhen(iso: string): string {
  const then = new Date(iso)
  const minutes = Math.round((Date.now() - then.getTime()) / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes}m ago`
  if (minutes < 1440) return `${Math.round(minutes / 60)}h ago`
  return then.toLocaleDateString()
}
