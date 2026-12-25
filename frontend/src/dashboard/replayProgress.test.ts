import { describe, expect, it } from "vitest"
import { replayEstimate, replayProgress } from "./replayProgress"

describe("how far a file replay has got", () => {
  it("says nothing at all for a live camera, which has no last frame", () => {
    expect(replayProgress({ frames_analysed: null, frames_total: null })).toBeNull()
    // Absent is not zero: an API that does not report the counts gets no bar either.
    expect(replayProgress({})).toBeNull()
    // A half-answer is a guess dressed as a measurement.
    expect(replayProgress({ frames_analysed: 12 })).toBeNull()
    expect(replayProgress({ frames_total: 480 })).toBeNull()
    expect(replayProgress({ frames_analysed: 0, frames_total: 0 })).toBeNull()
  })

  it("reads a stopped clip as k of N, not as done", () => {
    const progress = replayProgress({ frames_analysed: 12, frames_total: 480 })
    expect(progress).not.toBeNull()
    expect(progress?.complete).toBe(false)
    expect(progress?.percent).toBe(3)
    expect(progress?.sentence).toContain("12")
    expect(progress?.sentence).toContain("480")
    expect(progress?.sentence).toContain("لم يكتمل")
    expect(progress?.sentence).not.toContain("اكتمل تحليل المقطع")
  })

  it("only claims completion when the worker reached the last frame", () => {
    const done = replayProgress({ frames_analysed: 480, frames_total: 480 })
    expect(done?.complete).toBe(true)
    expect(done?.percent).toBe(100)
    expect(done?.sentence).toContain("اكتمل تحليل المقطع")
  })

  it("clamps a worker that reports past the end or below zero", () => {
    expect(replayProgress({ frames_analysed: 500, frames_total: 480 })?.percent).toBe(100)
    expect(replayProgress({ frames_analysed: -5, frames_total: 480 })?.percent).toBe(0)
  })
})

describe("the estimate before the upload starts", () => {
  it("is computed from the file's duration and its own frame rate", () => {
    const estimate = replayEstimate(60, 8)
    expect(estimate?.frames).toBe(480)
    expect(estimate?.rough).toBe(false)
    expect(estimate?.sentence).toContain("480")
    expect(estimate?.sentence).toContain("تقدير")
    // An estimate, not a promise: the sentence says the server may differ.
    expect(estimate?.sentence).toContain("قد يختلف")
  })

  it("says the number is rough when the frame rate could not be read", () => {
    const estimate = replayEstimate(60, null)
    expect(estimate?.rough).toBe(true)
    expect(estimate?.frames).toBe(1800)
    expect(estimate?.sentence).toContain("تقدير خشن")
    expect(estimate?.sentence).not.toContain("قد يختلف عمّا يعالجه الخادم")
  })

  it("gives no number when the duration is unknown", () => {
    expect(replayEstimate(null, 25)).toBeNull()
    expect(replayEstimate(0, 25)).toBeNull()
    expect(replayEstimate(Number.NaN, 25)).toBeNull()
  })
})
