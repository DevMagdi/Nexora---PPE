import { describe, expect, it } from "vitest"
import {
  activationSentence,
  assignableRoles,
  canEditAccount,
  catalogueFallbackReason,
  catalogueIsBroken,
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
  it("serves an empty catalogue rather than a remembered one", () => {
    // A three-role list served silently under a stale name is a screen that lies about what the
    // installation has. No answer yet, and no catalogue, both mean no roles.
    expect(normaliseRoles(undefined)).toEqual([])
    expect(normaliseRoles([])).toEqual([])
  })

  it("uses a catalogue the API sends, in its order, without inventing roles", () => {
    const api: RoleOption[] = [
      { key: "admin", label_ar: "مدير النظام", label_en: "Administrator" },
      { key: "supervisor", label_ar: "مشرف الموقع", label_en: "Safety supervisor" },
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

  it("offers the least privileged role first, by the level the server publishes", () => {
    // The rule, in one line: sort ascending by `level`, the number the server publishes for
    // each role, and never offer one it marks unassignable. The console keeps no ranking of
    // its own - it used to, and a role added on the server then sorted wherever the console
    // happened to put it.
    const roles = normaliseRoles([
      { key: "site_supervisor", label_ar: "مشرف الموقع", level: 40, assignable: true },
      { key: "auditor", label_ar: "مراجع", level: 55, assignable: true },
      { key: "viewer", label_ar: "مشاهد", level: 20, assignable: true },
      { key: "platform_admin", label_ar: "مدير المنصة", level: 100, assignable: false },
    ])
    expect(createRoleOptions(roles).map((role) => role.key)).toEqual([
      "viewer",
      "site_supervisor",
      "auditor",
    ])
    // Nothing to offer before the catalogue answers: an empty list, not a guessed one.
    expect(createRoleOptions(normaliseRoles(undefined))).toEqual([])
  })

  it("keeps the catalogue's own order for a role with no published level", () => {
    // Every role the server serves carries a level. A cached catalogue from before that field
    // existed carries none, and the console must not invent a ranking for it: equal weight
    // means the order the catalogue arrived in.
    const roles = normaliseRoles([
      { key: "site_supervisor", label_ar: "مشرف الموقع", assignable: true },
      { key: "viewer", label_ar: "مشاهد", assignable: true },
    ])
    expect(createRoleOptions(roles).map((role) => role.key)).toEqual(["site_supervisor", "viewer"])
  })

  it("reads the wrapped payload the real route answers with", () => {
    const roles = normaliseRoles({
      roles: [
        { key: "admin", label_ar: "مدير النظام", assignable: false },
        { key: "supervisor", label_ar: "مشرف الموقع", assignable: true },
        { key: "hse", label_ar: "مسؤول السلامة (HSE)", assignable: true },
      ],
    })
    expect(roles.map((role) => role.key)).toEqual(["admin", "supervisor", "hse"])
    // The server's flag decides what may be handed out, not the console's own opinion.
    expect(assignableRoles(roles).map((role) => role.key)).toEqual(["supervisor", "hse"])
  })

  it("falls back to excluding the administrator when the catalogue is silent", () => {
    const roles = normaliseRoles([
      { key: "admin", label_ar: "مدير النظام" },
      { key: "supervisor", label_ar: "مشرف الموقع" },
    ])
    expect(assignableRoles(roles).map((role) => role.key)).toEqual(["supervisor"])
  })

  it("takes a catalogue that carries only the key and the Arabic name", () => {
    // The shape the roles table actually holds: no English name, no description.
    const roles = normaliseRoles([
      { key: "admin", label_ar: "مدير النظام" },
      { key: "hse", label_ar: "مسؤول السلامة (HSE)" },
      { key: "site_manager", label_ar: "مدير المصنع" },
    ])
    expect(roles.map((role) => role.key)).toEqual(["admin", "hse", "site_manager"])
    expect(roleLabel(roles, "hse")).toBe("مسؤول السلامة (HSE)")
    // No invented English name: an empty one is what hides the field in the legend.
    expect(roles.find((role) => role.key === "hse")?.label_en).toBe("")
    expect(roleDescription(roles, "hse")).toBe("")
  })

  it("judges the wrapped payload by the list inside it", () => {
    expect(catalogueIsBroken(undefined)).toBe(false)
    expect(catalogueIsBroken([])).toBe(false)
    expect(catalogueIsBroken({ roles: [] })).toBe(false)
    expect(catalogueIsBroken("<html>oops</html>")).toBe(true)
    expect(catalogueIsBroken({ nope: 1 })).toBe(true)
  })

  it("returns nothing instead of throwing when the catalogue is not a list at all", () => {
    for (const broken of [{ roles: [] }, "<html></html>", null, undefined, 42])
      expect(normaliseRoles(broken)).toEqual([])
  })

  it("does not invent the administrator when the catalogue leaves it out", () => {
    // The catalogue is the whole truth about what exists; adding a role here would be the
    // console answering a question it asked the server.
    const roles = normaliseRoles([
      { key: "supervisor", label_ar: "مشرف الموقع", label_en: "Site supervisor" },
    ])
    expect(roles.map((role) => role.key)).toEqual(["supervisor"])
    expect(assignableRoles(roles).map((role) => role.key)).toEqual(["supervisor"])
  })

  it("shows an unknown role key as itself rather than an empty label", () => {
    expect(roleLabel(normaliseRoles(undefined), "auditor")).toBe("auditor")
    expect(roleDescription(normaliseRoles(undefined), "auditor")).toBe("")
  })

  it("never renders a blank role when the payload lost the field", () => {
    const roles = normaliseRoles(undefined)
    for (const missing of ["", "   ", null, undefined]) {
      expect(roleLabel(roles, missing)).toBe("دور غير محدد")
      expect(roleDescription(roles, missing)).toBe("")
    }
  })
})

describe("confirmations name the person and the change", () => {
  const roles = normaliseRoles([
    { key: "admin", label_ar: "مدير النظام" },
    { key: "supervisor", label_ar: "مشرف الموقع" },
    { key: "viewer", label_ar: "مشاهد" },
  ])

  it("states the old role, the new role and the session consequence", () => {
    const sentence = roleChangeSentence("shift.supervisor", "viewer", "supervisor", roles)
    expect(sentence).toContain("shift.supervisor")
    expect(sentence).toContain("مشاهد")
    expect(sentence).toContain("مشرف الموقع")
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

describe("who may be edited", () => {
  it("never allows the signed-in account, and allows nobody while the identity is unknown", () => {
    expect(canEditAccount({ id: 1 }, { id: 1 })).toBe(false)
    expect(canEditAccount({ id: 1 }, { id: 2 })).toBe(true)
    expect(canEditAccount(undefined, { id: 2 })).toBe(false)
    expect(canEditAccount(null, { id: 2 })).toBe(false)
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

  it("names the field a validation failure is about instead of printing [object Object]", () => {
    const validation = Object.assign(new Error("bad request"), {
      isAxiosError: true,
      response: {
        status: 422,
        data: {
          detail: [
            {
              type: "literal_error",
              loc: ["body", "role"],
              msg: "Input should be 'supervisor' or 'viewer'",
              input: "auditor",
            },
          ],
        },
      },
    })
    const message = userErrorMessage(validation)
    expect(message).toContain("لا يقبل هذا الدور")
    expect(message).not.toContain("[object Object]")
    expect(message).not.toContain("Input should be")
  })

  it("names the site when the server rejects the chosen site", () => {
    const siteValidation = Object.assign(new Error("bad request"), {
      isAxiosError: true,
      response: { status: 422, data: { detail: [{ loc: ["body", "site_id"], msg: "bad" }] } },
    })
    expect(userErrorMessage(siteValidation)).toContain("رفض الموقع")
  })

  it("blames the session, not the account, when the server refuses the request token", () => {
    // The token is checked before the server looks at who is asking, so a page whose session has
    // gone is refused with a 403. Telling an administrator they need an admin account is wrong.
    const refused = httpError(403, "CSRF token missing or invalid")
    expect(userErrorMessage(refused)).toContain("انتهت الجلسة")
    expect(userErrorMessage(refused)).not.toContain("مدير نظام")
    // A real permission refusal still says so.
    expect(userErrorMessage(httpError(403, "You do not have permission"))).toContain("مدير نظام")
  })

  it("says a role that needs a site needs one, instead of repeating the server's English", () => {
    const refused = httpError(422, "A contractor account must be confined to one site")
    expect(userErrorMessage(refused)).toContain("هذا الدور يحتاج موقعًا")
    expect(userErrorMessage(refused)).toContain("عمود «النطاق»")
    expect(userErrorMessage(refused)).not.toContain("confined")
  })

  it("says a deleted site is gone rather than printing the server's English", () => {
    const missing = userErrorMessage(httpError(404, "Site not found"))
    expect(missing).toContain("هذا الموقع لم يعد موجودًا")
    expect(missing).not.toContain("Site not found")
  })

  it("still answers something usable for a validation body it cannot read", () => {
    const odd = Object.assign(new Error("bad request"), {
      isAxiosError: true,
      response: { status: 422, data: { detail: [{ loc: "body", msg: 7 }] } },
    })
    expect(userErrorMessage(odd)).toContain("رفض البيانات المدخلة")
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
