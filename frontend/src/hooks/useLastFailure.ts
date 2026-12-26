import { useRef } from "react"
import { readFailure, type ReadFailure } from "@/lib/readFailure"

/**
 * The failure a read last reported, kept until the read actually succeeds.
 *
 * Two things clear a query's error while the screen still needs to know it failed: React Query
 * drops the query back to `pending` when it refetches one with no data, and it keeps retrying on
 * the API's Retry-After. Rendering from `readFailure(query.error)` alone therefore shows a
 * spinner while the retry runs, and the person waits five seconds to be told what already
 * happened. The failure is kept until the read succeeds, so the screen says which read it lost
 * from the first failed attempt onward, while the retry carries on underneath.
 */
export function useLastFailure(error: unknown, succeeded: boolean): ReadFailure | null {
  const current = readFailure(error)
  const last = useRef<ReadFailure | null>(null)
  if (current) last.current = current
  else if (succeeded) last.current = null
  return current ?? last.current
}
