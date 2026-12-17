import axios from "axios"
import { getErrorMessage } from "@/lib/utils"
import type { RoleOption, Site } from "@/types"

/**
 * The roles the console knows about before the API answers. The screen reads the
 * catalogue from the API; this is only what it falls back to when the deployment
 * has no catalogue route yet, so a new role never needs a frontend release.
 */
export const FALLBACK_ROLES: RoleOption[] = [
  {
    key: "admin",
    label_ar: "مدير النظام",
    label_en: "Administrator",
    description_ar: "يدير الحسابات والمواقع والكاميرات، ويرى كل المواقع.",
  },
  {
    key: "supervisor",
    label_ar: "مشرف السلامة",
    label_en: "Safety supervisor",
    description_ar: "يشغّل المصادر ويعالج التنبيهات داخل المواقع المسموحة له.",
  },
  {
    key: "viewer",
    label_ar: "مشاهد",
    label_en: "Viewer",
    description_ar: "يقرأ الأحداث والتقارير دون أي تغيير.",
  },
]

/** A catalogue the API sends is used as sent: no invented roles, no duplicates. */
export function normaliseRoles(raw: RoleOption[] | undefined | null): RoleOption[] {
  const seen = new Set<string>()
  const list: RoleOption[] = []
  for (const entry of raw ?? []) {
    const key = typeof entry?.key === "string" ? entry.key.trim() : ""
    if (!key || seen.has(key)) continue
    seen.add(key)
    list.push({
      key,
      label_ar: (entry.label_ar ?? "").trim() || key,
      label_en: (entry.label_en ?? "").trim() || key,
      description_ar: (entry.description_ar ?? "").trim(),
    })
  }
  if (!list.length) return FALLBACK_ROLES
  // The administrator role always exists; a catalogue that forgets it must not hide it.
  if (!seen.has("admin")) list.unshift(FALLBACK_ROLES[0])
  return list
}

/** Provisioning an administrator is reserved for the local CLI, so it is never offered here. */
export function assignableRoles(roles: RoleOption[]): RoleOption[] {
  return roles.filter((role) => role.key !== "admin")
}

/**
 * The order the create form offers roles in, least privilege first, so the default a
 * form preselects is the smallest grant it can give rather than the widest.
 */
export function createRoleOptions(roles: RoleOption[]): RoleOption[] {
  const weight = (key: string) => (key === "viewer" ? 0 : 1)
  return [...assignableRoles(roles)].sort((left, right) => weight(left.key) - weight(right.key))
}

export function roleLabel(roles: RoleOption[], key: string): string {
  const label = roles.find((role) => role.key === key)?.label_ar ?? key
  // A payload that lost its role must not render as an empty badge that reads as "no role".
  return label.trim() || "دور غير محدد"
}

export function roleDescription(roles: RoleOption[], key: string): string {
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
export function userErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status
    const detail = String((error.response?.data as { detail?: unknown } | undefined)?.detail ?? "")
    if (detail.includes("Username already exists"))
      return "اسم المستخدم مستخدم بالفعل؛ اختر اسمًا آخر."
    if (detail.includes("At least one active administrator must remain"))
      return "لا يمكن ترك النظام بلا مدير نشط واحد على الأقل."
    if (detail.includes("cannot deactivate or demote your own admin account"))
      return "لا يمكنك تعطيل حسابك أو تغيير دوره من هنا."
    if (detail.includes("User not found")) return "هذا الحساب لم يعد موجودًا؛ حدّث القائمة."
    // The server answers these two in English; the person reading this screen should not see it.
    if (status === 401)
      return "انتهت الجلسة أو لم تعد صالحة. سجّل الدخول من جديد؛ لم يتغيّر أي حساب."
    if (status === 403) return "هذه العملية تحتاج حساب مدير نظام."
    if (status === 409) return "تعارض مع حالة الحساب الحالية؛ حدّث القائمة ثم أعد المحاولة."
    if (status === 422) return `الخادم رفض البيانات: ${detail || "تحقّق من القيم المدخلة."}`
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
