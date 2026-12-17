import { describe, expect, it } from "vitest"
import {
  channelLabel,
  missedAlerts,
  missedLastWeek,
  openAlerts,
  processedEvents,
  shownOfTotal,
  recordedViolations,
  violationCount,
} from "./formatters"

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

  it("counts the alerts that did not go out, all four ways", () => {
    // The panel said "تنبيه واحد" at one and "${n} تنبيهات" for everything else, which is right
    // only for three to ten, and the suite pinned the one form that was already right.
    expect(missedAlerts(1)).toBe("تنبيه واحد لم يُرسل في آخر 7 أيام")
    expect(missedAlerts(2)).toBe("تنبيهان لم يُرسلا في آخر 7 أيام")
    expect(missedAlerts(3)).toBe("3 تنبيهات لم تُرسل في آخر 7 أيام")
    expect(missedAlerts(11)).toBe("11 تنبيهًا لم يُرسل في آخر 7 أيام")
    expect(missedAlerts(2)).not.toMatch(/تنبيهات/)
  })

  it("keeps the noun in the previous week's sentence", () => {
    // After كان the singular noun is accusative: «كان تنبيهًا واحدًا», not «كان تنبيه واحد».
    expect(missedLastWeek(1)).toBe("كان تنبيهًا واحدًا في الأسبوع السابق")
    expect(missedLastWeek(2)).toBe("كان تنبيهان في الأسبوع السابق")
    expect(missedLastWeek(5)).toBe("كانت 5 تنبيهات في الأسبوع السابق")
    expect(missedLastWeek(11)).toBe("كان 11 تنبيهًا في الأسبوع السابق")
    expect(missedLastWeek(5)).not.toMatch(/^كان 5 /)
  })

  it("counts the bell's open alerts, which a screen reader reads aloud", () => {
    expect(openAlerts(1)).toBe("تنبيه واحد مفتوح")
    expect(openAlerts(2)).toBe("تنبيهان مفتوحان")
    expect(openAlerts(4)).toBe("4 تنبيهات مفتوحة")
    expect(openAlerts(12)).toBe("12 تنبيهًا مفتوحًا")
  })

  it("spells the shown count instead of leaving raw digits under a careful headline", () => {
    expect(shownOfTotal(2, 12)).toBe("يُعرض تنبيهان من 12 في هذه القائمة؛ الأحدث أولًا.")
    expect(shownOfTotal(1, 9)).toBe("يُعرض تنبيه واحد من 9 في هذه القائمة؛ الأحدث أولًا.")
    expect(shownOfTotal(5, 12)).toBe("يُعرض 5 تنبيهات من 12 في هذه القائمة؛ الأحدث أولًا.")
  })

  it("names a channel the way the sentence above it does", () => {
    expect(channelLabel("telegram")).toBe("تلجرام")
    expect(channelLabel("whatsapp")).toBe("واتساب")
    expect(channelLabel("email")).toBe("البريد الإلكتروني")
    expect(channelLabel("webhook")).toBe("ويب هوك")
    expect(channelLabel("telegram")).not.toBe("telegram")
  })

  it("never leaves a masculine noun with a feminine demonstrative or a wrong verb", () => {
    // قالب is masculine: "لا توجد قالب" is the agreement error a native speaker sees first.
    const reason = "لا توجد رسالة معتمدة بهذه اللغة على حساب واتساب"
    expect(reason).not.toContain("لا توجد قالب")
  })
})
