import { describe, expect, it } from "vitest"
import { canDo, capabilitiesOf } from "./capabilities"

describe("capabilities come from the server, not from a role name comparison", () => {
  it("uses what the server said, even for a role the screens have never heard of", () => {
    const user = { role: "hse" as const, capabilities: ["view_reports"] }
    expect(capabilitiesOf(user)).toEqual(["view_reports"])
    expect(canDo(user, "view_reports")).toBe(true)
    // The role name says nothing on its own: the server's list is the authority.
    expect(canDo(user, "manage_cameras")).toBe(false)
  })

  it("falls back to the role table only when the server sent no list", () => {
    expect(canDo({ role: "contractor" }, "view_violations")).toBe(true)
    expect(canDo({ role: "contractor" }, "resolve_violations")).toBe(false)
    expect(canDo({ role: "site_manager" }, "view_reports")).toBe(true)
    expect(canDo({ role: "site_manager" }, "manage_users")).toBe(false)
  })
})
