import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { EmptyState, ErrorState, LoadingRows, PageHeader, Pagination, StatusBadge } from '@/components/common'
import { api } from '@/lib/api'
import { STATUS_META, formatDateTime } from '@/lib/status'
import type { InterviewStatus } from '@/lib/types'

const LIMIT = 20

export function InterviewListPage({ title, description, statuses }: { title: string; description: string; statuses?: InterviewStatus[] }) {
  const [params, setParams] = useSearchParams()
  const filter = params.get('status') as InterviewStatus | null
  const skip = Number(params.get('skip') ?? 0)
  const effective = filter ? [filter] : statuses
  const list = useQuery({
    queryKey: ['interviews', { effective, skip }],
    queryFn: () => api.interviews({ status: effective, skip, limit: LIMIT }),
    placeholderData: (prev) => prev,
    refetchInterval: 15000,
  })
  const options = statuses ?? (Object.keys(STATUS_META) as InterviewStatus[])

  return (
    <>
      <PageHeader title={title} description={description} />
      <Card>
        <CardContent className="space-y-4">
          <Select value={filter ?? 'all'} onValueChange={(v) => setParams(v === 'all' ? {} : { status: v })}>
            <SelectTrigger className="w-56" aria-label="Filter by status">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All statuses</SelectItem>
              {options.map((s) => (
                <SelectItem key={s} value={s}>
                  {STATUS_META[s].label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {list.isPending ? (
            <LoadingRows />
          ) : list.isError ? (
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          ) : list.data.items.length === 0 ? (
            <EmptyState title="No interviews" description="Nothing matches this view right now." />
          ) : (
            <>
              {/*
                Two presentations of the same list. A six-column table on a 375px phone
                scrolls sideways, which means the candidate's name and the Open button are
                never visible at the same time -- the two things someone is actually
                trying to connect. Below md each interview becomes a card instead, and the
                whole card is the link, so there is no small target to hit.

                Rendering both and hiding one is deliberate: a JS breakpoint check would
                render the wrong one first and flicker on load.
              */}
              <ul className="space-y-2 md:hidden" aria-label="Interviews">
                {list.data.items.map((i) => (
                  <li key={i.id}>
                    <Link
                      to={`/interviews/${i.id}`}
                      className="block rounded-md border p-3 transition-colors active:bg-accent"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <div className="truncate font-medium">{i.candidate_name}</div>
                          <div className="truncate font-mono text-xs text-muted-foreground">
                            {i.candidate_reference}
                          </div>
                        </div>
                        <StatusBadge status={i.status} />
                      </div>
                      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                        <span>Grade {i.candidate_grade ?? '—'}</span>
                        <span>Updated {formatDateTime(i.updated_at)}</span>
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
              {/* The Table primitive renders its own overflow wrapper, so hiding the
                  <table> alone would leave that wrapper behind. Hide the pair. */}
              <div className="hidden md:block">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Candidate</TableHead>
                    <TableHead>Grade</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Submitted</TableHead>
                    <TableHead>Updated</TableHead>
                    <TableHead className="sr-only">Open</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {list.data.items.map((i) => (
                    <TableRow key={i.id}>
                      <TableCell>
                        <div className="font-medium">{i.candidate_name}</div>
                        <div className="font-mono text-xs text-muted-foreground">{i.candidate_reference}</div>
                      </TableCell>
                      <TableCell>{i.candidate_grade ?? '—'}</TableCell>
                      <TableCell>
                        <StatusBadge status={i.status} />
                      </TableCell>
                      <TableCell>{formatDateTime(i.submitted_at)}</TableCell>
                      <TableCell className="text-muted-foreground">{formatDateTime(i.updated_at)}</TableCell>
                      <TableCell className="text-right">
                        <Button asChild variant="ghost" size="sm">
                          <Link to={`/interviews/${i.id}`}>Open</Link>
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              </div>
              <Pagination meta={list.data.meta} onPage={(s) => setParams({ ...(filter ? { status: filter } : {}), skip: String(s) })} />
            </>
          )}
        </CardContent>
      </Card>
    </>
  )
}
