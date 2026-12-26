import { describe, expect, it } from "vitest"
import { startCountdown, tick } from "./countdown"

/**
 * The countdown is a display now, not a scheduler. The retry itself belongs to the read
 * (`shouldRetry` / `retryDelayMs` in lib/readFailure, asserted in lib/retryEngine.test.ts), so
 * the only thing these tests can prove is that the number on screen starts where the server said
 * and stops at zero. Nothing here can produce a request, which is the point.
 */
describe("the retry countdown", () => {
  it("starts at the server's own number", () => {
    expect(startCountdown({ kind: "unreadable", retryAfter: 5 })).toBe(5)
  })

  it("shows nothing for a refusal, a missing record, or no stated wait", () => {
    expect(startCountdown({ kind: "refused", retryAfter: 5 })).toBeNull()
    expect(startCountdown({ kind: "missing" })).toBeNull()
    expect(startCountdown({ kind: "unreadable" })).toBeNull()
    expect(startCountdown(null)).toBeNull()
  })

  it("ticks down to nothing and stays there", () => {
    let left: number | null = startCountdown({ kind: "unreadable", retryAfter: 3 })
    const seen: (number | null)[] = []
    for (let step = 0; step < 5; step += 1) {
      left = tick(left).left
      seen.push(left)
    }
    expect(seen).toEqual([2, 1, null, null, null])
  })

  it("shows nothing for a zero wait", () => {
    expect(tick(startCountdown({ kind: "unreadable", retryAfter: 0 }))).toEqual({ left: null })
  })
})
