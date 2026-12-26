import type { ReadFailure } from "@/lib/readFailure"

/**
 * The countdown's whole behaviour, without a clock: the hook owns the timer, this owns the rules.
 *
 * Two things here are the ones that go wrong in a component: firing more than once (a strict-mode
 * double effect, or a zero wait), and scheduling anything at all for a refusal. Both are decided
 * in `startCountdown` and `tick`, so a test can pin them without a DOM.
 */
export function startCountdown(failure: ReadFailure | null | undefined): number | null {
  if (!failure) return null
  // A refusal, or a record that is not there, is a stable answer: no queue to wait in.
  if (failure.kind === "refused" || failure.kind === "missing") return null
  if (failure.retryAfter === undefined) return null
  return Math.max(0, Math.round(failure.retryAfter))
}

export interface Tick {
  /** What the countdown shows next, or null when it is over. */
  left: number | null
}

/**
 * One second later. The countdown only shows the wait the read is keeping; it schedules nothing.
 *
 * The retry itself belongs to the query (`shouldRetry` / `retryDelayMs`), so no card can produce
 * a request by mounting, remounting or ticking.
 */
export function tick(left: number | null): Tick {
  if (left === null) return { left: null }
  if (left <= 1) return { left: null }
  return { left: left - 1 }
}
