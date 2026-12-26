import axios from "axios"

/**
 * What a failed read means, in the four states that look identical on a screen today.
 *
 * A console that says "could not connect to the server" for all of them is wrong three times out
 * of four: the server is answering, and the sentence sends whoever reads it to look at the wrong
 * thing - a network that is fine, a service that is running, a database that is up while one
 * table cannot be read. This module names the state once, from the response the API actually
 * sent, and the screens say that instead of a guess.
 *
 * `unreadable` covers both shapes on purpose: today an unreadable table is a bare 500, and the
 * API is moving to 503 with the resource named, a reason and Retry-After. The console has to
 * behave the same in the window where both are in the field.
 */
export type ReadFailureKind = "offline" | "unreadable" | "refused" | "missing" | "unknown"

/**
 * The reads the console can lose, named the way the API names them in a 503 body.
 *
 * One list, used by the card's prop type, by the tabs' required reads and by the test that holds
 * the two sides together. A card that passes a name outside it does not compile, so a typo can no
 * longer suppress a diagnosis silently.
 */
export const READ_RESOURCES = [
  "cameras",
  "sites",
  "violations",
  "dashboard",
  "alert-failures",
  "alert-sounds",
  "alerts",
  "users",
] as const

export type ReadResource = (typeof READ_RESOURCES)[number]

export interface ReadFailure {
  kind: ReadFailureKind
  /** The reason the API named, in its own vocabulary (`permission_denied`, `timeout`, ...). */
  reason?: string
  /** The API's own sentence, when it sent one a person can read. */
  detail?: string
  /** Seconds the server asked for, from Retry-After. Undefined when it did not ask. */
  retryAfter?: number
  /** The resource the API named as unavailable, when it named one. */
  resource?: string
}

/** Retry-After is either a number of seconds or an HTTP date; both are legal. */
export function parseRetryAfter(value: unknown, now = Date.now()): number | undefined {
  if (typeof value === "number" && Number.isFinite(value)) return Math.max(0, Math.round(value))
  if (typeof value !== "string") return undefined
  const trimmed = value.trim()
  if (!trimmed) return undefined
  if (/^\d+$/.test(trimmed)) return Math.max(0, Number(trimmed))
  const at = Date.parse(trimmed)
  if (Number.isNaN(at)) return undefined
  return Math.max(0, Math.round((at - now) / 1000))
}

/**
 * Whether a detail string is a machine string rather than a sentence for a person.
 *
 * The API sends its sentences in English ("the database role this API runs as lacks SELECT on
 * cameras"), so the test cannot be "is it Arabic": that dropped every sentence the API wrote.
 * A machine string is recognisable by shape - one token with no spaces, a module path with a
 * colon, or an exception class name.
 */
export function looksLikeMachineDetail(value: string): boolean {
  const text = value.trim()
  if (!text) return true
  if (!/\s/.test(text)) return true
  if (/^[A-Za-z_][\w.]*(Error|Exception|Warning)$/.test(text)) return true
  if (/^[A-Za-z_][\w.]*\.(error|warning):/i.test(text)) return true
  if (/^(sqlalchemy|asyncpg|psycopg2|psycopg)\b/i.test(text)) return true
  return false
}

/** The named resource a 503 body carries, when it carries one. */
function namedResource(data: Record<string, unknown> | undefined): string | undefined {
  if (!data) return undefined
  for (const [key, value] of Object.entries(data)) {
    if (key === "reason" || key === "detail" || key === "message") continue
    if (value === "unavailable") return key
  }
  return undefined
}

export function readFailure(error: unknown): ReadFailure | null {
  if (!axios.isAxiosError(error)) return null
  const response = error.response
  // No response at all: the request never reached a server that could answer.
  if (!response) return { kind: "offline" }
  const data = response.data as Record<string, unknown> | undefined
  const reason = typeof data?.reason === "string" ? data.reason : undefined
  const rawDetail = data?.detail
  const detail =
    typeof rawDetail === "string" && !looksLikeMachineDetail(rawDetail) ? rawDetail : undefined
  const retryAfter = parseRetryAfter(response.headers?.["retry-after"])
  const resource = namedResource(data)
  if (response.status === 503 || response.status === 500)
    return { kind: "unreadable", reason, detail, retryAfter, resource }
  if (response.status === 403) return { kind: "refused", reason, detail, retryAfter, resource }
  if (response.status === 404) return { kind: "missing", reason, detail, retryAfter, resource }
  return { kind: "unknown", reason, detail, retryAfter, resource }
}

/**
 * Whether the query layer should try again on its own.
 *
 * One retry for a request that never landed, because a dropped connection is usually a moment.
 * None for a refusal or for a table the server cannot read: those do not heal inside a backoff
 * window, and repeating them is how eighteen requests leave a screen in thirty seconds. The
 * screen owns the retry in that case, on the server's own Retry-After.
 */
/**
 * When the read's one promised retry is due, or null when there is none to wait for.
 *
 * Read off the query's own state: it last failed at `errorUpdatedAt`, the API asked for
 * `retryAfter` seconds, and React Query will make the attempt itself because `shouldRetry`
 * allowed exactly one. The card prints this number; it never owns the timer that fires.
 */
export function retryDeadline(
  query: { status: string; failureCount: number; errorUpdatedAt: number },
  failure: ReadFailure | null | undefined,
): number | null {
  if (query.status !== "error") return null
  if (!failure || failure.retryAfter === undefined) return null
  if (failure.kind === "refused" || failure.kind === "missing") return null
  if (query.failureCount > 0) return null
  return query.errorUpdatedAt + failure.retryAfter * 1000
}

export function shouldRetry(failureCount: number, error: unknown): boolean {
  const failure = readFailure(error)
  if (!failure) return failureCount < 1
  if (failure.kind === "offline") return failureCount < 1
  // A table the server cannot read right now is not a permanent answer: the API named the wait.
  // One attempt, on that number, owned by the read itself. Never by a card: a card can unmount
  // and mount again, and a timer that lives in one is a request every few seconds, forever.
  if (failure.kind === "unreadable" && failure.retryAfter !== undefined) return failureCount < 1
  return false
}

/**
 * How long the read waits before the one retry it was promised, from the server's own number.
 *
 * Retry-After is the API telling the console when it may come back; a retry that ignores it is
 * either too early to succeed or later than the person watching was told.
 */
export function retryDelayMs(error: unknown): number {
  const failure = readFailure(error)
  if (failure?.retryAfter === undefined) return 1_000
  return Math.max(0, Math.round(failure.retryAfter * 1000))
}

/** The headline for a failure, in the reader's words, and never "the server is down" when it is not. */
export function failureTitle(failure: ReadFailure, databaseDown = false): string {
  if (failure.kind === "offline") return "تعذّر الوصول إلى الخادم"
  if (failure.kind === "refused") return "صلاحيات حسابك لا تتيح قراءة هذه البيانات"
  if (failure.kind === "missing") return "هذا السجل غير موجود أو خارج نطاق حسابك"
  if (databaseDown) return "قاعدة البيانات لا تستجيب الآن"
  if (failure.reason === "permission_denied") return "الخدمة لا تستطيع قراءة هذه البيانات الآن"
  return "هذه البيانات غير متاحة الآن"
}

/**
 * What is true about the rest of the screen, which is the half that stops someone closing the tab.
 */
export function failureBody(failure: ReadFailure, subject: string, databaseDown = false): string {
  if (failure.kind === "offline")
    return `لم يصل رد من الخدمة عند طلب ${subject}. تحقّق من الشبكة أو من أن الخدمة تعمل، ثم أعد المحاولة.`
  if (failure.kind === "refused")
    return `الخادم يعمل، لكن هذا الحساب لا يملك قراءة ${subject}. بقية الشاشة تعمل بما تسمح به صلاحياتك.`
  if (failure.kind === "missing")
    return `لم يعد ${subject} موجودًا، أو أنه خارج نطاق حسابك. لا شيء آخر تغيّر في الشاشة.`
  if (databaseDown)
    return `الخادم يعمل، لكن قاعدة البيانات لا تجيب، فلا يمكن قراءة ${subject} الآن. بقية الشاشة تعرض ما وصلها قبل ذلك.`
  if (failure.reason === "permission_denied")
    return `الخادم يعمل، لكن دوره في قاعدة البيانات لا يقرأ ${subject}. هذا خلل في نشر الخادم لا في حسابك؛ بقية الشاشة تعمل ببياناتها.`
  return `الخادم يعمل، لكن قراءة ${subject} فشلت. بقية الشاشة تعمل ببياناتها.`
}
