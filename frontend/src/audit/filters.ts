import { parseTs } from "@/lib/formatters"
import type { AuditLogEntry } from "@/types"

/**
 * Filtering the audit trail on screen, because the route does not filter.
 *
 * `GET /auth/audit-log` takes a page and a size and nothing else, so the console can only
 * narrow what it has already loaded. That limit is stated on the screen rather than hidden:
 * the counts beside the filters are the loaded rows, and the note says so, because a filter
 * that quietly searched nothing beyond page one would read as "no such event".
 */

export interface AuditFilters {
  /** An actor's id as a string, or "" for every actor. */
  actor: string
  /** A substring of the action name, case-insensitive. "" for every action. */
  action: string
  /** Inclusive local day, `YYYY-MM-DD`, or "" for no lower bound. */
  from: string
  /** Inclusive local day, `YYYY-MM-DD`, or "" for no upper bound. */
  to: string
}

export const EMPTY_FILTERS: AuditFilters = { actor: "", action: "", from: "", to: "" }

/**
 * The local day an instant falls on, as `YYYY-MM-DD`.
 *
 * Local, not UTC: an operator filtering "24 October" means their own day, and the trail is read
 * next to a paper log. Comparing day strings works because the format sorts lexically.
 *
 * Parsed through `parseTs`, which the rest of the console uses for exactly this reason: the API
 * sends naive UTC timestamps, and `new Date("2026-10-24T23:30:00")` reads them as local time -
 * so a row near midnight landed on the wrong day and a filter for today missed it.
 */
export function dayOf(instant: string): string {
  const date = parseTs(instant)
  if (Number.isNaN(date.getTime())) return ""
  const month = String(date.getMonth() + 1).padStart(2, "0")
  const day = String(date.getDate()).padStart(2, "0")
  return `${date.getFullYear()}-${month}-${day}`
}

export function filterEntries(entries: AuditLogEntry[], filters: AuditFilters): AuditLogEntry[] {
  const actor = filters.actor.trim()
  const action = filters.action.trim().toLowerCase()
  return entries.filter((entry) => {
    if (actor && String(entry.actor_user_id ?? "") !== actor) return false
    if (action && !entry.action.toLowerCase().includes(action)) return false
    if (filters.from || filters.to) {
      const day = dayOf(entry.created_at)
      if (!day) return false
      if (filters.from && day < filters.from) return false
      if (filters.to && day > filters.to) return false
    }
    return true
  })
}

export function filtersActive(filters: AuditFilters): boolean {
  return Boolean(filters.actor.trim() || filters.action.trim() || filters.from || filters.to)
}

/** Every actor id in the loaded rows, ascending, with the unattributed `null` last. */
export function actorsPresent(entries: AuditLogEntry[]): (number | null)[] {
  const ids = new Set<number>()
  let anonymous = false
  for (const entry of entries) {
    if (entry.actor_user_id === null) anonymous = true
    else ids.add(entry.actor_user_id)
  }
  const sorted = [...ids].sort((a, b) => a - b)
  return anonymous ? [...sorted, null] : sorted
}

/** Every action name in the loaded rows, alphabetical: what can be filtered to, no guessing. */
export function actionsPresent(entries: AuditLogEntry[]): string[] {
  return [...new Set(entries.map((entry) => entry.action))].sort()
}

/**
 * The recorded details, on one line.
 *
 * The route writes whatever the event needed, so the screen shows the pairs rather than a shape
 * it would be inventing: a nested value is JSON, not "[object Object]", and a long one is cut
 * with an ellipsis because the row is a summary and the record is the record.
 */
export function detailsSummary(details: Record<string, unknown>, max = 160): string {
  const parts = Object.entries(details ?? {}).map(([key, value]) => {
    const text =
      typeof value === "string"
        ? value
        : value === null || value === undefined
          ? "—"
          : JSON.stringify(value)
    return `${key}=${text}`
  })
  const line = parts.join(" · ")
  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}

/**
 * A counted number of rows, in the forms Arabic actually uses.
 *
 * 1 takes the singular, 2 the dual, 3-10 the plural, 11+ the singular accusative. The screen
 * prints these beside each other ("المعروض: صفان · المحمّل: 3 صفوف") so a number never has to
 * agree with an adjective glued on after it.
 */
export function rowsLabel(count: number): string {
  if (count === 1) return "صف واحد"
  if (count === 2) return "صفان"
  if (count >= 3 && count <= 10) return `${count} صفوف`
  return `${count} صفًا`
}
