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
 */
export function mayClose(
  violation: Violation,
  canCloseAnything: boolean,
  myLevel: number,
): boolean {
  if (!canCloseAnything) return false
  if (statusOf(violation) === "closed") return false
  const role = violation.responsible_role
  if (!role) return true
  const ownerLevel = ROLE_LEVELS[role]
  if (ownerLevel === undefined) return true
  // An account whose role key this table has never met (a cached session from before the role
  // model was widened, or a legacy name) is not silently stripped of the action: the server
  // still enforces the rule, and hiding a permitted button is its own failure.
  if (myLevel <= 0) return true
  return myLevel >= ownerLevel
}

/** Seniority, mirroring the server's table. Used only to grey out a button, never to decide. */
export const ROLE_LEVELS: Record<string, number> = {
  // The names the product used before the model was widened, resolved the way the server
  // resolves them (app/core/roles.py), so a cached legacy session is not read as level 0.
  admin: 100,
  site_manager: 80,
  supervisor: 40,
  hse: 50,
  contractor: 10,
  platform_admin: 100,
  portfolio_owner: 80,
  site_admin: 70,
  hse_manager: 60,
  auditor: 55,
  hse_officer: 50,
  site_supervisor: 40,
  contractor_admin: 30,
  viewer: 20,
  contractor_user: 10,
  service_account: 5,
}

export function levelOf(role: string | undefined): number {
  if (!role) return 0
  return ROLE_LEVELS[role] ?? 0
}
