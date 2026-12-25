import { describe, expect, it } from "vitest"
import { canDo, capabilitiesOf } from "./capabilities"

describe("capabilities come from the server, not from a role name comparison", () => {
  it("uses what the server said, even for a role the screens have never heard of", () => {
    const user = { role: "hse_officer" as const, capabilities: ["view_reports"] }
    expect(capabilitiesOf(user)).toEqual(["view_reports"])
    expect(canDo(user, "view_reports")).toBe(true)
    // The role name says nothing on its own: the server's list is the authority.
    expect(canDo(user, "manage_cameras")).toBe(false)
  })

  it("falls back to the role table only when the server sent no list", () => {
    // The fallback exists for a cached session from before the server sent capabilities. Its
    // entries are the server's own table - exported to tests/fixtures/role-catalogue.json and
    // compared entry by entry by the drift test - so these assertions are the server's rules,
    // not the console's opinion: a viewer may watch, a contractor user reads the record and
    // resolves nothing, and only an administrator hands out accounts.
    expect(canDo({ role: "viewer" }, "view_live")).toBe(true)
    expect(canDo({ role: "viewer" }, "view_violations")).toBe(false)
    expect(canDo({ role: "contractor_user" }, "view_violations")).toBe(true)
    expect(canDo({ role: "contractor_user" }, "resolve_violations")).toBe(false)
    expect(canDo({ role: "site_admin" }, "manage_users")).toBe(true)
    expect(canDo({ role: "hse_officer" }, "manage_users")).toBe(false)
  })
})
