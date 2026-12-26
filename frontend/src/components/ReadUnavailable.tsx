import { RefreshCw, TriangleAlert } from "lucide-react"
import { Button } from "@/components/ui/button"
import { useRetryCountdown } from "@/hooks/useRetryCountdown"
import { failureBody, failureTitle, type ReadFailure } from "@/lib/readFailure"

/**
 * Whether the API's own sentence belongs on this card.
 *
 * True when the API named no resource (nothing to contradict), or when the resource it named is
 * the one this card is about. False when the sentence names a different table: the screen then
 * says which read failed without repeating a diagnosis about another one.
 */
export function attributable(failure: ReadFailure, resource?: string): boolean {
  if (!resource) return true
  // No named resource means the API did not say which read it was about, and a sentence that
  // cannot be attributed is exactly the confident wrong diagnosis this rule exists to stop.
  if (!failure.resource) return false
  return failure.resource === resource
}

/**
 * A read that failed, on the screen it belongs to, with the server's own wait honoured.
 *
 * The screen stays: this is a block inside it, not a replacement for it. Three things it does
 * that the old full-page card did not:
 * - it names the state the API reported (unreachable, refused, a table it cannot read, a database
 *   that is not answering) instead of calling every one of them "could not connect";
 * - it retries once, on the server's Retry-After, with the seconds on screen, and does not retry
 *   at all while a refusal stands;
 * - it says what the rest of the screen is still showing.
 */
export function ReadUnavailableCard({
  failure,
  subject,
  resource,
  retryScheduled = false,
  retry,
  databaseDown = false,
  scope,
  extra,
}: {
  failure: ReadFailure
  /**
   * The read this card is about, in the API's vocabulary (`cameras`, `violations`, ...).
   *
   * The server's sentence is printed only when the API attributed the failure to this read. A
   * card that repeats a sentence naming another table sends the reader to grant permission on
   * the wrong one, which is worse than saying nothing.
   */
  resource?: string
  /** What could not be read, in the operator's words: «قائمة الكاميرات». */
  subject: string
  /**
   * Whether a retry is actually scheduled for this read right now.
   *
   * The countdown is a promise: whoever reads it waits instead of pressing the button. A read
   * whose retry has been cancelled - its query unobserved after the screen switched branches -
   * must show the button alone rather than a clock that counts to nothing.
   */
  retryScheduled?: boolean
  retry: () => void
  /** Whether the readiness probe says the database is not answering. */
  databaseDown?: boolean
  /** The sentence about the rest of the screen, when the caller has a better one. */
  scope?: string
  /** Anything the caller wants said after the retry line, such as what is disabled. */
  extra?: string
}) {
  return (
    <ReadUnavailableBody
      // A different kind of failure starts its own wait. The same failure arriving again does
      // not: that is the retry coming back empty, and restarting the countdown there would turn
      // one attempt into an endless one - the loop this card exists to prevent.
      key={failure.kind}
      failure={failure}
      subject={subject}
      resource={resource}
      retryScheduled={retryScheduled}
      retry={retry}
      databaseDown={databaseDown}
      scope={scope}
      extra={extra}
    />
  )
}

function ReadUnavailableBody({
  failure,
  subject,
  resource,
  retryScheduled,
  retry,
  databaseDown,
  scope,
  extra,
}: {
  failure: ReadFailure
  subject: string
  resource?: string
  /**
   * Whether a retry is actually scheduled for this read right now.
   *
   * The countdown is a promise: a person who reads it waits instead of pressing the button. A
   * read whose retry was cancelled - its query unobserved after the screen switched branches -
   * must show the button alone rather than a clock that counts to nothing.
   */
  retryScheduled?: boolean
  retry: () => void
  databaseDown: boolean
  scope?: string
  extra?: string
}) {
  const { secondsLeft: scheduledSeconds, dismiss } = useRetryCountdown(failure)
  // No scheduled retry, no clock: the manual button is the whole offer.
  const secondsLeft = retryScheduled ? scheduledSeconds : null
  return (
    <section role="alert" className="notice notice-error">
      <div className="flex items-start gap-3">
        <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-destructive">
            {failureTitle(failure, databaseDown)}
          </p>
          <p className="mt-1 text-[11px] leading-relaxed">
            {failureBody(failure, subject, databaseDown)}
          </p>
          {failure.detail && attributable(failure, resource) && (
            // The server's own sentence, kept exactly as it was sent and kept out of the Arabic
            // paragraph: a Latin sentence inside a right-to-left line reorders itself around the
            // Arabic and reads as neither language. Its own block, its own direction, labelled.
            <div className="mt-2 rounded-sm border border-border/70 bg-muted/40 px-2 py-1.5">
              <p className="text-[10px] text-muted-foreground">السبب التقني كما أرسله الخادم</p>
              <p
                dir="ltr"
                lang="en"
                className="latin mt-1 text-left font-mono text-[10px] leading-relaxed break-words text-muted-foreground"
              >
                {failure.detail}
              </p>
            </div>
          )}
          {scope && <p className="mt-1 text-[11px] text-muted-foreground">{scope}</p>}
          {extra && <p className="mt-1 text-[11px] text-muted-foreground">{extra}</p>}
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                dismiss()
                retry()
              }}
            >
              <RefreshCw />
              إعادة المحاولة الآن
            </Button>
            {secondsLeft !== null && (
              // The countdown is the promise: one attempt, on the server's number, and nothing in
              // between. A supervisor can see the screen is waiting rather than stuck.
              <span role="status" className="text-[11px] text-muted-foreground">
                إعادة المحاولة تلقائيًا بعد{" "}
                <span className="latin text-foreground">{secondsLeft}</span> ثانية
              </span>
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
