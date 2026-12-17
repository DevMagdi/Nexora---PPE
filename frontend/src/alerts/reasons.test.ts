import { describe, expect, it } from "vitest"
import { hasReasonLabel, reasonLabel } from "./reasons"

describe("a failed alert is explained in Arabic", () => {
  it("translates every code the dispatcher can emit", () => {
    for (const code of [
      "no_template_for_language",
      "template_not_approved",
      "outside_service_window",
      "chat_not_found",
      "auth_failed",
      "rate_limited",
      "media_too_large",
      "network_error",
      "not_configured",
      "template_mismatch",
      "template_paused",
      "recipient_unreachable",
      "account_restricted",
      "handler_raised",
      "handler_failed",
      "violation_not_saved",
      "alert_queue_full",
    ]) {
      expect(hasReasonLabel(code)).toBe(true)
      const text = reasonLabel(code)
      expect(text.length).toBeGreaterThan(10)
      // Never the raw key, and never the channel's English.
      expect(text).not.toContain(code)
      expect(text).not.toMatch(/[a-z]{4,}/)
    }
  })

  it("says it does not know rather than showing a key nobody can read", () => {
    const text = reasonLabel("something_new_from_a_future_handler")
    expect(text).not.toContain("something_new_from_a_future_handler")
    expect(text).toContain("غير معروف")
  })
})
