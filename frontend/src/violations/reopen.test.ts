import { describe, expect, it } from "vitest"
import {
  MIN_REOPEN_REASON,
  closureCycles,
  closureCyclesText,
  reopenReady,
  reopenReasonText,
  reopenTrailText,
} from "./reopen"
import type { Violation } from "@/types"

const base: Violation = {
  id: 7,
  camera_id: 1,
  violation_type: "NO-Hardhat",
  zone: null,
  confidence: 0.9,
  timestamp: "2026-12-25T04:00:00Z",
  resolved_at: null,
  is_resolved: false,
  frame_path: null,
  frame_url: null,
  status: "open",
}

describe("the reason a reopen requires", () => {
  it("is the server's own minimum, not a number the console made up", () => {
    // ViolationReopenRequest refuses anything shorter than three characters, so a form that
    // accepted two would submit a request the API rejects.
    expect(MIN_REOPEN_REASON).toBe(3)
    expect(reopenReady("")).toBe(false)
    expect(reopenReady("  ")).toBe(false)
    expect(reopenReady("اب")).toBe(false)
    expect(reopenReady("خطأ")).toBe(true)
  })

  it("measures the words, not the spaces around them", () => {
    expect(reopenReady("  خطأ  ")).toBe(true)
    expect(reopenReady("   ا   ")).toBe(false)
  })
})

describe("what a reopened row says", () => {
  it("names the person who sent it back and when", () => {
    const text = reopenTrailText({
      ...base,
      reopened_at: "2026-12-25T06:30:00Z",
      reopened_by: 3,
      reopened_by_name: "مشرف الوردية",
    })
    expect(text).toContain("أُعيد فتحه بواسطة مشرف الوردية")
  })

  it("uses the id when the server sent no name", () => {
    const text = reopenTrailText({ ...base, reopened_at: "2026-12-25T06:30:00Z", reopened_by: 9 })
    expect(text).toContain("#9")
  })

  it("says nothing at all about a row that was never reopened", () => {
    expect(reopenTrailText(base)).toBe("")
    expect(reopenReasonText(base)).toBe("")
  })

  it("repeats the reason the reopen was made with", () => {
    expect(reopenReasonText({ ...base, reopen_reason: "  الخوذة لم تُحضر  " })).toBe(
      "سبب إعادة الفتح: الخوذة لم تُحضر",
    )
  })
})

describe("how many closures a row has been through", () => {
  it("counts the history the server kept", () => {
    expect(closureCycles(base)).toBe(0)
    expect(closureCyclesText(base)).toBe("")
    expect(
      closureCyclesText({
        ...base,
        closure_history: [{ resolved_at: "2026-12-24T00:00:00Z", action_taken: "أ" }],
      }),
    ).toBe("له إغلاق سابق واحد")
    expect(closureCyclesText({ ...base, closure_history: [{}, {}] })).toBe("له إغلاقان سابقان")
    expect(closureCyclesText({ ...base, closure_history: [{}, {}, {}] })).toBe("له 3 إغلاقات سابقة")
  })
})
