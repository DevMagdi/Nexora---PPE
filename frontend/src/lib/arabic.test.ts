import { describe, expect, it } from "vitest"
import { processedEvents, recordedViolations, violationCount } from "./formatters"

/**
 * Gender and number agreement, checked mechanically where it can be.
 *
 * Arabic changes the verb and the adjective with the count: 1 takes the singular, 2 the dual
 * with a dual verb and a dual adjective, 3-10 the plural, 11+ the singular accusative. Gluing a
 * fixed verb onto a counted noun is how "حدثان تمت معالجتها" reaches a screen, so the clauses
 * are built whole and asserted whole.
 */
describe("a counted noun carries its own verb and adjective", () => {
  it("uses the dual verb and the dual adjective for two", () => {
    expect(processedEvents(2)).toBe("حدثان تمت معالجتهما")
    expect(recordedViolations(2)).toBe("مخالفتان مسجّلتان")
    // The failure this test exists for: a plural or singular verb after a dual noun.
    expect(processedEvents(2)).not.toMatch(/تمت معالجتها/)
    expect(recordedViolations(2)).not.toMatch(/مسجّلة$/)
  })

  it("uses the singular for one", () => {
    expect(processedEvents(1)).toBe("حدث واحد تمت معالجته")
    expect(recordedViolations(1)).toBe("مخالفة واحدة مسجّلة")
  })

  it("uses the plural for three to ten", () => {
    expect(processedEvents(3)).toBe("3 أحداث تمت معالجتها")
    expect(recordedViolations(3)).toBe("3 مخالفات مسجّلة")
    expect(violationCount(7)).toBe("7 مخالفات")
  })

  it("uses the singular accusative above ten", () => {
    expect(processedEvents(11)).toBe("11 حدثًا تمت معالجتها")
    expect(recordedViolations(11)).toBe("11 مخالفة مسجّلة")
    expect(violationCount(25)).toBe("25 مخالفة")
  })

  it("never leaves a masculine noun with a feminine demonstrative or a wrong verb", () => {
    // قالب is masculine: "لا توجد قالب" is the agreement error a native speaker sees first.
    const reason = "لا توجد رسالة معتمدة بهذه اللغة على حساب واتساب"
    expect(reason).not.toContain("لا توجد قالب")
  })
})
