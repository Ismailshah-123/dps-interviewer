import { describe, expect, it } from 'vitest'
import { ATTENTION, formatWhen, linkFor } from './NotificationsPage'
import type { AppNotification } from '@/lib/types'

function notification(partial: Partial<AppNotification> = {}): AppNotification {
  return {
    id: 'n1',
    event: 'report.ready',
    title: 'Title',
    body: 'Body',
    resource_type: 'interview',
    resource_id: 'abc-123',
    status: 'delivered',
    read_at: null,
    created_at: new Date().toISOString(),
    ...partial,
  }
}

describe('notification links', () => {
  it('links an interview notification to that interview', () => {
    expect(linkFor(notification())).toBe('/interviews/abc-123')
  })

  it('does not invent a link when there is no resource', () => {
    // An "Open" button that goes nowhere is worse than no button: the reader assumes
    // the record is missing rather than that the notification simply has no target.
    expect(linkFor(notification({ resource_id: null }))).toBeNull()
  })

  it('does not guess a route for a resource type it does not know', () => {
    expect(linkFor(notification({ resource_type: 'user' }))).toBeNull()
  })
})

describe('attention events', () => {
  it('marks the events that mean something went wrong', () => {
    expect(ATTENTION.has('ai.processing_failed')).toBe(true)
    expect(ATTENTION.has('review.correction_requested')).toBe(true)
    expect(ATTENTION.has('account.security')).toBe(true)
  })

  it('does not mark ordinary progress as a problem', () => {
    expect(ATTENTION.has('report.ready')).toBe(false)
    expect(ATTENTION.has('interview.assigned')).toBe(false)
    expect(ATTENTION.has('review.approved')).toBe(false)
  })
})

describe('relative time', () => {
  it('reads as just now within the minute', () => {
    expect(formatWhen(new Date().toISOString())).toBe('just now')
  })

  it('counts minutes then hours', () => {
    const minutesAgo = (n: number) => new Date(Date.now() - n * 60_000).toISOString()
    expect(formatWhen(minutesAgo(5))).toBe('5m ago')
    expect(formatWhen(minutesAgo(90))).toBe('2h ago')
  })

  it('falls back to a date beyond a day, rather than a large hour count', () => {
    const threeDaysAgo = new Date(Date.now() - 3 * 24 * 60 * 60_000).toISOString()
    expect(formatWhen(threeDaysAgo)).not.toContain('ago')
  })
})
