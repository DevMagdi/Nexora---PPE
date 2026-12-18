import { useQuery } from "@tanstack/react-query"
import { TriangleAlert } from "lucide-react"
import { getAlertFailures } from "@/lib/api"
import { missedAlerts, missedLastWeek, num, shownOfTotal } from "@/lib/formatters"
import { reasonLabel } from "@/alerts/reasons"
import type { AlertFailureSummary } from "@/types"

/**
 * Alerts that did not go out, and the ones the work-zone gate stopped before they existed.
 *
 * Every send writes a row, including the failures with the handler's own reason, and nothing
 * read that table: a supervisor whose phone received nothing saw a calm screen and had no way
 * to learn the channel was broken. This panel is that read, on the page they already open.
 *
 * The zone-gate rows are the other silence. An operator looking for a missing alert has to be
 * able to tell "the camera sees nothing" from "the zone covers nothing", so a site whose gate
 * threw detections away shows here even when every channel is working.
 */
export default function AlertFailuresPanel({ canView }: { canView: boolean }) {
  const failures = useQuery({
    queryKey: ["alert-failures"],
    queryFn: getAlertFailures,
    // Asked only of an account that may read it: a contractor and a viewer were otherwise
    // refused every sixty seconds on a screen that had nothing for them.
    enabled: canView,
    refetchInterval: 60_000,
  })

  if (!canView || failures.isError || !failures.data) return null
  return <AlertFailureNotice summary={failures.data} />
}

/** The panel itself, given the summary: the query above is the only part that needs a page. */
export function AlertFailureNotice({ summary }: { summary: AlertFailureSummary }) {
  const {
    can_deliver: canDeliver,
    delivery_message: deliveryMessage,
    delivery_summary: deliverySummary,
    unattributed_count: unattributed,
    recent,
  } = summary
  const { last_7_days: lastWeek, previous_7_days: previousWeek } = summary
  const gate = summary.zone_gate ?? []
  const suppressed = summary.suppressed ?? []
  const suppressedByReason = summary.suppressed_by_reason ?? {}

  // No configured channel is the worst state there is: nothing reaches anyone, and a calm screen
  // would say the site is fine. It is stated first and on its own.
  if (!canDeliver) {
    return (
      <section className="notice notice-error" role="alert">
        <div className="flex items-start gap-3">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <div>
            <p className="text-xs font-medium">التنبيهات لا تصل إلى أي شخص</p>
            <p className="mt-1 text-[11px] text-muted-foreground">{deliveryMessage}</p>
          </div>
        </div>
      </section>
    )
  }

  const hasFailures = lastWeek > 0 || recent.length > 0
  // Nothing was lost, nothing was gated and nothing was held back: no panel to show.
  if (!hasFailures && gate.length === 0 && suppressed.length === 0) return null

  const worse = previousWeek === 0 ? lastWeek > 0 : lastWeek > previousWeek

  return (
    <section
      className={hasFailures ? "notice notice-error" : "notice"}
      role="status"
      aria-live="polite"
    >
      <div className="flex items-start gap-3">
        <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          {hasFailures && (
            <>
              <p className="text-xs font-medium">
                {missedAlerts(lastWeek)}
                {worse && previousWeek > 0 ? ` — ${missedLastWeek(previousWeek)}` : ""}
              </p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                القناة التي لا تُرسل لا تُنبّه أحدًا، فالصمت هنا ليس سلامة. راجع السبب أدناه وأصلح
                القناة.
              </p>
              {/* Said next to the failures so a supervisor can tell a broken second channel from a
              site where nothing reaches anyone at all. */}
              {deliverySummary && (
                <p className="mt-1 text-[11px] text-muted-foreground">{deliverySummary}</p>
              )}
              {/* A failure recorded before a violation existed names no site, so a site-confined
              account sees it too. Said here rather than left as a row that looks misplaced. */}
              {unattributed > 0 && (
                <p className="mt-1 text-[11px] text-muted-foreground">
                  التنبيهات التي فُقدت قبل تسجيل المخالفة لا تحمل موقعًا، فتُعرض لكل حساب.
                </p>
              )}
              {recent.length < lastWeek && (
                <p className="mt-1 text-[11px] text-muted-foreground">
                  {shownOfTotal(recent.length, lastWeek)}
                </p>
              )}
              <ul className="mt-2 space-y-1 text-[11px]">
                {recent.slice(0, 5).map((row) => (
                  <li key={row.id}>
                    <div className="flex flex-wrap items-center gap-x-2">
                      {/* The backend that emits the handler type also names it; the key is only the last resort. */}
                      <span className="font-medium">{row.channel || row.handler_type}</span>
                      {row.camera && <span className="text-muted-foreground">{row.camera}</span>}
                    </div>
                    {/* Arabic for the code; the channel's own sentence is the tooltip, because it
                    is written for whoever is fixing the channel, not for the supervisor. */}
                    <p className="text-muted-foreground" title={row.detail ?? undefined}>
                      {reasonLabel(row.code)}
                    </p>
                  </li>
                ))}
              </ul>
            </>
          )}
          {gate.length > 0 && (
            <div className={hasFailures ? "mt-3 border-t border-border pt-3" : undefined}>
              <p className="text-xs font-medium">رصدات خارج منطقة العمل لم تُحتسب</p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                رصدها النظام ولم يُرفع لها تنبيه، لأنها لم تُطابق منطقة عمل مرسومة على الكاميرا.
              </p>
              <ul className="mt-2 space-y-1 text-[11px]">
                {gate.map((row) => (
                  <li key={row.camera} className="flex flex-wrap items-baseline gap-x-3">
                    <span className="font-medium">{row.camera}</span>
                    <span className="text-muted-foreground">
                      آخر ساعة <span className="latin text-foreground">{num(row.last_hour)}</span>
                    </span>
                    <span className="text-muted-foreground">
                      آخر 24 ساعة <span className="latin text-foreground">{num(row.last_day)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {suppressed.length > 0 && (
            <div
              className={
                hasFailures || gate.length > 0 ? "mt-3 border-t border-border pt-3" : undefined
              }
            >
              <p className="text-xs font-medium">تنبيهات حقيقية لم تُرسل بقرار من قواعد التكرار</p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                رصدها النظام كمخالفة، لكن الـcooldown أو الـrearm منعا إرسالها. ليست تنبيهات
                مُسلَّمة، وليست أعطالًا في القناة: قرار ألا نقول، مكتوب هنا بدل أن يبدو ليلًا
                هادئًا.
                {(suppressedByReason.cooldown ?? 0) + (suppressedByReason.rearm ?? 0) > 0 && (
                  <>
                    {" "}
                    آخر 24 ساعة: {num(suppressedByReason.cooldown ?? 0)} بسبب الـcooldown و
                    {num(suppressedByReason.rearm ?? 0)} بسبب الـrearm.
                  </>
                )}
              </p>
              <ul className="mt-2 space-y-1 text-[11px]">
                {suppressed.map((row) => (
                  <li key={row.camera} className="flex flex-wrap items-baseline gap-x-3">
                    <span className="font-medium">{row.camera}</span>
                    <span className="text-muted-foreground">
                      آخر ساعة <span className="latin text-foreground">{num(row.last_hour)}</span>
                    </span>
                    <span className="text-muted-foreground">
                      آخر 24 ساعة <span className="latin text-foreground">{num(row.last_day)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
