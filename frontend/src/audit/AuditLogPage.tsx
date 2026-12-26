import { useMemo, useRef, useState } from "react"
import { useInfiniteQuery, useQuery } from "@tanstack/react-query"
import { ErrorPanel, Loading } from "@/components/Feedback"
import AuditLogView from "@/audit/AuditLogView"
import { EMPTY_FILTERS, type AuditFilters } from "@/audit/filters"
import { getAuditLog, getAuditVerdict, getUsers } from "@/lib/api"
import type { AuditLogEntry } from "@/types"

/** The route's own maximum. One page is 200 rows; the screen says how many it holds. */
const PAGE_SIZE = 200

/**
 * The audit screen's data.
 *
 * The trail and the verdict are two reads on purpose: a verifier that fails or is slow must not
 * take the record down with it, and a record that is empty must not be read as "the chain is
 * fine". The trail is paged oldest-backwards, because a reader starts at the newest event and
 * walks back; the pages are deduplicated by id, since a trail that grows while it is being read
 * shifts the offset.
 */
export default function AuditLogPage({ canResolveNames }: { canResolveNames: boolean }) {
  const [filters, setFilters] = useState<AuditFilters>(EMPTY_FILTERS)
  const trail = useInfiniteQuery({
    queryKey: ["audit-log"],
    queryFn: ({ pageParam }) => getAuditLog({ page: pageParam, page_size: PAGE_SIZE }),
    initialPageParam: 1,
    getNextPageParam: (last, pages) =>
      last.entries.length < PAGE_SIZE ? undefined : pages.length + 1,
  })
  // A recompute, not a refetch: the retry button must not be answered by the same cached
  // verdict it is retrying.
  const deep = useRef(false)
  // What the last retry actually did. A retry inside the server's ten-second floor is answered
  // with the verdict already on screen, and the button has to say that rather than let a reused
  // answer pass for a fresh walk.
  const [retryNote, setRetryNote] = useState<string | null>(null)
  const verdict = useQuery({
    queryKey: ["audit-verdict"],
    queryFn: () => getAuditVerdict(deep.current),
    // The server caches the verdict for a minute and stamps it, so a fresh screen asks once and
    // shows when the answer was computed.
    staleTime: 0,
    retry: 1,
  })
  // Names are a courtesy, not the record: an auditor reads the trail without the account list,
  // and the screen then names an actor by id rather than by a guess.
  const users = useQuery({
    queryKey: ["users"],
    queryFn: getUsers,
    enabled: canResolveNames,
    staleTime: 5 * 60_000,
  })
  const actorNames = useMemo(() => {
    const map: Record<number, string> = {}
    for (const user of users.data ?? []) map[user.id] = user.username
    return map
  }, [users.data])
  const entries = useMemo(() => {
    const seen = new Set<number>()
    const rows: AuditLogEntry[] = []
    for (const page of trail.data?.pages ?? [])
      for (const entry of page.entries) {
        if (seen.has(entry.id)) continue
        seen.add(entry.id)
        rows.push(entry)
      }
    return rows
  }, [trail.data])

  if (trail.isPending) return <Loading />
  if (trail.isError) return <ErrorPanel error={trail.error} retry={() => void trail.refetch()} />
  const first = trail.data?.pages[0]
  return (
    <AuditLogView
      entries={entries}
      scope={first?.scope ?? null}
      note={first?.note ?? null}
      filters={filters}
      onFilters={setFilters}
      actorNames={actorNames}
      verdict={verdict.data ?? null}
      verdictPending={verdict.isPending}
      verdictError={verdict.isError ? verdict.error : null}
      verdictRetrying={verdict.isFetching}
      verdictRetryNote={retryNote}
      onRetryVerdict={() => {
        deep.current = true
        setRetryNote(null)
        void verdict
          .refetch()
          .then((result) => {
            if (result.data?.cached)
              setRetryNote(
                "أُعيد الفحص من النتيجة المحفوظة: لا يبدأ فحص جديد قبل 10 ثوانٍ من آخر فحص.",
              )
          })
          .finally(() => {
            deep.current = false
          })
      }}
      loadingOlder={trail.isFetchingNextPage}
      hasMore={trail.hasNextPage}
      onLoadOlder={() => void trail.fetchNextPage()}
    />
  )
}
