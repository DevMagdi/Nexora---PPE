import { describe, expect, it } from "vitest"
import { detectionGate, detectionLabel, detectionSentence, gateAllows } from "./detection"

describe("what the console knows about the detector", () => {
  it("is off, with the server's reason, when the deployment says so", () => {
    const gate = detectionGate(
      { detection: { enabled: false, reason: "no runtime" } },
      false,
      false,
    )
    expect(gate).toEqual({ state: "off", reason: "no runtime" })
    expect(gateAllows(gate)).toBe(false)
  })

  it("is on only when the deployment said yes", () => {
    expect(gateAllows(detectionGate({ detection: { enabled: true } }, false, false))).toBe(true)
  })

  it("is checking while the answer is in flight, and unknown when the read failed", () => {
    expect(detectionGate(undefined, true, false).state).toBe("checking")
    expect(detectionGate(undefined, false, true).state).toBe("unknown")
    // Neither of those is permission to offer the work: a control that fails after the click
    // is the defect this replaces.
    expect(gateAllows(detectionGate(undefined, true, false))).toBe(false)
    expect(gateAllows(detectionGate(undefined, false, true))).toBe(false)
  })

  it("keeps a working feature on when an older API sends no detection field", () => {
    expect(detectionGate({}, false, false).state).toBe("on")
  })

  it("says what is missing and what happens when it arrives", () => {
    const off = detectionGate({ detection: { enabled: false } }, false, false)
    const analyse = detectionSentence(off, "analyse")
    expect(analyse).toContain("محرك الرصد")
    expect(analyse).toContain("عند تثبيت المحرك")
    expect(detectionSentence(off, "start")).toContain("لن يبدأ أي بث")
    expect(detectionLabel(off)).toBe("الرصد غير مُفعَّل")
    // An answer the console could not read is stated as that, not as a missing detector.
    expect(detectionSentence(detectionGate(undefined, false, true), "start")).toContain(
      "تعذّر التحقق",
    )
    expect(detectionLabel(detectionGate({ detection: { enabled: true } }, false, false))).toBeNull()
  })
})
