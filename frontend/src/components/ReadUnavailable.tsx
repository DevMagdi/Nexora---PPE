import { RefreshCw, TriangleAlert } from "lucide-react"
import { Button } from "@/components/ui/button"
import { failureBody, failureTitle, type ReadFailure, type ReadResource } from "@/lib/readFailure"
import { containsArabic } from "@/lib/utils"

/**
 * Whether the API's own sentence belongs on this card.
 *
 * True when the API named no resource (nothing to contradict), or when the resource it named is
 * the one this card is about. False when the sentence names a different table: the screen then
 * says which read failed without repeating a diagnosis about another one.
 */
export function attributable(failure: ReadFailure, resource: ReadResource): boolean {
  // No named resource means the API did not say which read it was about, and a sentence that
  // cannot be attributed is exactly the confident wrong diagnosis this rule exists to stop.
  if (!failure.resource) return false
  return failure.resource === resource
}

/**
 * Whether the server's own sentence belongs on the screen at all.
 *
 * Two conditions, and the second is the one the E2E pass caught: the sentence has to be about
 * this card's read (attributable), and it has to be written in the operator's script. The API
 * writes its details in English, so a 503 on the camera list printed an English paragraph under
 * «السبب الذي أبلغ به الخادم» in the middle of an all-Arabic console, while the same state on the
 * overview said nothing - the two paths differed on screen as well as in wording.
 *
 * The rule is one rule for every screen: an operator reads Arabic. The raw text is not lost - it
 * stays on ReadFailure for the log and for whoever reads the response - and the card's own
 * sentence for the state (failureTitle/failureBody) is what a person sees.
 */
export function showsServerSentence(failure: ReadFailure, resource: ReadResource): boolean {
  if (!failure.detail || !attributable(failure, resource)) return false
  // The console's one rule for what a person may be shown: it has to be in their script. The
  // same helper answers this for the toast (getErrorMessage), so a mixed sentence cannot be
  // shown in one place and hidden in the other.
  return containsArabic(failure.detail)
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
  retry,
  retryInFlight,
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
  resource: ReadResource
  /** What could not be read, in the operator's words: «قائمة الكاميرات». */
  subject: string
  retry: () => void
  /**
   * Whether an attempt is already on its way.
   *
   * The button is disabled while it is: pressing it would fire a concurrent refetch and spend
   * the single retry that was already coming, leaving the read with none. Required on purpose -
   * a default of false is the permissive hole this closes.
   */
  retryInFlight: boolean
  /** Whether the readiness probe says the database is not answering. */
  databaseDown?: boolean
  /** The sentence about the rest of the screen, when the caller has a better one. */
  scope?: string
  /** Anything the caller wants said after the retry line, such as what is disabled. */
  extra?: string
}) {
  return (
    <ReadUnavailableBody
      // A different kind of failure starts fresh state. The same failure arriving again does not:
      // that is the retry coming back empty, and remounting there is how one attempt became a
      // request every few seconds - the loop this card exists to prevent.
      key={failure.kind}
      failure={failure}
      subject={subject}
      resource={resource}
      retry={retry}
      retryInFlight={retryInFlight}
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
  retry,
  retryInFlight,
  databaseDown,
  scope,
  extra,
}: {
  failure: ReadFailure
  subject: string
  resource: ReadResource
  retry: () => void
  retryInFlight: boolean
  databaseDown: boolean
  scope?: string
  extra?: string
}) {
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
          {showsServerSentence(failure, resource) && (
            // The server's own sentence, kept exactly as it was sent and kept out of the Arabic
            // paragraph: a Latin sentence inside a right-to-left line reorders itself around the
            // Arabic and reads as neither language. Its own block, its own direction, labelled.
            //
            // Printed only when it is already in the operator's script. The API writes its
            // details in English, so on a real 503 this block is not rendered at all and the
            // card's own Arabic sentence for the state is what an operator reads - a paragraph
            // of English in the middle of an Arabic card is a language they do not read, and
            // the raw text stays on ReadFailure for the log rather than for the screen.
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
            <Button variant="outline" size="sm" onClick={retry} disabled={retryInFlight}>
              <RefreshCw />
              إعادة المحاولة الآن
            </Button>
          </div>
        </div>
      </div>
    </section>
  )
}
