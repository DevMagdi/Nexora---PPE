import { useQuery } from "@tanstack/react-query"
import {
  AlarmClock,
  CheckCheck,
  Image,
  ListChecks,
  Loader2,
  RotateCcw,
  TriangleAlert,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Empty, ErrorPanel, Loading } from "@/components/Feedback"
import { getViolationQueue } from "@/lib/api"
import { formatDate, formatTime, num, violationLabel } from "@/lib/formatters"
import {
  isOverdue,
  ownerLabel,
  overdueText,
  statusLabel,
  statusOf,
  zoneText,
} from "@/violations/lifecycle"
import { reopenReasonText, reopenTrailText } from "@/violations/reopen"
// Imported on its own line so a later edit to the list above does not have to carry it.
import { escalationText } from "@/violations/lifecycle"
import type { Camera, Violation } from "@/types"

/**
 * The supervisor's screen: what is open, what is late, and what is waiting on them.
 *
 * The three questions are answered by the server in one response, counts and examples together,
 * because a screen that counted its own page would disagree with the dashboard beside it. The
 * only action here is the one a supervisor actually takes: close the event, with the sentence
 * that says what was done.
 *
 * A closed row gets the reopen control instead of a second close, in the same row renderer, so a
 * closed violation reads the same wherever it appears. The queue's four lists filter
 * `resolved_at IS NULL` on the server, so a closed row does not reach this screen today: the
 * reopen is reachable from the violations table, which does list closed rows. The control lives
 * here as well so the two screens cannot drift apart about what a closed row offers.
 */
export default function SupervisorPage({
  cameras,
  siteId,
  canClose,
  onClose,
  onReopen,
  onEvidence,
}: {
  cameras: Camera[]
  siteId?: number
  canClose: boolean
  onClose: (event: Violation) => void
  onReopen: (event: Violation) => void
  onEvidence: (event: Violation) => void
}) {
  const query = useQuery({
    queryKey: ["violation-queue", siteId],
    queryFn: () => getViolationQueue(siteId),
    refetchInterval: 15_000,
  })
  if (query.isPending) return <Loading />
  if (query.isError) return <ErrorPanel error={query.error} retry={() => void query.refetch()} />
  const data = query.data
  const counters = [
    {
      key: "overdue",
      label: "متأخرة الآن",
      value: data.counts.overdue ?? 0,
      icon: AlarmClock,
      alert: true,
      note: "تجاوزت موعدها ولم تُغلق",
    },
    {
      key: "waiting_on_me",
      label: "بانتظارك",
      // The count comes from the server, but it only means "work waiting on you" for a role
      // that may close: an auditor or a portfolio owner reads this screen and the API answers
      // rows below its level, then refuses the closure. A figure that promises work the
      // account cannot do is the same lie as a button that 403s.
      value: data.counts.waiting_on_me ?? 0,
      icon: ListChecks,
      alert: false,
      note: canClose ? "داخل نطاق دورك" : "دورك يقرأ المخالفات ولا يغلقها",
    },
    {
      key: "open",
      label: "مفتوحة",
      value: data.counts.open ?? 0,
      icon: TriangleAlert,
      alert: false,
      note: "لم تُغلق بعد",
    },
    {
      key: "unacknowledged",
      label: "لم تُستلم",
      value: data.counts.unacknowledged ?? 0,
      icon: Loader2,
      alert: false,
      note: "لم يعلن أحد مسؤوليته عنها",
    },
  ]
  const acknowledgedOverdue = data.acknowledged_overdue
  const cameraName = (id: number) =>
    cameras.find((camera) => camera.id === id)?.name ?? `كاميرا ${id}`

  function rows(items: Violation[], emptyTitle: string, emptyNote: string) {
    if (!items.length)
      return <Empty icon={<CheckCheck />} title={emptyTitle} description={emptyNote} />
    return (
      <div className="overflow-x-auto">
        <table className="event-table">
          <thead>
            <tr>
              <th scope="col">الحدث</th>
              <th scope="col">المصدر</th>
              <th scope="col">الموعد</th>
              <th scope="col">المسؤول</th>
              <th scope="col">الإجراء</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id}>
                <td>
                  <div className="font-medium text-foreground">
                    {violationLabel(item.violation_type)}
                  </div>
                  <span className="latin mt-1 block text-[9px] tracking-wide text-muted-foreground">
                    EVT-{String(item.id).padStart(5, "0")} · {statusLabel(item)}
                  </span>
                  {reopenTrailText(item) && (
                    <span className="mt-1 block text-[10px] text-muted-foreground">
                      {reopenTrailText(item)}
                    </span>
                  )}
                  {reopenReasonText(item) && (
                    <span className="mt-0.5 block text-[10px] text-muted-foreground">
                      {reopenReasonText(item)}
                    </span>
                  )}
                </td>
                <td>
                  {cameraName(item.camera_id)}
                  {zoneText(item) && (
                    <span className="mt-1 block text-[10px] text-muted-foreground">
                      المنطقة: {zoneText(item)}
                    </span>
                  )}
                </td>
                <td>
                  {item.due_at ? (
                    <>
                      <div>{formatTime(item.due_at)}</div>
                      <div className="mt-1 text-[10px] text-muted-foreground">
                        {formatDate(item.due_at)}
                      </div>
                    </>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                  {isOverdue(item) && (
                    <span className="mt-1 block text-[10px] font-medium text-destructive">
                      {overdueText(item)}
                    </span>
                  )}
                </td>
                <td className="text-[11px]">
                  {ownerLabel(item)}
                  {escalationText(item) && (
                    <span className="mt-1 block text-[10px] text-destructive">
                      {escalationText(item)}
                    </span>
                  )}
                </td>
                <td>
                  <div className="flex gap-1">
                    <Button
                      variant="ghost"
                      size="icon"
                      disabled={!item.frame_url}
                      onClick={() => onEvidence(item)}
                      aria-label={`عرض دليل الحدث ${item.id}`}
                    >
                      <Image />
                    </Button>
                    {item.closeable && statusOf(item) === "closed" && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => onReopen(item)}
                        aria-label={`إعادة فتح الحدث ${item.id}`}
                      >
                        <RotateCcw />
                        إعادة فتح
                      </Button>
                    )}
                    {item.closeable && statusOf(item) !== "closed" && (
                      <Button variant="outline" size="sm" onClick={() => onClose(item)}>
                        <CheckCheck />
                        إغلاق
                      </Button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <section
        className="grid grid-cols-2 gap-5 xl:grid-cols-4 sm:gap-7"
        aria-label="حالة المتابعة"
      >
        {counters.map((item) => (
          <article className="panel metric-card" key={item.key}>
            <div className="flex items-center justify-between gap-3">
              <p className="text-[11px] font-medium tracking-wide text-muted-foreground">
                {item.label}
              </p>
              <span
                className={`metric-icon ${item.alert && item.value ? "!border-destructive/25 !bg-destructive-light !text-destructive" : ""}`}
              >
                <item.icon />
              </span>
            </div>
            <div
              className={`metric-value ${item.alert && item.value ? "text-destructive" : "text-foreground"}`}
            >
              {num(item.value)}
            </div>
            <p className="mt-auto pt-4 text-[10px] leading-relaxed text-muted-foreground">
              {item.note}
            </p>
          </article>
        ))}
      </section>
      <section className="panel overflow-hidden">
        <div className="panel-header">
          <div>
            <h2>متأخرة عن موعدها</h2>
            <p>
              تجاوزت موعدها ولم تُغلق، فرُفعت إلى الدور الأعلى في سلسلة الموقع. التصعيد ليس قناة
              تنبيه أخرى: ملكية الحدث هي التي انتقلت.
            </p>
          </div>
        </div>
        {rows(
          data.overdue,
          "لا يوجد متأخر",
          "كل حدث ما زال داخل موعده. يظهر هنا كل حدث تجاوز موعده ولم يُغلق بعد.",
        )}
      </section>
      <section className="panel overflow-hidden">
        <div className="panel-header">
          <div>
            <h2>بانتظارك</h2>
            <p>ما تستطيع إغلاقه بدورك الآن: ملكك أنت، وما لم يستلمه أحد بعد.</p>
          </div>
        </div>
        {!canClose && (
          <p role="status" className="notice mx-5 mt-5">
            دورك يقرأ المخالفات ولا يغلقها، فما يظهر هنا ليس عملًا ينتظرك: الإغلاق يحتاج صلاحية
            إغلاق المخالفات، وهي ليست في دورك.
          </p>
        )}
        {rows(data.waiting_on_me, "لا شيء بانتظارك", "لا يوجد حدث داخل نطاق دورك لم يُغلق بعد.")}
      </section>
      {acknowledgedOverdue && (
        <section className="panel overflow-hidden">
          <div className="panel-header">
            <div>
              <h2>مستلمة ومتأخرة</h2>
              <p>
                استلمها أحدهم وما زالت مفتوحة بعد موعدها: مسؤولية معلنة ولم تُنجز. تظهر هنا حتى
                يراها المدير دون أن يسأل.
              </p>
            </div>
          </div>
          {rows(
            acknowledgedOverdue,
            "لا شيء مستلم ومتأخر",
            "كل ما استُلم إما أُغلق أو ما زال داخل موعده.",
          )}
        </section>
      )}
      <section className="panel overflow-hidden">
        <div className="panel-header">
          <div>
            <h2>كل ما هو مفتوح</h2>
            <p>الأحدث موعدًا أولًا، حتى يظهر الأقرب إلى التأخر في أعلى القائمة.</p>
          </div>
        </div>
        {rows(data.open, "لا يوجد مفتوح", "لا توجد مخالفات مفتوحة في هذا النطاق الآن.")}
      </section>
    </div>
  )
}
