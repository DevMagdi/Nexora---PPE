import { useState } from "react"
import {
  AlarmClock,
  ArrowUpLeft,
  Cctv,
  Factory,
  FileClock,
  HardHat,
  PieChart as PieChartIcon,
  Radio,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react"
import {
  Area,
  AreaChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"
import { Button } from "@/components/ui/button"
import { Empty, ErrorPanel, Loading } from "@/components/Feedback"
import AlertFailuresPanel from "@/alerts/AlertFailuresPanel"
import { ReadUnavailableCard } from "@/components/ReadUnavailable"
import { CannotAlertSummary } from "@/cameras/CannotAlertNotice"
import { camerasWithNoPpeAlert } from "@/cameras/alerting"
import HeadStatePanel from "@/dashboard/HeadStatePanel"
import { degradedScope } from "@/dashboard/degradedScope"
import EventTable from "@/violations/EventTable"
import {
  CHART_COLORS,
  LOCALE,
  processedEvents,
  formatDate,
  formatTime,
  num,
  violationLabel,
} from "@/lib/formatters"
import { useViolations } from "@/hooks/useNexora"
import { readFailure, type ReadFailure } from "@/lib/readFailure"
import type { Camera, DashboardData, RangeKey, TabKey, Violation } from "@/types"

export default function Overview({
  data,
  loading,
  error,
  retry,
  range,
  siteId,
  cameras,
  canOperate,
  canViewAlertFailures,
  canViewRecord,
  statsFailure,
  statsRetryInFlight = false,
  camerasFailure,
  sitesCount,
  sitesFailure,
  sitesPending,
  databaseDown,
  pendingId,
  onNavigate,
  onAcknowledge,
  onClose,
  onReopen,
  onEvidence,
}: {
  data?: DashboardData
  loading: boolean
  error: unknown
  retry: () => void
  range: RangeKey
  siteId?: number
  cameras: Camera[]
  canOperate: boolean
  canViewAlertFailures: boolean
  /** The role may read the record. A live-only account is not asked for numbers it cannot see. */
  canViewRecord: boolean
  /** The dashboard read failed, with what the API said about why. */
  statsFailure?: ReadFailure | null
  /** Whether the dashboard read already has an attempt in flight, so the button is disabled. */
  statsRetryInFlight?: boolean
  /** When the dashboard read's one promised retry is due, if it has one. */
  /** The camera list failed: only the camera-derived numbers are unavailable. */
  camerasFailure?: ReadFailure | null
  /** The site list, which the sites tile can still count when the dashboard cannot be read. */
  sitesCount: number
  sitesFailure?: ReadFailure | null
  sitesPending?: boolean
  /** Whether the readiness probe says the database is not answering. */
  databaseDown?: boolean
  pendingId?: number
  onNavigate: (tab: TabKey) => void
  onAcknowledge: (id: number) => void
  onClose: (event: Violation) => void
  onReopen: (event: Violation) => void
  onEvidence: (event: Violation) => void
}) {
  const [today] = useState(() => new Date().toISOString())
  const latest = useViolations({ page_size: 5, site_id: siteId, from: data?.from, to: data?.to })
  if (!canViewRecord)
    // Not an error and not an empty state: this account has a job here, it is just not this
    // one. It gets the live screen it is allowed to use and a sentence saying so.
    return (
      <div className="space-y-6">
        <section className="industrial-hero">
          <div className="relative z-10 max-w-xl">
            <div className="eyebrow mb-3" dir="ltr">
              LIVE MONITORING
            </div>
            <h2 className="industrial-hero-title text-2xl leading-relaxed">
              حسابك للمراقبة المباشرة.
            </h2>
            <p className="mt-3 text-xs leading-[2] text-muted-foreground">
              دورك يشاهد البث المباشر فقط. الأرقام وسجل المخالفات والتصدير ليست ضمن صلاحياتك، ولو
              محتاجها كلّم مسؤول الموقع.
            </p>
            <div className="mt-5">
              <Button variant="outline" size="sm" onClick={() => onNavigate("live")}>
                <Radio />
                افتح المراقبة المباشرة
              </Button>
            </div>
          </div>
        </section>
      </div>
    )
  // Only the first load may take the screen: a refetch behind a failure must not replace the
  // cards with the spinner, because unmounting them restarts their retry countdown and turns
  // one attempt into a request every few seconds.
  if (loading && !data && !statsFailure) return <Loading />
  if (!data) {
    // The dashboard read failed. The tiles it feeds are gone, but the record and the site list
    // are read by other endpoints: the screen keeps them and says which numbers are missing,
    // instead of replacing the whole overview with "could not connect to the server".
    if (!statsFailure) return <ErrorPanel error={error} retry={retry} />
    return (
      <DegradedOverview
        failure={statsFailure}
        statsRetryInFlight={statsRetryInFlight}
        camerasFailure={camerasFailure}
        sitesCount={sitesCount}
        sitesFailure={sitesFailure}
        sitesPending={sitesPending}
        databaseDown={databaseDown}
        retry={retry}
        range={range}
        siteId={siteId}
        cameras={cameras}
        canOperate={canOperate}
        canViewAlertFailures={canViewAlertFailures}
        pendingId={pendingId}
        onNavigate={onNavigate}
        onAcknowledge={onAcknowledge}
        onClose={onClose}
        onReopen={onReopen}
        onEvidence={onEvidence}
      />
    )
  }
  const cards = [
    {
      label: "الكاميرات قيد التشغيل",
      // A number the console cannot vouch for is not printed: the camera table is unreadable and
      // a stale or zero count here would read as "no cameras running".
      value: camerasFailure ? undefined : data.running_cameras,
      suffix: camerasFailure ? undefined : `من ${num(data.total_cameras)}`,
      note: camerasFailure ? "غير متاح الآن: قائمة الكاميرات غير مقروءة" : "مصادر ذات إطارات حديثة",
      icon: Cctv,
    },
    {
      label: "الأحداث المسجّلة",
      value: data.total_events,
      note: "مخالفات مثبتة خلال الفترة",
      icon: FileClock,
    },
    {
      label: "تنبيهات تحتاج متابعة",
      value: data.open_events,
      // The window is named, because this card sits beside a seven-day count and two numbers
      // for the same idea with different windows is how a supervisor stops trusting both.
      note: `خلال ${range === "24h" ? "24 ساعة" : "7 أيام"} · ${processedEvents(data.resolved_events)}`,
      icon: TriangleAlert,
      alert: true,
    },
    {
      label: "متأخرة عن موعدها",
      value: data.overdue_events,
      // The one card that is not about the selected period: an event that fell due at 03:10
      // is still owed now, and a count that reset with the range would read as a clear plant.
      note: "تجاوزت موعدها ولم تُغلق · لا تتغير مع الفترة",
      icon: AlarmClock,
      alert: true,
    },
    { label: "المصانع والمواقع", value: data.sites, note: "ضمن نطاق العرض المحدد", icon: Factory },
  ]
  return (
    <div className="space-y-6">
      {data.detection && !data.detection.enabled ? (
        // A deployment with no model is a working console with one honest limitation, not a
        // broken page: the counts, the queue and the reports are real, and only detection is
        // off. Said once, calmly, at the top - a customer should read a limitation, not find a
        // camera feed that never draws and guess why.
        <p role="status" className="notice">
          <strong className="text-foreground">الرصد غير مُفعَّل على هذا النشر.</strong> لوحة
          المتابعة وقائمة المشرف والتقارير تعمل ببياناتها الفعلية. تحليل الصور والفيديو يحتاج محرك
          النموذج على هذا الخادم، ويعود للعمل بمجرد تفعيله.
        </p>
      ) : null}
      <CannotAlertSummary
        cameras={camerasWithNoPpeAlert(cameras)}
        camerasUnreadable={Boolean(camerasFailure)}
        onOpenCameras={() => onNavigate("cameras")}
      />
      <AlertFailuresPanel canView={canViewAlertFailures} />
      <section className="industrial-hero">
        <div className="relative z-10 flex flex-wrap items-center justify-between gap-7">
          <div className="max-w-xl">
            <div className="eyebrow mb-3" dir="ltr">
              YOUR SITE. IN SIGHT.
            </div>
            <h2 className="industrial-hero-title text-2xl leading-relaxed">
              السلامة في قلب كل عملية.
            </h2>
            <p className="mt-3 text-xs leading-[2] text-muted-foreground">
              رؤية موحّدة لمعدات الوقاية في مصانعك ومواقعك. تابع المصادر المباشرة، وثّق المخالفات،
              وامنح فريق السلامة المعلومات اللازمة للاستجابة.
            </p>
            <div className="mt-5 flex flex-wrap gap-x-5 gap-y-3">
              <span className="hero-rule">
                <HardHat />
                معدات صناعية فقط
              </span>
              <span className="hero-rule">
                <ShieldCheck />
                استدلال محلي موحّد
              </span>
              <span className="hero-rule">
                <Radio />
                {num(data.live_people)} رصد أشخاص الآن
              </span>
            </div>
          </div>
          <div className="flex min-w-[150px] flex-col gap-4 border-s border-border ps-6">
            <p className="text-xs text-muted-foreground">{formatDate(today)}</p>
            <span className={`badge ${data.running_cameras ? "badge-success" : ""}`}>
              <span className="status-dot" />
              {data.running_cameras ? "المراقبة نشطة" : "المراقبة غير مفعّلة"}
            </span>
            <Button
              variant="outline"
              size="sm"
              onClick={() => onNavigate(canOperate && !cameras.length ? "cameras" : "live")}
            >
              {canOperate && !cameras.length ? "إضافة أول كاميرا" : "فتح البث المباشر"}
              <ArrowUpLeft />
            </Button>
          </div>
        </div>
      </section>
      <section
        className="grid grid-cols-2 gap-5 xl:grid-cols-5 sm:gap-7"
        aria-label="مؤشرات التشغيل"
      >
        {cards.map((item) => (
          <article className="panel metric-card" key={item.label}>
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
              {item.suffix && (
                <span className="ms-2 text-sm text-muted-foreground">{item.suffix}</span>
              )}
            </div>
            <p className="mt-auto pt-4 text-[10px] leading-relaxed text-muted-foreground">
              {item.note}
            </p>
          </article>
        ))}
      </section>
      {data.head_states && data.head_states.samples > 0 && (
        <HeadStatePanel heads={data.head_states} />
      )}
      <div className="grid gap-7 xl:grid-cols-[1.7fr_1fr]">
        <section className="panel min-w-0">
          <div className="panel-header">
            <div>
              <h2>نشاط السلامة</h2>
              <p>{range === "24h" ? "آخر 24 ساعة، مجمّعة بالساعة" : "آخر 7 أيام، مجمّعة باليوم"}</p>
            </div>
            <span className="flex items-center gap-2 text-[10px] text-muted-foreground">
              <span className="size-2 rounded-full" style={{ background: "var(--chart-gold)" }} />
              الأحداث
            </span>
          </div>
          <div
            className="h-[280px] px-3 pb-4 pt-6"
            dir="ltr"
            role="img"
            aria-label={`رسم نشاط السلامة: ${data.total_events} حدث`}
          >
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data.series} margin={{ top: 5, right: 15, bottom: 5, left: -25 }}>
                <defs>
                  <linearGradient id="mantik-activity-fill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="var(--chart-gold)" stopOpacity={0.22} />
                    <stop offset="95%" stopColor="var(--chart-gold)" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="var(--chart-grid)" strokeDasharray="3 6" vertical={false} />
                <XAxis
                  dataKey="timestamp"
                  tickFormatter={(value) =>
                    range === "24h"
                      ? formatTime(value)
                      : new Date(value).toLocaleDateString(LOCALE, { weekday: "short" })
                  }
                  tick={{ fontSize: 10, fill: "var(--chart-axis)" }}
                  tickLine={false}
                  axisLine={false}
                  minTickGap={28}
                />
                <YAxis
                  tick={{ fontSize: 10, fill: "var(--chart-axis)" }}
                  allowDecimals={false}
                  tickLine={false}
                  axisLine={false}
                />
                <Tooltip
                  content={({ active, payload, label }) =>
                    active && payload?.length ? (
                      <div className="chart-tooltip" dir="rtl">
                        <p>
                          {range === "24h" ? formatTime(String(label)) : formatDate(String(label))}
                        </p>
                        <p className="mt-1 text-foreground">{num(Number(payload[0].value))} حدث</p>
                      </div>
                    ) : null
                  }
                />
                <Area
                  type="monotone"
                  dataKey="count"
                  stroke="var(--chart-gold)"
                  strokeWidth={2}
                  fill="url(#mantik-activity-fill)"
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </section>
        <section className="panel min-w-0">
          <div className="panel-header">
            <div>
              <h2>توزيع المخالفات</h2>
              <p>حسب نوع معدات الوقاية</p>
            </div>
          </div>
          {data.total_events ? (
            <div className="px-6 pb-6">
              <div
                className="relative h-[180px]"
                dir="ltr"
                role="img"
                aria-label="التوزيع النسبي للمخالفات"
              >
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={data.breakdown}
                      dataKey="count"
                      nameKey="type"
                      innerRadius={58}
                      outerRadius={75}
                      stroke="var(--card)"
                      strokeWidth={4}
                      paddingAngle={3}
                      isAnimationActive={false}
                    >
                      {data.breakdown.map((item, index) => (
                        <Cell key={item.type} fill={CHART_COLORS[index % CHART_COLORS.length]} />
                      ))}
                    </Pie>
                  </PieChart>
                </ResponsiveContainer>
                <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                  <span className="latin text-2xl">{num(data.total_events)}</span>
                  <span className="mt-1 text-[10px] text-muted-foreground">إجمالي الأحداث</span>
                </div>
              </div>
              <div className="space-y-2.5">
                {data.breakdown.map((item, index) => (
                  <div className="flex items-center justify-between text-[11px]" key={item.type}>
                    <span className="flex items-center gap-2 text-muted-foreground">
                      <span
                        className="size-2 rounded-sm"
                        style={{ background: CHART_COLORS[index % CHART_COLORS.length] }}
                      />
                      {violationLabel(item.type)}
                    </span>
                    <span className="latin">{num(item.count)}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <Empty
              icon={<PieChartIcon />}
              title="لا توجد مخالفات مسجّلة"
              description="سيظهر توزيع الأحداث عند توفّر بيانات فعلية."
            />
          )}
        </section>
      </div>
      <section className="panel">
        <div className="panel-header">
          <div>
            <h2>آخر الأحداث</h2>
            <p>سجل الرصد الصناعي خلال الفترة المحددة</p>
          </div>
          <Button variant="ghost" size="sm" onClick={() => onNavigate("violations")}>
            عرض السجل
            <ArrowUpLeft />
          </Button>
        </div>
        {latest.isPending ? (
          <Loading />
        ) : latest.isError ? (
          <ErrorPanel error={latest.error} retry={() => void latest.refetch()} />
        ) : (
          <EventTable
            items={latest.data.items}
            cameras={cameras}
            canOperate={canOperate}
            pendingId={pendingId}
            onAcknowledge={onAcknowledge}
            onClose={onClose}
            onReopen={onReopen}
            onEvidence={onEvidence}
          />
        )}
      </section>
      <p className="text-[10px] leading-relaxed text-muted-foreground">
        الإحصائيات تمثّل أحداث الرصد، وليست عدداً فريداً للعاملين أو قياساً لنسبة الالتزام. مراجعة
        مشرف السلامة ضرورية قبل اتخاذ إجراء.
      </p>
    </div>
  )
}

/**
 * The overview when the dashboard read failed: what the other reads can still say.
 *
 * The rule is per tile. A count that comes from the violation record is real and is shown; a
 * count that needs the camera table or the dashboard aggregate says "غير متاح الآن" instead of
 * printing a zero, because a zero here reads as "no cameras running" and that is a different
 * sentence from "we cannot read the camera table".
 */
type TileState = "value" | "pending" | "unavailable"

function DegradedOverview({
  failure,
  statsRetryInFlight = false,
  camerasFailure,
  sitesCount,
  sitesFailure,
  sitesPending,
  databaseDown,
  retry,
  range,
  siteId,
  cameras,
  canOperate,
  canViewAlertFailures,
  pendingId,
  onNavigate,
  onAcknowledge,
  onClose,
  onReopen,
  onEvidence,
}: {
  failure: ReadFailure
  /** When the dashboard read's one promised retry is due, if it has one. */
  statsRetryInFlight?: boolean
  camerasFailure?: ReadFailure | null
  sitesCount: number
  sitesFailure?: ReadFailure | null
  sitesPending?: boolean
  databaseDown?: boolean
  retry: () => void
  range: RangeKey
  siteId?: number
  cameras: Camera[]
  canOperate: boolean
  canViewAlertFailures: boolean
  pendingId?: number
  onNavigate: (tab: TabKey) => void
  onAcknowledge: (id: number) => void
  onClose: (event: Violation) => void
  onReopen: (event: Violation) => void
  onEvidence: (event: Violation) => void
}) {
  // Read from the violation record directly: it is the table behind the numbers that still work.
  const events = useViolations({ page_size: 5, site_id: siteId })
  // The last failed attempt, kept while the retry runs: `error` is cleared during a refetch.
  const eventsFailure = readFailure(events.failureReason ?? events.error)
  const open = useViolations({ page_size: 1, status: "open", site_id: siteId })
  const unavailable = "غير متاح الآن"
  // Three states, not two: a count that has not arrived yet is not the same sentence as a count
  // that cannot be read, and neither of them is a zero.
  const state = (query: { isPending: boolean; isError: boolean }): TileState =>
    query.isPending ? "pending" : query.isError ? "unavailable" : "value"
  const tiles: {
    label: string
    state: TileState
    value?: number
    note: string
    icon: typeof Cctv
  }[] = [
    {
      label: "الأحداث المسجّلة",
      state: state(events),
      value: events.data?.total,
      note: "من سجل المخالفات مباشرة",
      icon: FileClock,
    },
    {
      label: "تنبيهات تحتاج متابعة",
      state: state(open),
      value: open.data?.total,
      note: "مفتوحة في السجل",
      icon: TriangleAlert,
    },
    {
      label: "الكاميرات قيد التشغيل",
      state: "unavailable",
      note: camerasFailure ? "قائمة الكاميرات نفسها غير مقروءة" : "تحتاج قراءة جدول الكاميرات",
      icon: Cctv,
    },
    {
      label: "متأخرة عن موعدها",
      state: "unavailable",
      note: "يحتاج قراءة لوحة المتابعة",
      icon: AlarmClock,
    },
    {
      label: "المصانع والمواقع",
      // A failed site list is not "no sites": it says the count is unavailable, like the rest.
      state: sitesFailure ? "unavailable" : sitesPending ? "pending" : "value",
      value: sitesFailure ? undefined : sitesCount,
      note: sitesFailure ? "قائمة المواقع غير مقروءة" : "من قائمة المواقع",
      icon: Factory,
    },
  ]
  return (
    <div className="space-y-6">
      <ReadUnavailableCard
        failure={failure}
        subject="لوحة المتابعة"
        resource="dashboard"
        retry={retry}
        retryInFlight={statsRetryInFlight}
        databaseDown={databaseDown}
        // Composed from the reads this screen actually lost, not written here: the line used to
        // promise the violation log whatever state it was in.
        scope={degradedScope({ violations: eventsFailure, sites: sitesFailure })}
        extra={`نطاق العرض المحدد (${range === "24h" ? "24 ساعة" : "7 أيام"}) لا يُطبَّق على أرقام السجل هنا، لأنها تُقرأ بلا نطاق.`}
      />
      <CannotAlertSummary
        cameras={camerasWithNoPpeAlert(cameras)}
        camerasUnreadable={Boolean(camerasFailure)}
        onOpenCameras={() => onNavigate("cameras")}
      />
      <AlertFailuresPanel canView={canViewAlertFailures} />
      <section
        className="grid grid-cols-2 gap-5 xl:grid-cols-5 sm:gap-7"
        aria-label="مؤشرات التشغيل"
      >
        {tiles.map((item) => (
          <article className="panel metric-card" key={item.label}>
            <div className="flex items-center justify-between gap-3">
              <p className="text-[11px] font-medium tracking-wide text-muted-foreground">
                {item.label}
              </p>
              <span className="metric-icon">
                <item.icon />
              </span>
            </div>
            <div className="metric-value text-foreground">
              {item.state === "value" && item.value !== undefined ? (
                num(item.value)
              ) : item.state === "pending" ? (
                <span className="text-muted-foreground">—</span>
              ) : (
                <span className="text-sm font-normal text-muted-foreground">{unavailable}</span>
              )}
            </div>
            <p className="mt-auto pt-4 text-[10px] leading-relaxed text-muted-foreground">
              {item.note}
            </p>
          </article>
        ))}
      </section>
      <section className="panel">
        <div className="panel-header">
          <div>
            <h2>آخر الأحداث</h2>
            <p>من سجل المخالفات مباشرة، بلا نطاق زمني</p>
          </div>
          <Button variant="ghost" size="sm" onClick={() => onNavigate("violations")}>
            عرض السجل
            <ArrowUpLeft />
          </Button>
        </div>
        {eventsFailure ? (
          // Named, like the card above, and from the first failed attempt: the record is another
          // read, and while its retry runs the panel must not go back to a spinner.
          <div className="p-6">
            <ReadUnavailableCard
              failure={eventsFailure}
              subject="سجل المخالفات"
              resource="violations"
              retry={() => void events.refetch()}
              retryInFlight={events.fetchStatus === "fetching"}
              databaseDown={databaseDown}
            />
          </div>
        ) : events.isPending ? (
          <Loading />
        ) : events.isError ? (
          <ErrorPanel error={events.error} retry={() => void events.refetch()} />
        ) : (
          <EventTable
            items={events.data?.items ?? []}
            cameras={cameras}
            canOperate={canOperate}
            pendingId={pendingId}
            onAcknowledge={onAcknowledge}
            onClose={onClose}
            onReopen={onReopen}
            onEvidence={onEvidence}
          />
        )}
      </section>
      <p className="text-[10px] leading-relaxed text-muted-foreground">
        الرسوم البيانية تحتاج قراءة لوحة المتابعة، وهي غير متاحة الآن. الإحصائيات تمثّل أحداث الرصد،
        وليست عدداً فريداً للعاملين أو قياساً لنسبة الالتزام.
      </p>
    </div>
  )
}
