import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import { Bell, CheckCheck } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import type { AppNotification, NotificationEvent } from '@/lib/types'
import { cn } from '@/lib/utils'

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

export function NotificationsPage() {
  const queryClient = useQueryClient()
  const [unreadOnly, setUnreadOnly] = useState(false)

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['notifications', unreadOnly],
    queryFn: () => api.notifications({ unread_only: unreadOnly, limit: 50 }),
  })

  const markRead = useMutation({
    mutationFn: (ids: string[]) => api.markNotificationsRead(ids),
    onSuccess: () => {
      // Both the list and the badge in the shell depend on this.
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      void queryClient.invalidateQueries({ queryKey: ['notifications', 'unread'] })
    },
  })

  const items = data?.items ?? []
  const unread = data?.unread ?? 0

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Notifications</h1>
          <p className="text-sm text-muted-foreground">
            {unread > 0 ? `${unread} unread` : 'Nothing unread'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setUnreadOnly((v) => !v)}
            aria-pressed={unreadOnly}
          >
            {unreadOnly ? 'Show all' : 'Unread only'}
          </Button>
          <Button
            size="sm"
            disabled={unread === 0 || markRead.isPending}
            onClick={() => markRead.mutate([])}
          >
            <CheckCheck className="mr-2 size-4" aria-hidden="true" />
            Mark all read
          </Button>
        </div>
      </div>

      {isLoading && <p className="text-sm text-muted-foreground">Loading notifications…</p>}

      {isError && (
        <div className="rounded-md border border-destructive/40 bg-destructive/5 p-4 text-sm">
          <p>Notifications could not be loaded.</p>
          <Button variant="outline" size="sm" className="mt-2" onClick={() => void refetch()}>
            Try again
          </Button>
        </div>
      )}

      {!isLoading && !isError && items.length === 0 && (
        <div className="rounded-md border border-dashed p-10 text-center">
          <Bell className="mx-auto size-8 text-muted-foreground" aria-hidden="true" />
          <p className="mt-3 text-sm text-muted-foreground">
            {unreadOnly ? 'Nothing unread.' : 'No notifications yet.'}
          </p>
        </div>
      )}

      <ul className="space-y-2">
        {items.map((n) => {
          const href = linkFor(n)
          const unreadRow = n.read_at === null
          return (
            <li
              key={n.id}
              className={cn(
                'rounded-md border p-4 transition-colors',
                unreadRow ? 'border-primary/30 bg-primary/5' : 'bg-card',
              )}
            >
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0">
                  <p className="flex items-center gap-2 text-sm font-medium">
                    {unreadRow && (
                      <span
                        className={cn(
                          'inline-block size-2 shrink-0 rounded-full',
                          ATTENTION.has(n.event) ? 'bg-destructive' : 'bg-primary',
                        )}
                        // The dot repeats information already carried by the row's
                        // styling and the unread filter, so it is decorative.
                        aria-hidden="true"
                      />
                    )}
                    {n.title}
                  </p>
                  <p className="mt-1 text-sm text-muted-foreground">{n.body}</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    <time dateTime={n.created_at}>{formatWhen(n.created_at)}</time>
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {href && (
                    <Button asChild variant="outline" size="sm">
                      <Link to={href} onClick={() => unreadRow && markRead.mutate([n.id])}>
                        Open
                      </Link>
                    </Button>
                  )}
                  {unreadRow && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => markRead.mutate([n.id])}
                      aria-label={`Mark "${n.title}" as read`}
                    >
                      Mark read
                    </Button>
                  )}
                </div>
              </div>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

export default NotificationsPage
