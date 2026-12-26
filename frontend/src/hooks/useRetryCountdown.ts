import { useCallback, useEffect, useState } from "react"
import { startCountdown, tick } from "@/lib/countdown"
import type { ReadFailure } from "@/lib/readFailure"

/**
 * The server's own wait, kept on screen.
 *
 * One attempt, at the Retry-After the response named, with the seconds counting down where the
 * reader can see them. The rules live in `lib/countdown` so the tick and the single fire can be
 * tested; this hook only owns the timer. The card remounts when the failure changes, so a new
 * answer starts its own wait instead of inheriting the old one.
 */
export function useRetryCountdown(failure: ReadFailure | null | undefined, enabled = true) {
  const [left, setLeft] = useState<number | null>(enabled ? startCountdown(failure) : null)
  useEffect(() => {
    if (left === null) return
    const timer = setTimeout(() => {
      setLeft(tick(left).left)
    }, 1_000)
    return () => clearTimeout(timer)
  }, [left])

  // Nothing here can request anything: the read keeps the retry, this only shows its number.
  const dismiss = useCallback(() => setLeft(null), [])

  return { secondsLeft: left, dismiss }
}
