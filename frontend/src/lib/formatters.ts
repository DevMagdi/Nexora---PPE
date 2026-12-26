import type { LiveCounts, RuleKey, SiteKind, TabKey } from "@/types"

export const LOCALE = "ar-EG-u-nu-latn"
/**
 * Arabic counted nouns: 1 takes the singular, 2 the dual, 3-10 the plural, 11+ the singular
 * accusative. "2 حدث" is not Arabic, and a report read by an inspector cannot afford it.
 */
export function countLabel(
  count: number,
  forms: { one: string; two: string; few: string; many: string },
): string {
  if (count === 1) return forms.one
  if (count === 2) return forms.two
  if (count >= 3 && count <= 10) return `${count} ${forms.few}`
  return `${count} ${forms.many}`
}

/**
 * A counted noun cannot be translated without the verb that follows it: the dual takes a dual
 * verb ("حدثان تمت معالجتهما"), the plural of non-humans takes a feminine singular verb, and the
 * singular takes its own. So the whole clause is built here instead of being glued together at
 * the call site with a fixed verb that is wrong for three of the four forms.
 */
export function processedEvents(count: number): string {
  if (count === 1) return "حدث واحد تمت معالجته"
  if (count === 2) return "حدثان تمت معالجتهما"
  if (count >= 3 && count <= 10) return `${count} أحداث تمت معالجتها`
  return `${count} حدثًا تمت معالجتها`
}

/** The same rule for violations, which are feminine and plural in the same way. */
export function violationCount(count: number): string {
  if (count === 1) return "مخالفة واحدة"
  if (count === 2) return "مخالفتان"
  if (count >= 3 && count <= 10) return `${count} مخالفات`
  return `${count} مخالفة`
}

export function recordedViolations(count: number): string {
  if (count === 1) return "مخالفة واحدة مسجّلة"
  if (count === 2) return "مخالفتان مسجّلتان"
  if (count >= 3 && count <= 10) return `${count} مخالفات مسجّلة`
  return `${count} مخالفة مسجّلة`
}

/**
 * Alerts that did not go out, as a whole clause.
 *
 * The panel used "1" singular and one plural for every other count, which is right only for
 * three to ten: two takes the dual with its dual verb, and eleven and up take the singular
 * accusative. countLabel holds the number rule; the forms below hold the verb that goes with it.
 */
export function missedAlerts(count: number): string {
  return countLabel(count, {
    one: "تنبيه واحد لم يُرسل في آخر 7 أيام",
    two: "تنبيهان لم يُرسلا في آخر 7 أيام",
    few: "تنبيهات لم تُرسل في آخر 7 أيام",
    many: "تنبيهًا لم يُرسل في آخر 7 أيام",
  })
}

/** The same week before, and the noun that was missing from it entirely. */
export function missedLastWeek(count: number): string {
  // The verb comes before the number here, so the number cannot be prefixed to the noun: the
  // verb is chosen by the same count rule and the noun keeps its case. After كان the singular
  // noun is accusative - «كان تنبيهًا واحدًا», not «كان تنبيه واحد».
  const verb = count === 2 ? "كانا" : count >= 3 && count <= 10 ? "كانت" : "كان"
  const noun = countLabel(count, {
    one: "تنبيهًا واحدًا",
    two: "تنبيهان",
    few: "تنبيهات",
    many: "تنبيهًا",
  })
  return `${verb} ${noun} في الأسبوع السابق`
}

/** "showing 2 of 12": the shown count is a counted noun too, so it is spelled, not typed. */
export function shownOfTotal(shown: number, total: number): string {
  const noun = countLabel(shown, {
    one: "تنبيه واحد",
    two: "تنبيهان",
    few: "تنبيهات",
    many: "تنبيهًا",
  })
  return `يُعرض ${noun} من ${total} في هذه القائمة؛ الأحدث أولًا.`
}

/** The bell's own label: open alerts, counted, because a screen reader reads it aloud. */
export function openAlerts(count: number): string {
  return countLabel(count, {
    one: "تنبيه واحد مفتوح",
    two: "تنبيهان مفتوحان",
    few: "تنبيهات مفتوحة",
    many: "تنبيهًا مفتوحًا",
  })
}

export const SITE_LABEL: Record<SiteKind, string> = {
  factory: "مصنع",
  construction: "موقع إنشاء",
  workshop: "ورشة صناعية",
  warehouse: "مستودع",
  industrial: "منطقة صناعية",
}
export const RULE_LABEL: Record<RuleKey, string> = {
  helmet: "خوذة أمان",
  vest: "سترة عاكسة",
  gloves: "قفازات عمل",
  boots: "حذاء أمان",
  goggles: "نظارات واقية",
}
export const TAB_TITLES: Record<TabKey, string> = {
  overview: "نظرة عامة",
  live: "المراقبة المباشرة",
  cameras: "إدارة الكاميرات",
  uploads: "تحليل الصور والفيديو",
  violations: "التنبيهات وسجل الأحداث",
  supervisor: "قائمة المشرف",
  reports: "تقارير الورديات",
  sites: "المصانع والمواقع",
  users: "المستخدمون والأدوار",
  alerts: "أصوات التنبيهات",
  audit: "سجل التدقيق",
}
/**
 * A nav item is a promise. An account that cannot manage cameras is not shown "إدارة الكاميرات",
 * and a page it cannot operate is titled for what it can actually do.
 */
export function tabLabel(tab: string, canManageCameras: boolean): string {
  if (tab === "cameras" && !canManageCameras) return "الكاميرات"
  return TAB_TITLES[tab as keyof typeof TAB_TITLES] ?? tab
}

export const NEGATIVE_LABELS: Record<string, string> = {
  "NO-Hardhat": "بدون خوذة أمان",
  "NO-Safety Vest": "بدون سترة عاكسة",
  "NO-Gloves": "بدون قفازات عمل",
  "NO-Boot": "بدون حذاء أمان",
  "NO-Goggles": "بدون نظارات واقية",
}
const CLASS_LABELS: Record<string, string> = {
  ...NEGATIVE_LABELS,
  Person: "عامل",
  Hardhat: "خوذة أمان",
  "Safety Vest": "سترة عاكسة",
  Gloves: "قفازات عمل",
  "Safety Boots": "حذاء أمان",
  Goggles: "نظارات واقية",
}
export const CHART_COLORS = [
  "var(--chart-gold)",
  "var(--chart-soft)",
  "var(--chart-muted)",
  "var(--chart-neutral)",
  "var(--text-soft)",
]
export function classLabel(value: string): string {
  return CLASS_LABELS[value] ?? "فئة غير مدعومة"
}

/**
 * The violation types the API can store, and what each one is called on the screen.
 *
 * An event row is not a detection class. A restricted-zone entry has no PPE item in it at all,
 * and the events table printed «فئة غير مدعومة» for all four of its types, so an operator
 * reading EVT-00012 could not tell an authorised entry from an intrusion - on a safety screen,
 * a row that says nothing is worse than a row that says the wrong thing, because it looks like
 * the product does not understand its own event.
 *
 * The keys are the catalogue app/core/alert_sounds.py names, which is the same list the API
 * accepts as a violation filter. frontend/tests/unit/demoDataset.drift.test.ts compares this
 * list with the exported catalogue, so a type added there and not here fails the console build
 * instead of reaching an operator as a blank label.
 */
export const VIOLATION_TYPE_KEYS = [
  "NO-Hardhat",
  "NO-Safety Vest",
  "NO-Gloves",
  "NO-Boot",
  "NO-Goggles",
  "restricted_zone",
  "restricted_zone_authorized",
  "restricted_zone_unauthorized",
  "restricted_zone_undetermined",
] as const
export type ViolationType = (typeof VIOLATION_TYPE_KEYS)[number]
export const VIOLATION_TYPE_LABELS: Record<ViolationType, string> = {
  "NO-Hardhat": NEGATIVE_LABELS["NO-Hardhat"],
  "NO-Safety Vest": NEGATIVE_LABELS["NO-Safety Vest"],
  "NO-Gloves": NEGATIVE_LABELS["NO-Gloves"],
  "NO-Boot": NEGATIVE_LABELS["NO-Boot"],
  "NO-Goggles": NEGATIVE_LABELS["NO-Goggles"],
  // A place, a time and a picture, exactly like a PPE event. The words are the ones the
  // supervisor's alert already uses (app/alerts/arabic.py), so the phone and the screen say the
  // same thing about the same entry.
  restricted_zone: "دخول منطقة محظورة",
  restricted_zone_authorized: "دخول شخص مصرح",
  restricted_zone_unauthorized: "دخول شخص غير مصرح",
  restricted_zone_undetermined: "دخول — تعذّر تحديد التصريح",
}

/**
 * The label for one event's violation type.
 *
 * An unknown type prints its own code rather than «فئة غير مدعومة»: the code is something an
 * operator can read back to support, and it does not claim the event was a class the product
 * cannot handle. The drift test is what keeps this branch out of a shipped build.
 */
export function violationLabel(value: string): string {
  return VIOLATION_TYPE_LABELS[value as ViolationType] ?? value
}
export function parseTs(value: string): Date {
  const trimmed = String(value ?? "").trim()
  if (!trimmed) return new Date(NaN)
  return new Date(/Z$|[+-]\d{2}:?\d{2}$/.test(trimmed) ? trimmed : trimmed.replace(" ", "T") + "Z")
}
/**
 * A calendar day written the way the report header writes it ("19 ديسمبر 2026").
 *
 * The native date input renders its own text in the browser's locale, which put 12/19/2026
 * in the middle of an Arabic screen. The value stays ISO for the API; only the reading of it
 * is Arabic.
 */
export function formatDayLabel(value: string): string {
  if (!value) return ""
  const date = new Date(`${value}T12:00:00`)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat(LOCALE, {
    day: "numeric",
    month: "long",
    year: "numeric",
  }).format(date)
}

export function formatDate(value: string): string {
  const date = parseTs(value)
  return Number.isNaN(+date)
    ? "—"
    : date.toLocaleDateString(LOCALE, { day: "numeric", month: "short", year: "numeric" })
}
export function formatTime(value: string): string {
  const date = parseTs(value)
  return Number.isNaN(+date)
    ? "—"
    : date.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" })
}
export function num(value: number | undefined): string {
  return value === undefined ? "—" : value.toLocaleString(LOCALE)
}
export function normalizeLiveCounts(raw: unknown): LiveCounts | null {
  if (!raw || typeof raw !== "object" || "ping" in raw) return null
  const keys: (keyof LiveCounts)[] = [
    "person",
    "hardhat",
    "no_hardhat",
    "vest",
    "no_vest",
    "gloves",
    "no_gloves",
    "boots",
    "no_boot",
    "goggles",
    "no_goggles",
    "total",
  ]
  const record = raw as Record<string, unknown>
  if (!keys.some((key) => typeof record[key] === "number")) return null
  return Object.fromEntries(
    keys.map((key) => [
      key,
      typeof record[key] === "number" && Number.isFinite(record[key]) && record[key] >= 0
        ? Math.floor(record[key])
        : 0,
    ]),
  ) as unknown as LiveCounts
}

/** Arabic counts its nouns: one camera, two cameras, three to ten, eleven and up. */
export function cameraCount(count: number): string {
  const noun =
    count === 1
      ? "كاميرا واحدة"
      : count === 2
        ? "كاميرتان"
        : count % 100 >= 3 && count % 100 <= 10
          ? "كاميرات"
          : "كاميرا"
  return count === 1 || count === 2 ? noun : `${num(count)} ${noun}`
}
/**
 * Alerts the repeat rules held back, counted in Arabic.
 *
 * Counted as alerts, not as incidents: the rows are suppressed alerts about violations the system
 * recorded, and one standing violation produces many of them. "189 مخالفة" would put a larger
 * number of incidents in a supervisor's head than happened.
 */
export function heldAlerts(count: number): string {
  if (count === 1) return "تنبيه واحد محتجز لم يُرسل"
  if (count === 2) return "تنبيهان محتجزان لم يُرسلا"
  return `${num(count)} تنبيهًا محتجزًا لم يُرسل`
}
