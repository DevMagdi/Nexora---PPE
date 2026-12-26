import { describe, expect, it } from "vitest"
import { degradedScope } from "./degradedScope"
import type { ReadFailure } from "@/lib/readFailure"

const unreadable: ReadFailure = {
  kind: "unreadable",
  reason: "unreadable",
  detail: "The database is answering, but it could not serve this read",
  resource: "violations",
  retryAfter: 5,
}

describe("the opening line of a degraded overview", () => {
  it("promises the violation log only when the violation log was read", () => {
    // The defect: this screen printed «الأرقام أدناه تُقرأ من سجل المخالفات ... وهي أرقام حقيقية»
    // over event tiles that already said «غير متاح الآن», so the one line meant to say what to
    // trust promised a source the page did not have.
    const line = degradedScope({ violations: unreadable })
    expect(line).not.toContain("وهي أرقام حقيقية")
    expect(line).toContain("سجل المخالفات غير مقروء الآن")
    expect(line).toContain("غير متاحة")
    // The list that did read is still named as readable, because it is.
    expect(line).toContain("قائمة المواقع تُقرأ مباشرة")
  })

  it("says both are unreadable when both are", () => {
    const line = degradedScope({
      violations: unreadable,
      sites: { ...unreadable, kind: "offline" },
    })
    expect(line).toContain("سجل المخالفات وقائمة المواقع غير مقروءين الآن")
    expect(line).not.toContain("وهي أرقام حقيقية")
  })

  it("names only the site list when only the site list failed", () => {
    const line = degradedScope({ sites: { ...unreadable, kind: "refused" } })
    expect(line).toContain("قائمة المواقع غير مقروءة الآن")
    expect(line).toContain("أرقام سجل المخالفات تُقرأ منه مباشرة")
    expect(line).not.toContain("وهي أرقام حقيقية")
  })

  it("keeps the promise when both reads worked", () => {
    const line = degradedScope({})
    expect(line).toContain("وهي أرقام حقيقية")
    expect(line).toContain("سجل المخالفات وقائمة المواقع")
  })
})
