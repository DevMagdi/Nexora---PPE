import { formatDate, formatTime } from "@/lib/formatters"
import type { Violation } from "@/types"

/**
 * What a reopened violation says about itself.
 *
 * A reopened row is open again, so `status` cannot carry this: the row would look exactly like
 * one nobody has touched. The server keeps the closure it lifted and the reopen that lifted it,
 * and these two sentences are how that reaches the person reading the queue.
 *
 * Both are silent when the server did not send the fields. An older response, or a cached one,
 * says nothing rather than showing a reopen that may not have happened.
 */

/** The server refuses a reason shorter than three characters; the form refuses the same. */
export const MIN_REOPEN_REASON = 3

export function reopenReady(reason: string): boolean {
  return reason.trim().length >= MIN_REOPEN_REASON
}

function actorLabel(name: string | null | undefined, id: number | null | undefined): string {
  const trimmed = name?.trim()
  if (trimmed) return trimmed
  return id ? `#${id}` : ""
}

/** «أُعيد فتحه بواسطة … · 24 أكتوبر 2026 12:00» — empty when the row was never reopened. */
export function reopenTrailText(violation: Violation): string {
  if (!violation.reopened_at) return ""
  const who = actorLabel(violation.reopened_by_name, violation.reopened_by)
  const when = `${formatDate(violation.reopened_at)} ${formatTime(violation.reopened_at)}`
  return who ? `أُعيد فتحه بواسطة ${who} · ${when}` : `أُعيد فتحه · ${when}`
}

/** «سبب إعادة الفتح: …» — the sentence the reopen was made with, when the server sent it. */
export function reopenReasonText(violation: Violation): string {
  const reason = violation.reopen_reason?.trim()
  return reason ? `سبب إعادة الفتح: ${reason}` : ""
}

/**
 * How many closures this row has been through, from the history the server keeps.
 *
 * Zero is a row that has never been reopened, and the screen says nothing about it. The count is
 * the history's own length rather than a number the console keeps, so a row that was closed,
 * reopened and closed again reports two.
 */
export function closureCycles(violation: Violation): number {
  return violation.closure_history?.length ?? 0
}

/** «أُغلق مرتين سابقتين» — the count, in the words a supervisor would use. */
export function closureCyclesText(violation: Violation): string {
  const count = closureCycles(violation)
  if (count === 1) return "له إغلاق سابق واحد"
  if (count === 2) return "له إغلاقان سابقان"
  if (count >= 3) return `له ${count} إغلاقات سابقة`
  return ""
}
