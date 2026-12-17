import { useQuery } from "@tanstack/react-query"
import { TriangleAlert } from "lucide-react"
import { getAlertFailures } from "@/lib/api"
import { missedAlerts, missedLastWeek, shownOfTotal } from "@/lib/formatters"
import { reasonLabel } from "@/alerts/reasons"

/**
 * Alerts that did not go out.
 *
 * Every send writes a row, including the failures with the handler's own reason, and nothing
 * read that table: a supervisor whose phone received nothing saw a calm screen and had no way
 * to learn the channel was broken. This panel is that read, on the page they already open.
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
  const {
    can_deliver: canDeliver,
    delivery_message: deliveryMessage,
    delivery_summary: deliverySummary,
    unattributed_count: unattributed,
    recent,
  } = failures.data
  const { last_7_days: lastWeek, previous_7_days: previousWeek } = failures.data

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

  if (lastWeek === 0 && recent.length === 0) return null

  const worse = previousWeek === 0 ? lastWeek > 0 : lastWeek > previousWeek

  return (
    <section className="notice notice-error" role="status" aria-live="polite">
      <div className="flex items-start gap-3">
        <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0 flex-1">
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
        </div>
      </div>
    </section>
  )
}
