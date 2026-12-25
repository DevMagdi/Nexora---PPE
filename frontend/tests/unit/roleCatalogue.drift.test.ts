import { readFileSync, readdirSync } from "node:fs"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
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

/**
 * The console ranked roles with its own copy of the level table until this was fixed, so a
 * level changed in `app/core/roles.py` left it offering a close button the API refused. The
 * catalogue is the only place the numbers come from now, and these two checks keep it that way.
 */
function sourceFiles(directory: string): string[] {
  const found: string[] = []
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name)
    if (entry.isDirectory()) found.push(...sourceFiles(path))
    else if (/\.(ts|tsx)$/.test(entry.name)) found.push(path)
  }
  return found
}

describe("the levels the console ranks with", () => {
  it("come from the server, one per role", () => {
    for (const role of catalogue.roles) {
      expect(typeof role.level, role.key).toBe("number")
    }
    const levels = catalogue.roles.map((role) => role.level)
    expect(new Set(levels).size, "two roles share a level").toBe(levels.length)
  })

  it("are never kept in a second table inside the console", () => {
    const root = fileURLToPath(new URL("../../src", import.meta.url))
    const offenders = sourceFiles(root).filter((file) =>
      /ROLE_LEVELS/.test(readFileSync(file, "utf8")),
    )
    expect(offenders).toEqual([])
  })
})
