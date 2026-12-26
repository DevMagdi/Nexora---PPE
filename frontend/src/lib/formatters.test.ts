import { describe, expect, it } from "vitest"
import {
  NEGATIVE_LABELS,
  RULE_LABEL,
  SITE_LABEL,
  classLabel,
  formatDate,
  normalizeLiveCounts,
  num,
  parseTs,
  violationLabel,
} from "@/lib/formatters"
import { resolveFrameUrl } from "@/lib/api"

describe("industrial vocabulary", () => {
  it("exposes only the five equipment rules and the site kinds", () => {
    expect(Object.keys(RULE_LABEL)).toEqual(["helmet", "vest", "gloves", "boots", "goggles"])
    expect(Object.keys(SITE_LABEL)).toEqual([
      "factory",
      "construction",
      "workshop",
      "warehouse",
      "industrial",
    ])
    expect(Object.keys(NEGATIVE_LABELS)).toHaveLength(5)
    expect(classLabel("NO-Boot")).toBe("بدون حذاء أمان")
    expect(classLabel("unexpected")).toBe("فئة غير مدعومة")
  })
})
describe("truthful telemetry", () => {
  it("ignores heartbeat and malformed messages", () => {
    for (const value of [null, undefined, "bad", { ping: true }, { unknown: 2 }])
      expect(normalizeLiveCounts(value)).toBeNull()
  })
  it("accepts only finite, nonnegative counts", () => {
    const counts = normalizeLiveCounts({
      person: 2,
      no_hardhat: 1,
      no_vest: -1,
      no_gloves: "8",
      no_boot: Number.NaN,
    })
    expect(counts?.person).toBe(2)
    expect(counts?.no_hardhat).toBe(1)
    expect(counts?.no_vest).toBe(0)
    expect(counts?.no_gloves).toBe(0)
    expect(counts?.no_boot).toBe(0)
  })
  it("never presents an unavailable count as zero", () => {
    expect(num(undefined)).toBe("—")
    expect(num(0)).toBe("0")
  })
})
describe("UTC timestamps and protected evidence", () => {
  it("interprets database timestamps as UTC without altering explicit zones", () => {
    expect(parseTs("2026-10-24T10:20:00").toISOString()).toBe("2026-10-24T10:20:00.000Z")
    expect(parseTs("2026-10-24T12:20:00+02:00").toISOString()).toBe("2026-10-24T10:20:00.000Z")
    expect(formatDate("bad")).toBe("—")
  })
  it("does not load arbitrary external evidence URLs", () => {
    expect(resolveFrameUrl("https://external.invalid/frames/evidence.jpg")).toBeNull()
    expect(resolveFrameUrl("/frames/../private")).toBeNull()
    expect(resolveFrameUrl("/frames/camera_1/event.jpg")).toBe("/frames/camera_1/event.jpg")
  })
})

describe("an event row names the event that happened", () => {
  it("gives each restricted-zone type its own words", () => {
    // These four rows were printed as «فئة غير مدعومة» on the events table, so an operator
    // reading EVT-00012 could not tell an authorised entry from an intrusion.
    expect(violationLabel("restricted_zone")).toBe("دخول منطقة محظورة")
    expect(violationLabel("restricted_zone_authorized")).toBe("دخول شخص مصرح")
    expect(violationLabel("restricted_zone_unauthorized")).toBe("دخول شخص غير مصرح")
    expect(violationLabel("restricted_zone_undetermined")).toBe("دخول — تعذّر تحديد التصريح")
    // The PPE rows keep the words they already had: this table is not the place to rename them.
    expect(violationLabel("NO-Hardhat")).toBe("بدون خوذة أمان")
    expect(violationLabel("NO-Safety Vest")).toBe("بدون سترة عاكسة")
  })

  it("keeps the detection-class fallback away from an event's type", () => {
    // The overview legend and the events table both label a row from its violation type.
    // classLabel() is for detection classes; asked for a violation type it still answers
    // «فئة غير مدعومة», which is exactly the sentence that must not appear on an event the
    // product recorded. The overview legend called it with the type, so a restricted-zone
    // entry was unsupported on the landing screen too.
    expect(classLabel("restricted_zone")).toBe("فئة غير مدعومة")
    expect(violationLabel("restricted_zone")).toBe("دخول منطقة محظورة")
  })

  it("prints a type it does not know as its own code, not as an unsupported class", () => {
    // «فئة غير مدعومة» claims the product cannot handle the event, which is a different and
    // worse statement than "this screen has no words for this code yet" - and the code is
    // something an operator can read back to support. The drift test beside the fixture is
    // what keeps this branch out of a shipped build.
    expect(violationLabel("restricted_zone_proposed")).toBe("restricted_zone_proposed")
    expect(violationLabel("restricted_zone_proposed")).not.toBe("فئة غير مدعومة")
  })
})
