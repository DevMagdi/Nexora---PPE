import { describe, expect, it } from "vitest"
import catalogue from "../fixtures/role-catalogue.json"
import { ROLE_CAPABILITIES } from "@/lib/capabilities"
import { USER_ROLES } from "@/types"

/**
 * The console cannot import roles.py, so it keeps two copies of the roles: the union that types
 * a signed-in account, and the capability fallback for a cached response with no capabilities.
 * The fixture beside this file is exported from the server (scripts/export_role_catalogue.py,
 * kept current by tests/unit/test_role_catalogue_drift.py). These tests compare the copies with
 * it, so a role or a capability added on the server fails here instead of drifting.
 */
describe("the console's copies of the role catalogue", () => {
  it("names exactly the roles the server serves", () => {
    expect([...USER_ROLES]).toEqual(catalogue.roles.map((role) => role.key))
  })

  it("grants each role exactly the capabilities the server grants", () => {
    for (const role of catalogue.roles) {
      const granted = [...(ROLE_CAPABILITIES[role.key] ?? [])].sort()
      expect(granted, role.key).toEqual(
        catalogue.capabilities[role.key as keyof typeof catalogue.capabilities],
      )
    }
  })

  it("keeps no capability fallback for a role the server does not have", () => {
    const known = catalogue.roles.map((role) => role.key).sort()
    expect(Object.keys(ROLE_CAPABILITIES).sort()).toEqual(known)
  })
})
