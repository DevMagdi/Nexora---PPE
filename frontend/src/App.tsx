import { useEffect, useRef, useState, type ReactNode } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { CheckCircle2, X } from "lucide-react"
import Sidebar from "@/layout/Sidebar"
import Topbar from "@/layout/Topbar"
import Overview from "@/dashboard/Overview"
import LivePage from "@/dashboard/LivePage"
import UploadsPage from "@/dashboard/UploadsPage"
import SitesPage from "@/dashboard/SitesPage"
import UsersPage from "@/dashboard/UsersPage"
import CamerasPage from "@/cameras/CamerasPage"
import ViolationsPage from "@/violations/ViolationsPage"
import SupervisorPage from "@/violations/SupervisorPage"
import CloseDialog from "@/violations/CloseDialog"
import ReopenDialog from "@/violations/ReopenDialog"
import AuditLogPage from "@/audit/AuditLogPage"
import ReportsPage from "@/reports/ReportsPage"
import AlertSoundPage from "@/alerts/AlertSoundPage"
import AlertSoundWatcher from "@/alerts/AlertSoundWatcher"
import Modal from "@/components/Modal"
import ScreenBoundary from "@/components/ScreenBoundary"
import { Empty, ErrorPanel, Loading } from "@/components/Feedback"
import { ReadUnavailableCard } from "@/components/ReadUnavailable"
import { Button } from "@/components/ui/button"
import {
  useCameras,
  useDashboard,
  useDetection,
  useHealth,
  useReadiness,
  useRefresh,
  useSites,
  useSystem,
} from "@/hooks/useNexora"
import {
  acknowledgeViolation,
  closeViolation,
  logout,
  reopenViolation,
  resolveFrameUrl,
} from "@/lib/api"
import { TAB_TITLES, formatDate, formatTime, tabLabel } from "@/lib/formatters"
import { canDo } from "@/lib/capabilities"
import { getErrorMessage } from "@/lib/utils"
import { detectionGate } from "@/lib/detection"
import { useLastFailure } from "@/hooks/useLastFailure"
import { readFailure, type ReadFailure } from "@/lib/readFailure"
import {
  READ_LABEL,
  blockingRead,
  degradedReads,
  type SharedReadName,
  type SharedReadState,
} from "@/lib/sharedReads"
import type {
  MeResponse,
  RangeKey,
  TabKey,
  Violation,
  ViolationClosePayload,
  ViolationReopenPayload,
} from "@/types"

const DESCRIPTIONS: Record<TabKey, string> = {
  overview: "رؤية تشغيلية موحّدة للسلامة في مصانعك ومواقعك الصناعية.",
  live: "راقب معدات الوقاية والمخالفات من مصادر موقعك، في الوقت الفعلي.",
  cameras: "إعداد مصادر المراقبة وربطها بالمصانع والمواقع وقواعد السلامة.",
  uploads: "استدلال صناعي على صور ومقاطع من موقع العمل، باستخدام الكاشف نفسه.",
  violations: "راجع الأدلة المرئية، تابع الأحداث المفتوحة، ووثّق المعالجة.",
  supervisor: "ما هو مفتوح، وما تأخر عن موعده، وما ينتظر إجراءك أنت.",
  reports: "تقرير وردية عربي قابل للطباعة، يعرض المخالفات وتغطية الكاميرات معًا.",
  sites: "نظّم مصادر المراقبة حسب المصانع ومواقع الإنشاء والورش والمستودعات.",
  users: "وصول واضح لكل دور على الموقع، مع إدارة محلية للحسابات.",
  alerts: "لكل نوع إنذار صوته: افتراضي، ولكل موقع وكاميرا تخصيصه.",
  audit: "سجل التدقيق: من فعل ماذا ومتى، وحكم المدقق على سلامة سلسلة الأختام.",
}
/** The first screen this account can actually use, so nobody lands on a screen that refuses them. */
function landingTab(user: MeResponse): TabKey {
  if (canDo(user, "view_violations")) return "overview"
  if (canDo(user, "view_live")) return "live"
  return "overview"
}

function validTab(value: string, user: MeResponse): TabKey {
  if (
    !(value in TAB_TITLES) ||
    (value === "overview" && !canDo(user, "view_violations")) ||
    ((value === "live" || value === "cameras") && !canDo(user, "view_live")) ||
    (value === "supervisor" && !canDo(user, "view_violations")) ||
    (value === "users" && !canDo(user, "manage_users")) ||
    (value === "alerts" && !canDo(user, "manage_alert_sounds")) ||
    (value === "uploads" && !canDo(user, "manage_cameras")) ||
    (value === "reports" && !canDo(user, "view_reports")) ||
    (value === "audit" && !canDo(user, "view_audit"))
  )
    return landingTab(user)
  return value as TabKey
}

export default function App({ user }: { user: MeResponse }) {
  const [tab, setTab] = useState<TabKey>(() => validTab(window.location.hash.slice(1), user))
  const [mobile, setMobile] = useState(false)
  const [range, setRange] = useState<RangeKey>("24h")
  const [site, setSite] = useState("")
  const [selected, setSelected] = useState<number | null>(null)
  const [evidence, setEvidence] = useState<Violation | null>(null)
  // The violation whose closure is being written. The dialog owns the words; this owns which
  // row they belong to, so both the list and the supervisor screen open the same form.
  const [closing, setClosing] = useState<Violation | null>(null)
  // The closed violation whose reopen is being written. Same shape as the closure above: the
  // dialog owns the words, this owns which row they belong to.
  const [reopening, setReopening] = useState<Violation | null>(null)
  const [toast, setToast] = useState<{ message: string; error: boolean } | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const canViewLive = canDo(user, "view_live")
  const canViewRecord = canDo(user, "view_violations")
  const cameras = useCameras(canViewLive)
  const sites = useSites()
  const system = useSystem(canDo(user, "view_model_identity"))
  // Whether this deployment can detect at all. Fetched by the shell for every account, because
  // the two screens that offer detection work are read by roles without `view_model_identity`.
  const detector = useDetection()
  const health = useHealth()
  // The same probe the cards read, so the top bar and a card can never disagree about whether
  // the server is reachable: one answer, one sentence.
  const readiness = useReadiness()
  const stats = useDashboard(range, site ? Number(site) : undefined, canViewRecord)
  const refresh = useRefresh()
  const client = useQueryClient()
  // The screens ask what the account may do; the role name alone no longer decides.
  // Each screen asks for the capability it actually needs, instead of one flag standing in for
  // every kind of permission.
  const canResolve = canDo(user, "resolve_violations")
  const canManageCameras = canDo(user, "manage_cameras")
  const canManageSounds = canDo(user, "manage_alert_sounds")
  const notify = (message: string, error = false) => setToast({ message, error })
  // The outage is over: the reads that failed recover on their own, so a panel does not stay
  // dead until somebody clicks. Only on the transition, never on every healthy render.
  // A recovery is a change between two answers the probe actually gave. The first answer is the
  // screen's first load, not a recovery: invalidating on it fetched every read a second time
  // behind its own first request, and that second request spent the one retry the API promised.
  const lastProbe = useRef<string | undefined>(undefined)
  const probeStatus = readiness.data?.status
  useEffect(() => {
    if (!probeStatus) return
    const previous = lastProbe.current
    if (probeStatus === "ok" && previous !== undefined && previous !== "ok") {
      for (const key of ["cameras", "dashboard", "violations", "alert-failures", "alert-sounds"])
        void client.invalidateQueries({ queryKey: [key] })
    }
    lastProbe.current = probeStatus
  }, [probeStatus, client])
  const acknowledge = useMutation({
    mutationFn: acknowledgeViolation,
    onSuccess: async () => {
      await refresh()
      notify("تم استلام الحدث وتسجيل المسؤول عنه")
    },
    onError: (error) => notify(getErrorMessage(error), true),
  })
  const close = useMutation({
    mutationFn: (input: { id: number; payload: ViolationClosePayload }) =>
      closeViolation(input.id, input.payload),
    onSuccess: async () => {
      setClosing(null)
      await refresh()
      notify("تم إغلاق الحدث وتوثيق الإجراء في سجل التدقيق")
    },
    onError: (error) => notify(getErrorMessage(error), true),
  })
  const reopen = useMutation({
    mutationFn: (input: { id: number; payload: ViolationReopenPayload }) =>
      reopenViolation(input.id, input.payload),
    onSuccess: async () => {
      setReopening(null)
      await refresh()
      notify("أُعيد فتح الحدث وسُجّل السبب في سجل التدقيق")
    },
    onError: (error) => notify(getErrorMessage(error), true),
  })
  const signOut = useMutation({
    mutationFn: logout,
    onSuccess: () => {
      client.clear()
      window.location.assign("/")
    },
    onError: (error) => notify(getErrorMessage(error), true),
  })

  useEffect(() => {
    const change = () => setTab(validTab(window.location.hash.slice(1), user))
    window.addEventListener("hashchange", change)
    return () => window.removeEventListener("hashchange", change)
  }, [user])
  useEffect(() => {
    if (!toast) return
    const timeout = setTimeout(() => setToast(null), toast.error ? 8000 : 4500)
    return () => clearTimeout(timeout)
  }, [toast])
  function navigate(next: TabKey) {
    const valid = validTab(next, user)
    setTab(valid)
    window.history.pushState(null, "", `#${valid}`)
    setMobile(false)
  }
  function live(id: number) {
    setSelected(id)
    navigate("live")
  }
  async function refreshAll() {
    setRefreshing(true)
    try {
      await Promise.all([refresh(), health.refetch(), stats.refetch()])
    } finally {
      setRefreshing(false)
    }
  }
  const cameraList = cameras.data ?? []
  const siteList = sites.data ?? []
  // The site this account is confined to, when it is confined to one.
  const confinedSite =
    user.site_id != null ? siteList.find((item) => item.id === user.site_id) : undefined
  const pendingId = acknowledge.isPending ? acknowledge.variables : undefined
  const commonEvents = {
    cameras: cameraList,
    canOperate: canResolve,
    pendingId,
    onAcknowledge: (id: number) => acknowledge.mutate(id),
    onClose: (event: Violation) => setClosing(event),
    onReopen: (event: Violation) => setReopening(event),
    onEvidence: setEvidence,
  }
  const frameUrl = resolveFrameUrl(evidence?.frame_url ?? null)
  // The shell's two shared reads, with what each one is worth to the tab being shown. A read a
  // role never asks for is not "loading" and cannot block anything.
  // The last failed attempt, kept while a retry runs: `error` is cleared during a refetch, and a
  // read that is retrying stays `pending`, so the failure must not be read off `error` alone.
  const camerasFailure: ReadFailure | null = useLastFailure(
    cameras.failureReason ?? cameras.error,
    cameras.status === "success",
  )
  const sitesFailure: ReadFailure | null = useLastFailure(
    sites.failureReason ?? sites.error,
    sites.status === "success",
  )

  const reads: Record<SharedReadName, SharedReadState> = {
    cameras: {
      asked: canViewLive,
      pending: canViewLive && cameras.isPending,
      failed: canViewLive && cameras.isError,
      error: cameras.error,
      retry: () => void cameras.refetch(),
      fetching: cameras.fetchStatus === "fetching",
      // The last failed attempt, kept while the retry runs: `error` is cleared during a refetch.
      failure: camerasFailure,
    },
    sites: {
      asked: true,
      pending: sites.isPending,
      failed: sites.isError,
      error: sites.error,
      retry: () => void sites.refetch(),
      fetching: sites.fetchStatus === "fetching",
      failure: sitesFailure,
    },
  }
  // A shared read that leaves this tab with nothing to render takes this tab down and only this
  // tab; one the tab merely uses is named above it, and the tab keeps its own data.
  const blocking = blockingRead(tab, reads)
  const degraded = degradedReads(tab, reads)
  const detection = detectionGate(detector.data, detector.isPending, detector.isError)
  // "The database is not answering" is a different sentence from "the server is unreachable",
  // and the probe is the only thing that can tell them apart.
  // Only the database answer means "the database is down". A process without its camera manager
  // answers "unavailable" with a healthy database, and blaming the database there was wrong.
  const databaseDown = readiness.data?.database === "down"
  // Sticky while a retry is in flight: the card must not unmount and restart its own countdown.
  const statsFailure: ReadFailure | null = useLastFailure(
    stats.failureReason ?? stats.error,
    stats.status === "success",
  )
  let content: ReactNode
  // The card first, the spinner only when there is no failure to show: a read that is retrying
  // stays `pending`, so checking that first would hide a failure already known for six seconds.
  if (blocking?.read.failure)
    content = (
      <div className="panel space-y-4 p-6">
        <ReadUnavailableCard
          failure={blocking.read.failure}
          subject={READ_LABEL[blocking.name]}
          resource={blocking.name}
          retry={blocking.read.retry}
          retryInFlight={blocking.read.fetching}
          databaseDown={databaseDown}
          scope={`هذه الشاشة مبنية على ${READ_LABEL[blocking.name]}، وبقية الشاشات تعمل ببياناتها الفعلية.`}
        />
      </div>
    )
  else if (blocking?.read.pending) content = <Loading />
  else if (blocking)
    content = (
      <div className="panel space-y-4 p-6">
        {blocking.read.failure ? (
          <ReadUnavailableCard
            failure={blocking.read.failure}
            subject={READ_LABEL[blocking.name]}
            resource={blocking.name}
            retry={blocking.read.retry}
            retryInFlight={blocking.read.fetching}
            databaseDown={databaseDown}
            scope={`هذه الشاشة مبنية على ${READ_LABEL[blocking.name]}، وبقية الشاشات تعمل ببياناتها الفعلية.`}
          />
        ) : (
          <ErrorPanel
            error={blocking.read.error}
            retry={blocking.read.retry}
            description={`هذه الشاشة مبنية على ${READ_LABEL[blocking.name]}، وبقية الشاشات تعمل ببياناتها الفعلية.`}
          />
        )}
      </div>
    )
  else if (tab === "overview")
    content = (
      <Overview
        {...commonEvents}
        data={stats.data}
        loading={stats.isPending}
        error={stats.error}
        retry={() => void stats.refetch()}
        range={range}
        siteId={site ? Number(site) : undefined}
        canViewAlertFailures={canDo(user, "view_alert_failures")}
        canViewRecord={canViewRecord}
        statsFailure={statsFailure}
        statsRetryInFlight={stats.fetchStatus === "fetching"}
        camerasFailure={camerasFailure}
        sitesCount={siteList.length}
        sitesFailure={readFailure(sites.error)}
        sitesPending={sites.isPending}
        databaseDown={databaseDown}
        onNavigate={navigate}
      />
    )
  else if (tab === "live")
    content = (
      <LivePage
        cameras={cameraList}
        sites={siteList}
        selectedId={selected}
        onSelect={setSelected}
        canOperate={canResolve}
        refresh={refresh}
        rulesThatCannotAlert={system.data?.rules_that_cannot_alert}
        detection={detection}
        onRetryDetection={() => void detector.refetch()}
      />
    )
  else if (tab === "cameras")
    content = (
      <CamerasPage
        cameras={cameraList}
        sites={siteList}
        meta={system.data}
        canOperate={canManageCameras}
        canManageZones={canDo(user, "manage_zones")}
        unavailable={camerasFailure}
        unavailableRetryInFlight={cameras.fetchStatus === "fetching"}
        retryUnavailable={() => void cameras.refetch()}
        databaseDown={databaseDown}
        onLive={live}
        refresh={refresh}
        notify={notify}
      />
    )
  else if (tab === "uploads")
    content = (
      <UploadsPage
        sites={siteList}
        meta={system.data}
        refresh={refresh}
        onLive={live}
        detection={detection}
        onRetryDetection={() => void detector.refetch()}
      />
    )
  else if (tab === "sites")
    content = (
      <SitesPage
        sites={siteList}
        cameras={cameraList}
        isAdmin={canDo(user, "manage_users")}
        refresh={refresh}
      />
    )
  else if (tab === "supervisor")
    content = (
      <SupervisorPage
        cameras={cameraList}
        siteId={site ? Number(site) : undefined}
        canClose={canResolve}
        onClose={setClosing}
        onReopen={setReopening}
        onEvidence={setEvidence}
      />
    )
  else if (tab === "reports") content = <ReportsPage sites={siteList} />
  else if (tab === "audit")
    // The account list is a courtesy for naming actors; the trail itself needs no other read.
    content = <AuditLogPage canResolveNames={canDo(user, "manage_users")} />
  else if (tab === "users") content = <UsersPage refresh={refresh} />
  else if (tab === "alerts")
    content = (
      <AlertSoundPage
        sites={siteList}
        cameras={cameraList}
        canOperate={canManageSounds}
        notify={notify}
      />
    )
  else
    content = stats.isPending ? (
      <Loading />
    ) : stats.isError ? (
      <ErrorPanel error={stats.error} retry={() => void stats.refetch()} />
    ) : (
      <ViolationsPage
        key={`${range}-${site}`}
        {...commonEvents}
        canExport={canDo(user, "export_data")}
        from={stats.data?.from}
        to={stats.data?.to}
        siteId={site ? Number(site) : undefined}
      />
    )

  return (
    <div className="app-shell" dir="rtl" lang="ar">
      <AlertSoundWatcher />
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-primary focus:p-3 focus:text-background"
      >
        تجاوز إلى المحتوى
      </a>
      <Sidebar
        tab={tab}
        onNavigate={navigate}
        can={canDo}
        user={user}
        model={system.data}
        open={mobile}
        onClose={() => setMobile(false)}
      />
      <div className="app-main">
        <Topbar
          tab={tab}
          user={user}
          connection={
            readiness.isPending
              ? "pending"
              : readiness.data?.status === "ok"
                ? "connected"
                : readiness.isError && !readiness.data
                  ? "unreachable"
                  : readiness.data?.database === "down"
                    ? "waiting"
                    : "pending"
          }
          refreshing={refreshing}
          openEvents={stats.data?.open_events}
          onMenu={() => setMobile(true)}
          onRefresh={() => void refreshAll()}
          onEvents={() => navigate("violations")}
          onLogout={() => {
            if (!signOut.isPending) signOut.mutate()
          }}
        />
        <main id="main-content" tabIndex={-1} className="workspace">
          <div className="page-head">
            <div>
              <div className="eyebrow" dir="ltr">
                MANTIQ / INDUSTRIAL OPERATIONS
              </div>
              <h1>{tabLabel(tab, canManageCameras)}</h1>
              <p>
                {tab === "cameras" && !canManageCameras
                  ? canDo(user, "manage_zones")
                    ? "مصادر المراقبة في موقعك وحالتها. إضافة الكاميرات وتشغيلها لدى المشرف، وأنت تدير مناطق السلامة على كل كاميرا."
                    : "مصادر المراقبة في موقعك وحالتها. العرض فقط: الإضافة والتعديل والتشغيل لدى المشرف."
                  : DESCRIPTIONS[tab]}
              </p>
            </div>
            {(tab === "overview" || tab === "violations") && (
              <div className="flex flex-wrap items-center gap-3">
                {/* An account confined to one site is not offered "all sites": it cannot see them,
                    and a filter that promises them is the same lie as a nav item labelled
                    management on an account that cannot manage. */}
                {confinedSite ? (
                  <span className="field !h-10 !w-auto max-w-[220px]" aria-label="الموقع">
                    موقعك: {confinedSite.name}
                  </span>
                ) : (
                  <select
                    className="field !h-10 !w-auto max-w-[220px]"
                    aria-label="تصفية حسب الموقع"
                    value={site}
                    onChange={(event) => setSite(event.target.value)}
                  >
                    <option value="">جميع المواقع</option>
                    {siteList.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                )}
                <div className="segmented">
                  <button aria-pressed={range === "24h"} onClick={() => setRange("24h")}>
                    24 ساعة
                  </button>
                  <button aria-pressed={range === "7d"} onClick={() => setRange("7d")}>
                    7 أيام
                  </button>
                </div>
              </div>
            )}
          </div>
          <div className="page-enter" key={tab}>
            {degraded.length > 0 && (
              // The tab's own data loaded, so it renders. What it borrows from the shell did
              // not, so the cost is named in this screen's terms, with the retry.
              <div role="status" className="notice notice-error mb-5">
                {degraded.map((read) => (
                  <p key={read.name} className="text-[11px] leading-relaxed">
                    <strong className="text-foreground">{READ_LABEL[read.name]}:</strong>{" "}
                    {read.sentence} بقية الشاشة تعمل ببياناتها الفعلية.
                  </p>
                ))}
                <Button
                  variant="outline"
                  size="sm"
                  className="mt-3"
                  onClick={() => {
                    for (const read of degraded) reads[read.name].retry()
                  }}
                >
                  إعادة المحاولة
                </Button>
              </div>
            )}
            <ScreenBoundary key={tab} name={tab}>
              {content}
            </ScreenBoundary>
          </div>
          <footer className="mt-10 flex flex-wrap items-center justify-between gap-4 border-t border-border pt-6 text-[9px] text-muted-foreground">
            <span>مصانع · مواقع إنشاء · ورش صناعية · مستودعات</span>
            <span className="latin tracking-wider" dir="ltr">
              MANTIQ PPE · LOCAL INDUSTRIAL INTELLIGENCE
            </span>
          </footer>
        </main>
      </div>
      <Modal
        open={evidence !== null}
        onClose={() => setEvidence(null)}
        title={`دليل الحدث ${evidence?.id ?? ""}`}
        description={
          evidence
            ? `${formatDate(evidence.timestamp)} · ${formatTime(evidence.timestamp)}`
            : "لقطة من موقع العمل"
        }
        wide
      >
        {frameUrl ? (
          <img
            className="max-h-[65vh] w-full rounded-lg bg-muted object-contain"
            src={frameUrl}
            alt="الدليل المرئي للمخالفة الصناعية"
          />
        ) : (
          <Empty
            title="الدليل غير متاح"
            description="قد تكون اللقطة حُذفت وفق سياسة الاحتفاظ بالأدلة."
          />
        )}
      </Modal>
      <ReopenDialog
        violation={reopening}
        pending={reopen.isPending}
        error={reopen.error}
        onDismiss={() => setReopening(null)}
        onSubmit={(payload) => {
          if (reopening) reopen.mutate({ id: reopening.id, payload })
        }}
      />
      <CloseDialog
        violation={closing}
        pending={close.isPending}
        error={close.error}
        onDismiss={() => setClosing(null)}
        onSubmit={(payload) => {
          if (closing) close.mutate({ id: closing.id, payload })
        }}
      />
      {toast && (
        <div
          className={`toast ${toast.error ? "!border-destructive/40" : ""}`}
          role={toast.error ? "alert" : "status"}
        >
          {!toast.error && <CheckCircle2 className="size-5 shrink-0 text-success" />}
          <p className={toast.error ? "text-destructive" : "text-foreground"}>{toast.message}</p>
          <Button
            variant="ghost"
            size="icon"
            aria-label="إغلاق الإشعار"
            onClick={() => setToast(null)}
          >
            <X />
          </Button>
        </div>
      )}
    </div>
  )
}
