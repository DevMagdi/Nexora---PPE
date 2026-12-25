import axios from "axios"
import { getErrorMessage } from "@/lib/utils"
import { ZONE_REFUSED_SENTENCE } from "./siteZones"
import type { PermissionTable, RoleOption, Site } from "@/types"

/**
 * Whether the catalogue answered with something that is not a list of roles at all. The route
 * wraps its list in {roles: [...]}, so the wrapper has to be unwrapped before judging it.
 */
export function catalogueIsBroken(raw: unknown): boolean {
  if (raw === undefined) return false
  const payload =
    Array.isArray(raw) || !raw || typeof raw !== "object" ? raw : (raw as { roles?: unknown }).roles
  return !Array.isArray(payload)
}

/** A catalogue the API sends is used as sent: no invented roles, no duplicates. */
export function normaliseRoles(raw: unknown): RoleOption[] {
  // Anything that is not a list of roles is not a catalogue: a 200 with an object body, an
  // HTML page, or a null must fall back rather than throw inside a render.
  // The route answers {roles: [...]}; a bare list is accepted for stubs and older builds.
  const payload =
    Array.isArray(raw) || !raw || typeof raw !== "object" ? raw : (raw as { roles?: unknown }).roles
  // Not a list is not a catalogue. An empty answer is shown as an empty catalogue with the
  // reason beside it, because a three-role list served silently under a stale name is a screen
  // that lies about what the installation has.
  if (!Array.isArray(payload)) return []
  const seen = new Set<string>()
  const list: RoleOption[] = []
  for (const entry of payload as RoleOption[]) {
    const key = typeof entry?.key === "string" ? entry.key.trim() : ""
    if (!key || seen.has(key)) continue
    seen.add(key)
    list.push({
      key,
      label_ar: (entry.label_ar ?? "").trim() || key,
      // Never invent an English name for a role that has none: an empty one hides the field.
      label_en: (entry.label_en ?? "").trim(),
      description_ar: (entry.description_ar ?? "").trim(),
      assignable: typeof entry.assignable === "boolean" ? entry.assignable : undefined,
      level: typeof entry.level === "number" ? entry.level : undefined,
      requires_portfolio:
        typeof entry.requires_portfolio === "boolean" ? entry.requires_portfolio : undefined,
      // Carried as sent: a catalogue that predates the field stays silent, and the permission
      // table answers the same question instead of the screen inventing a list of roles.
      requires_zone: typeof entry.requires_zone === "boolean" ? entry.requires_zone : undefined,
    })
  }
  return list
}

/** Provisioning an administrator is reserved for the local CLI, so it is never offered here. */
export function assignableRoles(roles: RoleOption[]): RoleOption[] {
  // The server decides; the admin exclusion is only the fallback for a catalogue that is
  // silent about it, because provisioning an administrator belongs to the CLI.
  return roles.filter((role) => role.assignable ?? role.key !== "admin")
}

/**
 * The order the create form offers roles in, least privilege first, so the default a
 * form preselects is the smallest grant it can give rather than the widest.
 */
export function createRoleOptions(roles: RoleOption[]): RoleOption[] {
  // Least privilege first, by the level the server publishes - not by a role name the screen
  // would otherwise have to know.
  const weight = (role: RoleOption) => (typeof role.level === "number" ? role.level : 1)
  // Which roles this reader may hand out is the server's answer, carried on the catalogue as
  // `assignable` from its own may_assign rule. The screen filters on it and keeps no rule of
  // its own, so it cannot offer a role the API would refuse.
  return [...assignableRoles(roles)].sort((left, right) => weight(left) - weight(right))
}

export function roleLabel(roles: RoleOption[], key: string | null | undefined): string {
  const wanted = typeof key === "string" ? key.trim() : ""
  if (!wanted) return "دور غير محدد"
  const label = roles.find((role) => role.key === wanted)?.label_ar ?? wanted
  // A payload that lost its role must not render as an empty badge that reads as "no role".
  return label.trim() || "دور غير محدد"
}

export function roleDescription(roles: RoleOption[], key: string | null | undefined): string {
  if (typeof key !== "string") return ""
  return roles.find((role) => role.key === key)?.description_ar ?? ""
}

export function roleChangeSentence(
  username: string,
  from: string,
  to: string,
  roles: RoleOption[],
): string {
  return `سيتغيّر دور «${username}» من «${roleLabel(roles, from)}» إلى «${roleLabel(roles, to)}»، وتُلغى جلساته الحالية فيسجّل الدخول من جديد.`
}

export function deactivationSentence(username: string): string {
  return `سيتوقف «${username}» عن الدخول فورًا، وتُلغى جلساته الحالية. لا تُحذف بياناته ولا سجل عمله، ويمكن تفعيله مرة أخرى في أي وقت.`
}

export function activationSentence(username: string): string {
  return `سيستطيع «${username}» الدخول مرة أخرى بنفس كلمة المرور الحالية.`
}

export function resetSentence(username: string): string {
  return `تُلغى جميع جلسات «${username}» وتُصدر له كلمة مرور مؤقتة جديدة، ويُطلب تغييرها عند أول دخول.`
}

export function scopeSentence(username: string, siteId: number | null, sites: Site[]): string {
  if (siteId === null) return `سيرى «${username}» كاميرات وأحداث كل المواقع.`
  return `سيرى «${username}» كاميرات وأحداث «${siteName(siteId, sites)}» فقط.`
}

export function siteName(siteId: number, sites: Site[]): string {
  return sites.find((site) => site.id === siteId)?.name ?? `موقع رقم ${siteId}`
}

export function scopeLabel(siteId: number | null | undefined, sites: Site[]): string {
  return siteId === null || siteId === undefined ? "كل المواقع" : siteName(siteId, sites)
}

/** Arabic counts its nouns: no accounts, one, two, three to ten, eleven and up. */
export function userCountLabel(count: number): string {
  if (count === 0) return "لا توجد حسابات"
  if (count === 1) return "حساب واحد"
  if (count === 2) return "حسابان"
  const tens = count % 100
  if (tens >= 3 && tens <= 10) return `${count} حسابات`
  if (tens >= 11) return `${count} حسابًا`
  return `${count} حساب`
}

/**
 * The API answers in English. An administrator reading this screen should not have to.
 * Anything not recognised falls through to the shared message, which is already Arabic.
 */
type ValidationEntry = { loc?: unknown; msg?: unknown }

/**
 * FastAPI answers a string for the errors it raises itself and a list of objects for a
 * validation failure. String() on that list is "[object Object]", which is how an admin
 * ended up reading that instead of a reason.
 */
function detailParts(value: unknown): { text: string; fields: string[] } {
  if (typeof value === "string") return { text: value, fields: [] }
  if (Array.isArray(value)) {
    const texts: string[] = []
    const fields: string[] = []
    for (const entry of value as ValidationEntry[]) {
      if (typeof entry === "string") {
        texts.push(entry)
        continue
      }
      if (!entry || typeof entry !== "object") continue
      const loc = Array.isArray(entry.loc) ? entry.loc.filter((part) => part !== "body") : []
      const where = loc.map((part) => String(part)).join(".")
      if (where) fields.push(where)
      const message = typeof entry.msg === "string" ? entry.msg : ""
      if (where || message) texts.push([where, message].filter(Boolean).join(": "))
    }
    return { text: texts.join("؛ "), fields }
  }
  if (value && typeof value === "object") {
    const message = (value as { message?: unknown }).message
    if (typeof message === "string") return { text: message, fields: [] }
  }
  return { text: "", fields: [] }
}

export function userErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status
    const { text: detail, fields } = detailParts(
      (error.response?.data as { detail?: unknown } | undefined)?.detail,
    )
    if (detail.includes("Username already exists"))
      return "اسم المستخدم مستخدم بالفعل؛ اختر اسمًا آخر."
    if (detail.includes("At least one active administrator must remain"))
      return "لا يمكن ترك النظام بلا مدير نشط واحد على الأقل."
    if (detail.includes("cannot deactivate or demote your own admin account"))
      return "لا يمكنك تعطيل حسابك أو تغيير دوره من هنا."
    if (detail.includes("User not found")) return "هذا الحساب لم يعد موجودًا؛ حدّث القائمة."
    // A site deleted while the screen was open: the scope change names the missing site.
    if (detail.includes("Site not found"))
      return "هذا الموقع لم يعد موجودًا؛ أعد تحميل الصفحة ثم اختر موقعًا آخر."
    // The server answers these two in English; the person reading this screen should not see it.
    if (status === 401)
      return "انتهت الجلسة أو لم تعد صالحة. سجّل الدخول من جديد؛ لم يتغيّر أي حساب."
    // A 403 is not always about permission. The server checks the double-submit token before
    // it looks at who is asking, so a page whose session has gone is refused with a CSRF
    // message - and telling an administrator "this needs an admin account" sends them to ask
    // for a permission they already hold.
    if (status === 403 && /csrf/i.test(detail))
      return "انتهت الجلسة أو صلاحية الصفحة: لم يعد الطلب يحمل ما يثبت أنه من هذه الجلسة. أعد تحميل الصفحة، وسجّل الدخول من جديد إن طُلب منك."
    if (status === 403 && /origin/i.test(detail))
      return "رُفض الطلب لأن مصدره غير موثوق. أعد تحميل الصفحة ثم أعد المحاولة."
    if (status === 403) return "هذه العملية تحتاج حساب مدير نظام."
    if (status === 409) return "تعارض مع حالة الحساب الحالية؛ حدّث القائمة ثم أعد المحاولة."
    if (status === 422) {
      if (/zone/i.test(detail)) return ZONE_REFUSED_SENTENCE
      // A role the write schema does not accept yet is the likely cause here: the catalogue
      // can offer a role this build's enum has not learned. The raw validator text is
      // English and names pydantic internals, so it is mapped rather than printed.
      if (fields.some((field) => field.includes("role")))
        return "الخادم لا يقبل هذا الدور بعد؛ أعد تحميل الصفحة لتقرأ الأدوار المتاحة منه."
      if (fields.some((field) => field.includes("site_id")))
        return "الخادم رفض الموقع المختار؛ أعد تحميل قائمة المواقع ثم أعد المحاولة."
      // The server refuses a site-scoped role on an account that has no site. Its own wording
      // is English and about contractors, which is not what the operator just did.
      if (/site/i.test(detail)) return SITE_REFUSED_SENTENCE
      return "الخادم رفض البيانات المدخلة؛ تحقّق من القيم ثم أعد المحاولة."
    }
  }
  return getErrorMessage(error)
}

/** `null` when the catalogue answered, `missing` when this deployment has no route for it. */
export function catalogueFallbackReason(error: unknown): "missing" | "failed" | null {
  if (!error) return null
  if (axios.isAxiosError(error)) {
    const status = error.response?.status
    if (status === 404 || status === 405 || status === 501) return "missing"
  }
  return "failed"
}

/**
 * Whether this row may be edited. The signed-in account may not, and while the identity is
 * unknown no row may: the API refuses a self-demotion but not a self password reset, so a
 * wrong guess here ends the admin's own session.
 */
export function canEditAccount(
  me: { id: number; level?: number } | undefined | null,
  user: { id: number; level?: number },
): boolean {
  if (!me) return false
  // Your own account is not edited from the users screen.
  if (me.id === user.id) return false
  // Rule 2, in the screen rather than in a role name: an account at or above your own level
  // is out of reach. The server refuses it too - this only keeps the control off the page.
  if (typeof me.level === "number" && typeof user.level === "number") {
    return me.level > user.level
  }
  return true
}

/**
 * Whether this role cannot mean anything without a zone, answered by the server and never by a
 * list kept here.
 *
 * Two routes publish it. The catalogue carries `requires_zone` when the build serves it; the
 * permission table has always carried the same fact as the role's `scope`, which is `site_zone`
 * for a role that needs a site and a zone inside it. A role named by neither source is one this
 * screen has no answer for, and the screen says so instead of assuming either way.
 */
export function roleNeedsZone(
  role: string,
  catalogue: RoleOption[],
  table?: PermissionTable,
): boolean | null {
  const option = catalogue.find((entry) => entry.key === role)
  if (typeof option?.requires_zone === "boolean") return option.requires_zone
  const scoped = table?.roles?.find((entry) => entry.role === role)
  if (scoped && typeof scoped.scope === "string") return scoped.scope === "site_zone"
  return null
}

/** True only when the server said this role needs a zone and the account has none. */
export function missingZone(
  user: { role: string; zone?: string | null },
  catalogue: RoleOption[],
  table?: PermissionTable,
): boolean {
  if (roleNeedsZone(user.role, catalogue, table) !== true) return false
  return !(user.zone ?? "").trim()
}

/** Whether any account on this screen could be checked at all. */
export function zoneRequirementKnown(catalogue: RoleOption[], table?: PermissionTable): boolean {
  if (catalogue.some((entry) => typeof entry.requires_zone === "boolean")) return true
  return Array.isArray(table?.roles) && table.roles.length > 0
}

/**
 * The configuration error itself. Not a badge and not a hint: a site administrator scanning the
 * list has to see that this account is locked out of everything it was hired to watch, and why
 * the empty queue it produces is not an empty queue.
 */
export function zoneConfigError(username: string, roleLabelAr: string): string {
  return `«${username}» بدور «${roleLabelAr}» يحتاج منطقة داخل موقعه، ولم تُعيَّن له منطقة. حتى تُعيَّن، لا يرى هذا الحساب أي مخالفة ولا أي كاميرا، ويظهر طابوره فارغًا كأنه لا عمل عليه. عيّن المنطقة من عمود «النطاق» في هذا الصف.`
}

/**
 * The refusal when a role needs a site and the account has none.
 *
 * The server will not put a site role on an account without a site - it would read every plant -
 * so the change is refused until a site is set. Saying that is the difference between an
 * operator who knows the next step and one who presses the same button again.
 */
export const SITE_REFUSED_SENTENCE =
  "هذا الدور يحتاج موقعًا. عيّن موقع الحساب أولًا من عمود «النطاق» في صفه، ثم غيّر الدور."

export function zoneSentence(username: string, zone: string): string {
  return `سيرى «${username}» مخالفات وكاميرات المنطقة «${zone}» داخل موقعه فقط.`
}

/**
 * Whether the role needs a site at all, from the same server scope. A zone-requiring role needs
 * a site too: the zone is a zone inside it. The create form asks for a site exactly when the
 * role cannot exist without one, instead of letting the API refuse the account afterwards.
 */
export function roleNeedsSite(
  role: string,
  catalogue: RoleOption[],
  table?: PermissionTable,
): boolean {
  const option = catalogue.find((entry) => entry.key === role)
  if (typeof option?.requires_zone === "boolean" && option.requires_zone) return true
  const scoped = table?.roles?.find((entry) => entry.role === role)
  if (scoped && typeof scoped.scope === "string")
    return scoped.scope === "site" || scoped.scope === "site_zone"
  return false
}
