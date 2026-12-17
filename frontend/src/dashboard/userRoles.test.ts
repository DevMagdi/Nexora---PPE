import { describe, expect, it } from "vitest"
import {
  FALLBACK_ROLES,
  activationSentence,
  assignableRoles,
  catalogueFallbackReason,
  createRoleOptions,
  deactivationSentence,
  normaliseRoles,
  resetSentence,
  roleChangeSentence,
  roleDescription,
  roleLabel,
  scopeLabel,
  scopeSentence,
  userCountLabel,
  userErrorMessage,
} from "./userRoles"
import type { RoleOption, Site } from "@/types"

const SITES: Site[] = [
  { id: 1, name: "مصنع الجيزة", kind: "factory", location: "الجيزة", created_at: "2026-12-17" },
  {
    id: 2,
    name: "ورشة الإسكندرية",
    kind: "workshop",
    location: "الإسكندرية",
    created_at: "2026-12-17",
  },
]

function httpError(status: number, detail?: string) {
  return Object.assign(new Error("request failed"), {
    isAxiosError: true,
    response: { status, data: detail === undefined ? {} : { detail } },
  })
}

describe("role catalogue", () => {
  it("falls back to the three roles the console ships with when the API has no catalogue", () => {
    expect(normaliseRoles(undefined).map((role) => role.key)).toEqual([
      "admin",
      "supervisor",
      "viewer",
    ])
    expect(normaliseRoles([])).toEqual(FALLBACK_ROLES)
  })

  it("uses a catalogue the API sends, in its order, without inventing roles", () => {
    const api: RoleOption[] = [
      { key: "admin", label_ar: "مدير النظام", label_en: "Administrator" },
      { key: "supervisor", label_ar: "مشرف السلامة", label_en: "Safety supervisor" },
      { key: "viewer", label_ar: "مشاهد", label_en: "Viewer" },
      { key: "auditor", label_ar: "مراجع", label_en: "Auditor", description_ar: "يقرأ السجلات." },
    ]
    const roles = normaliseRoles(api)
    expect(roles.map((role) => role.key)).toEqual(["admin", "supervisor", "viewer", "auditor"])
    expect(roleLabel(roles, "auditor")).toBe("مراجع")
    expect(roleDescription(roles, "auditor")).toBe("يقرأ السجلات.")
    expect(assignableRoles(roles).map((role) => role.key)).toEqual([
      "supervisor",
      "viewer",
      "auditor",
    ])
  })

  it("drops duplicates and blank keys, and keeps a label for every role", () => {
    const roles = normaliseRoles([
      { key: "admin", label_ar: "", label_en: "" },
      { key: "admin", label_ar: "مكرر", label_en: "duplicate" },
      { key: "  ", label_ar: "بلا مفتاح", label_en: "no key" },
      { key: "maintenance", label_ar: "", label_en: "Maintenance" },
    ])
    expect(roles.map((role) => role.key)).toEqual(["admin", "maintenance"])
    expect(roleLabel(roles, "admin")).toBe("admin")
    expect(roleLabel(roles, "maintenance")).toBe("maintenance")
  })

  it("offers the least privileged role first when creating an account", () => {
    const roles = normaliseRoles([
      { key: "admin", label_ar: "مدير النظام", label_en: "Administrator" },
      { key: "supervisor", label_ar: "مشرف السلامة", label_en: "Safety supervisor" },
      { key: "viewer", label_ar: "مشاهد", label_en: "Viewer" },
      { key: "auditor", label_ar: "مراجع", label_en: "Auditor" },
    ])
    expect(createRoleOptions(roles).map((role) => role.key)).toEqual([
      "viewer",
      "supervisor",
      "auditor",
    ])
    expect(createRoleOptions(normaliseRoles(undefined)).map((role) => role.key)).toEqual([
      "viewer",
      "supervisor",
    ])
  })

  it("keeps the administrator role even when the catalogue forgets it", () => {
    const roles = normaliseRoles([
      { key: "supervisor", label_ar: "مشرف السلامة", label_en: "Safety supervisor" },
    ])
    expect(roles[0].key).toBe("admin")
    expect(assignableRoles(roles).map((role) => role.key)).toEqual(["supervisor"])
  })

  it("shows an unknown role key as itself rather than an empty label", () => {
    expect(roleLabel(normaliseRoles(undefined), "auditor")).toBe("auditor")
    expect(roleDescription(normaliseRoles(undefined), "auditor")).toBe("")
  })

  it("never renders a blank role when the payload lost the field", () => {
    expect(roleLabel(normaliseRoles(undefined), "")).toBe("دور غير محدد")
    expect(roleLabel(normaliseRoles(undefined), "   ")).toBe("دور غير محدد")
  })
})

describe("confirmations name the person and the change", () => {
  const roles = normaliseRoles(undefined)

  it("states the old role, the new role and the session consequence", () => {
    const sentence = roleChangeSentence("shift.supervisor", "viewer", "supervisor", roles)
    expect(sentence).toContain("shift.supervisor")
    expect(sentence).toContain("مشاهد")
    expect(sentence).toContain("مشرف السلامة")
    expect(sentence).toContain("جلساته")
  })

  it("says deactivation stops access without deleting the account", () => {
    const sentence = deactivationSentence("line.a.supervisor")
    expect(sentence).toContain("line.a.supervisor")
    expect(sentence).toContain("لا تُحذف")
    expect(sentence).toContain("تفعيله")
  })

  it("says activation keeps the existing password", () => {
    expect(activationSentence("viewer.one")).toContain("بنفس كلمة المرور")
  })

  it("says a reset ends sessions and forces a change at next sign-in", () => {
    const sentence = resetSentence("viewer.one")
    expect(sentence).toContain("viewer.one")
    expect(sentence).toContain("جلسات")
    expect(sentence).toContain("أول دخول")
  })

  it("names the site a narrowed account is confined to", () => {
    expect(scopeSentence("viewer.one", 2, SITES)).toContain("ورشة الإسكندرية")
    expect(scopeSentence("viewer.one", null, SITES)).toContain("كل المواقع")
    expect(scopeSentence("viewer.one", 9, SITES)).toContain("موقع رقم 9")
  })
})

describe("site scope", () => {
  it("reads as every site when the account is not confined", () => {
    expect(scopeLabel(null, SITES)).toBe("كل المواقع")
    expect(scopeLabel(undefined, SITES)).toBe("كل المواقع")
    expect(scopeLabel(1, SITES)).toBe("مصنع الجيزة")
  })

  it("never shows an empty scope for a site that is no longer listed", () => {
    expect(scopeLabel(7, SITES)).toBe("موقع رقم 7")
  })
})

describe("Arabic counts", () => {
  it("uses the Arabic plural forms", () => {
    expect(userCountLabel(0)).toBe("لا توجد حسابات")
    expect(userCountLabel(1)).toBe("حساب واحد")
    expect(userCountLabel(2)).toBe("حسابان")
    expect(userCountLabel(3)).toBe("3 حسابات")
    expect(userCountLabel(10)).toBe("10 حسابات")
    expect(userCountLabel(11)).toBe("11 حسابًا")
    expect(userCountLabel(100)).toBe("100 حساب")
    expect(userCountLabel(102)).toBe("102 حساب")
    expect(userCountLabel(103)).toBe("103 حسابات")
    expect(userCountLabel(111)).toBe("111 حسابًا")
  })
})

describe("account errors speak Arabic", () => {
  it("maps the API's English detail to the reason an administrator can act on", () => {
    expect(userErrorMessage(httpError(409, "Username already exists"))).toContain(
      "اسم المستخدم مستخدم بالفعل",
    )
    expect(
      userErrorMessage(httpError(409, "At least one active administrator must remain")),
    ).toContain("مدير نشط")
    expect(
      userErrorMessage(httpError(400, "You cannot deactivate or demote your own admin account")),
    ).toContain("حسابك")
    expect(userErrorMessage(httpError(404, "User not found"))).toContain("لم يعد موجودًا")
    expect(userErrorMessage(httpError(403))).toContain("مدير نظام")
    expect(userErrorMessage(httpError(401, "Not authenticated"))).toContain("انتهت الجلسة")
    expect(userErrorMessage(httpError(401, "Not authenticated"))).not.toContain("Not authenticated")
  })

  it("keeps the server's own words when it rejects a value", () => {
    expect(userErrorMessage(httpError(422, "role: invalid"))).toContain("role: invalid")
  })

  it("falls back to the shared Arabic message instead of an English axios string", () => {
    const offline = Object.assign(new Error("Network Error"), { isAxiosError: true })
    expect(userErrorMessage(offline)).toContain("تعذّر الاتصال بالخادم")
  })
})

describe("catalogue availability", () => {
  it("treats an absent route as normal and any other failure as worth telling the admin", () => {
    expect(catalogueFallbackReason(null)).toBeNull()
    expect(catalogueFallbackReason(httpError(404))).toBe("missing")
    expect(catalogueFallbackReason(httpError(501))).toBe("missing")
    expect(catalogueFallbackReason(httpError(500))).toBe("failed")
    expect(catalogueFallbackReason(new Error("boom"))).toBe("failed")
  })
})
