import { describe, expect, it } from "vitest"
import { windowProblem } from "./zoneWindow"

const days = [7, 1, 2, 3, 4, 5, 6]

describe("the window the zone form refuses to send", () => {
  it("states the missing weekday itself instead of leaving it to a 422", () => {
    // The server answers «An hours window needs at least one day» in English, after the
    // request, and nothing is saved. The operator who had just drawn the polygon had to work
    // out from that sentence that a day had to be ticked.
    expect(windowProblem({ mode: "hours", days: [], start: "03:00", end: "03:30" })).toBe(
      "اختر يومًا واحدًا على الأقل، أو اجعل المنطقة محظورة على مدار اليوم.",
    )
  })

  it("covers the rest of the family the same server refuses", () => {
    // A form that can state one rule should state the rules it shares a shape with: meeting
    // them one 422 at a time is the defect, not the day list alone.
    expect(windowProblem({ mode: "hours", days, start: "", end: "03:30" })).toBe(
      "حدّد وقت البداية ووقت النهاية، أو اجعل المنطقة على مدار اليوم.",
    )
    expect(windowProblem({ mode: "hours", days, start: "03:00", end: "" })).toBe(
      "حدّد وقت البداية ووقت النهاية، أو اجعل المنطقة على مدار اليوم.",
    )
    expect(windowProblem({ mode: "hours", days, start: "03:00", end: "03:00" })).toContain(
      "البداية والنهاية نفس الدقيقة",
    )
  })

  it("accepts a night window, because an end before the start runs past midnight", () => {
    // 22:00 to 06:00 is the shape a night shift needs. Refusing it here would be the form
    // inventing a rule the server does not have, and the zone would be drawn all day instead.
    expect(windowProblem({ mode: "hours", days, start: "22:00", end: "06:00" })).toBeNull()
    expect(windowProblem({ mode: "hours", days, start: "03:00", end: "03:30" })).toBeNull()
  })

  it("says nothing about a zone armed round the clock, which carries no hours", () => {
    expect(windowProblem({ mode: "always", days: [], start: "", end: "" })).toBeNull()
  })
})
