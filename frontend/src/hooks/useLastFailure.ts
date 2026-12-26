import { useRef } from "react"
import { readFailure, type ReadFailure } from "@/lib/readFailure"

/**
 * The failure a read last reported, kept while the read is in flight.
 *
 * React Query drops a query back to `pending` when it refetches one that has no data, so
 * `readFailure(query.error)` goes null for the length of every retry. A screen that renders its
 * card from that value unmounts the card and mounts a fresh one when the retry fails, and the
 * fresh one starts its own countdown: one attempt becomes a request every few seconds, forever.
 * Keeping the last failure on screen while the answer is in flight is what makes the card - and
 * its countdown - survive the retry it asked for.
 */
export function useLastFailure(error: unknown): ReadFailure | null {
  const current = readFailure(error)
  const last = useRef<ReadFailure | null>(null)
  if (current) last.current = current
  else if (!error) last.current = null
  return current ?? last.current
}
