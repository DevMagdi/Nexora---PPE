import type { Violation } from "@/types"

/**
 * What a violation's lifecycle says on screen.
 *
 * The server answers with `status`, and the console does not recompute it from the timestamps:
 * one place decides what "acknowledged" means, and a screen that disagreed with the API about
 * it would be showing a supervisor a different record than the one being written down.
 *
 * Everything here tolerates a violation from a backend that predates the lifecycle (an older
 * cached response, or the browser fixtures): a missing `status` falls back to the two fields
 * that always existed, and a missing due time simply means no due line.
 */

export const STATUS_LABELS: Record<string, string> = {
  open: "مفتوحة",
  acknowledged: "مستلمة",
  closed: "مغلقة",
}

export const SEVERITY_LABELS: Record<string, string> = {
  critical: "حرجة",
  high: "عالية",
  medium: "متوسطة",
}

export function statusOf(violation: Violation): "open" | "acknowledged" | "closed" {
  if (violation.status) return violation.status
  if (violation.is_resolved) return "closed"
  return "open"
}

export function statusLabel(violation: Violation): string {
  return STATUS_LABELS[statusOf(violation)] ?? STATUS_LABELS.open
}

export function statusTone(violation: Violation): string {
  const status = statusOf(violation)
  if (status === "closed") return "badge-success"
  if (status === "acknowledged") return "badge-warning"
  return "badge-danger"
}

/** The server's answer, and only the server's: the clock on this device is not the site's. */
export function isOverdue(violation: Violation): boolean {
  return Boolean(violation.is_overdue)
}

export function overdueLabel(minutes: number): string {
  if (minutes < 60) return `متأخرة ${minutes} دقيقة`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `متأخرة ${hours} ساعة`
  return `متأخرة ${Math.floor(hours / 24)} يوم`
}

export function overdueText(violation: Violation): string {
  return overdueLabel(Math.max(violation.minutes_overdue ?? 0, 0))
}

export function severityLabel(violation: Violation): string | null {
  if (!violation.severity) return null
  return SEVERITY_LABELS[violation.severity] ?? violation.severity
}

/**
 * Where the detection happened, in the words a supervisor reads.
 *
 * A row with no zone is not a row with missing data: the server says whether it happened
 * outside every drawn zone, and that is a real state worth its own words. When the server has
 * not said, the screen stays silent rather than guessing either way.
 */
export function zoneText(violation: Violation): string {
  if (violation.zone) return violation.zone
  return violation.outside_zones ? "خارج المناطق" : ""
}

/** Whether the row's zone line is the outside-every-zone state, which is not a place name. */
export function zoneIsOutside(violation: Violation): boolean {
  return !violation.zone && Boolean(violation.outside_zones)
}

/** Who the row is waiting on: a named owner first, then the role whose queue holds it. */
export function ownerLabel(violation: Violation): string {
  return violation.owner_name || violation.responsible_role_label || "غير مُسند"
}

/**
 * Whether this account may close the row it is looking at.
 *
 * The capability answers "may you close things"; the owner role answers "is this one yours
 * now". Both are needed, and the second is why an escalated row is not closable by the role it
 * left. The server enforces the same rule; this only stops the screen offering a button that
 * would be refused.
 *
 * The ranks come from the server's own catalogue (`useRoleLevels`), not from a table kept here:
 * a level changed in `app/core/roles.py` used to leave the console ranking roles by an older
 * copy of the same numbers. When the catalogue has not answered, `myLevel` is null and the
 * action is not offered - a screen that cannot verify a rank does not guess one.
 */
export function mayClose(
  violation: Violation,
  canCloseAnything: boolean,
  myLevel: number | null,
  levels: Record<string, number>,
): boolean {
  if (!canCloseAnything) return false
  if (statusOf(violation) === "closed") return false
  if (myLevel === null) return false
  const role = violation.responsible_role
  // A row nobody owns is the starting queue's work, which any closing role may take.
  if (!role) return true
  const ownerLevel = levels[role]
  // A role the catalogue does not list cannot be ranked, so the action is not offered for it.
  if (ownerLevel === undefined) return false
  return myLevel >= ownerLevel
}
