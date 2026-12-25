import { describe, expect, it } from "vitest"
import {
  missingZone,
  roleNeedsSite,
  roleNeedsZone,
  zoneConfigError,
  zoneRequirementKnown,
  zoneSentence,
} from "./userRoles"
import type { PermissionTable, RoleOption } from "@/types"

const catalogue: RoleOption[] = [
  { key: "hse_officer", label_ar: "مسؤول السلامة (HSE)", level: 50 },
  { key: "site_supervisor", label_ar: "مشرف الموقع", level: 40 },
  { key: "auditor", label_ar: "مدقق", level: 55 },
]

/** What the server's permission table publishes: the scope each role needs. */
const table: PermissionTable = {
  roles: [
    { role: "hse_officer", label: "HSE officer", scope: "site_zone", level: 50, capabilities: [] },
    { role: "site_supervisor", label: "Supervisor", scope: "site", level: 40, capabilities: [] },
    { role: "auditor", label: "Auditor", scope: "site", level: 55, capabilities: [] },
  ],
}

describe("which roles cannot exist without a zone", () => {
  it("reads the server's scope when the catalogue does not carry the flag", () => {
    expect(roleNeedsZone("hse_officer", catalogue, table)).toBe(true)
    expect(roleNeedsZone("site_supervisor", catalogue, table)).toBe(false)
  })

  it("lets the catalogue's own flag win when it carries one", () => {
    const declared: RoleOption[] = [
      { key: "hse_officer", label_ar: "مسؤول", level: 50, requires_zone: false },
    ]
    expect(roleNeedsZone("hse_officer", declared, table)).toBe(false)
  })

  it("does not guess for a role neither source named", () => {
    expect(roleNeedsZone("contractor_user", catalogue, table)).toBeNull()
    // Unknown is not a configuration error: the screen says the check is unavailable instead.
    expect(missingZone({ role: "contractor_user", zone: null }, catalogue, table)).toBe(false)
    expect(zoneRequirementKnown(catalogue, table)).toBe(true)
    expect(zoneRequirementKnown([], undefined)).toBe(false)
  })

  it("finds the account whose role needs a zone and has none", () => {
    expect(missingZone({ role: "hse_officer", zone: null }, catalogue, table)).toBe(true)
    expect(missingZone({ role: "hse_officer", zone: "  " }, catalogue, table)).toBe(true)
    expect(missingZone({ role: "hse_officer", zone: "خط التعبئة" }, catalogue, table)).toBe(false)
    // A supervisor needs a site, not a zone: an empty zone is not an error on that row.
    expect(missingZone({ role: "site_supervisor", zone: null }, catalogue, table)).toBe(false)
  })

  it("says what the account cannot see and where to fix it", () => {
    const sentence = zoneConfigError("demo-hse_officer", "مسؤول السلامة (HSE)")
    expect(sentence).toContain("demo-hse_officer")
    expect(sentence).toContain("لا يرى هذا الحساب أي مخالفة")
    expect(sentence).toContain("طابوره فارغًا")
    expect(sentence).toContain("عمود «النطاق»")
    expect(zoneSentence("demo-hse_officer", "خط التعبئة")).toContain("خط التعبئة")
  })

  it("knows which roles cannot be created without a site", () => {
    expect(roleNeedsSite("hse_officer", catalogue, table)).toBe(true)
    expect(roleNeedsSite("site_supervisor", catalogue, table)).toBe(true)
    expect(roleNeedsSite("unknown_role", catalogue, table)).toBe(false)
  })
})
