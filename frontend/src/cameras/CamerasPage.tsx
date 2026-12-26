import { useState } from "react"
import { useMutation } from "@tanstack/react-query"
import { Cctv, Loader2, Map, Pencil, Play, Plus, Search, Square, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Empty, InlineError } from "@/components/Feedback"
import Modal from "@/components/Modal"
import CameraForm from "@/cameras/CameraForm"
import ZoneEditor from "@/cameras/ZoneEditor"
import ZoneGateDrops from "@/cameras/ZoneGateDrops"
import {
  CannotAlertBanner,
  CannotAlertCard,
  ZoneNotAppliedNotice,
} from "@/cameras/CannotAlertNotice"
import { camerasWithNoPpeAlert, cannotRaisePpeAlert } from "@/cameras/alerting"
import {
  CONNECTION_LABEL,
  SOURCE_LABEL,
  sourceAddress,
  sourceAddressIsUrl,
  sourceIsBusy,
} from "@/cameras/sources"
import { badgeState, badgeTone, HEALTH_LABEL, statusLabel } from "@/cameras/health"
import { ReadUnavailableCard } from "@/components/ReadUnavailable"
import type { ReadFailure } from "@/lib/readFailure"
import { getErrorMessage } from "@/lib/utils"
import { confirmCameraView, deleteCamera, startCamera, stopCamera } from "@/lib/api"
import { RULE_LABEL, cameraCount } from "@/lib/formatters"
import type { Camera, Site, SystemMeta } from "@/types"

/** The badge takes the worse of the health snapshot and the connection state. */
function HealthBadge({ camera }: { camera: Camera }) {
  const state = badgeState(camera)
  const label = statusLabel(camera)
  return (
    <span className={`badge absolute start-4 top-4 ${badgeTone(camera, state)}`}>
      <span className="status-dot" />
      {label}
    </span>
  )
}

/** What the camera says about itself, in the same place the reasons are read. */
function HealthNotice({
  camera,
  canOperate,
  confirming,
  onConfirmView,
}: {
  camera: Camera
  canOperate: boolean
  confirming: boolean
  onConfirmView: (id: number) => void
}) {
  const state = badgeState(camera)
  const clockNote = camera.health?.clock_note ?? null
  if ((state === null || state === "ok") && !clockNote) return null
  // A camera the API is retrying has no health reason of its own, so the connection
  // message stands in rather than leaving a heading with nothing under it.
  const reasons = camera.health?.reasons.length
    ? camera.health.reasons
    : state && state !== "ok"
      ? [CONNECTION_LABEL[camera.connection_status] ?? ""]
      : []
  return (
    <div className={`mb-5 ${state === "blind" ? "notice notice-error" : "notice"}`} role="status">
      {state && state !== "ok" && <p className="text-xs font-medium">{HEALTH_LABEL[state]}</p>}
      {reasons.filter(Boolean).map((reason) => (
        <p key={reason} className="mt-1.5 text-[11px] text-muted-foreground">
          {reason}
        </p>
      ))}
      {/* The clock, when it is not a measured fact: an unread clock is not a clock
          that agrees, and the two must not look the same here. */}
      {clockNote && <p className="mt-1.5 text-[11px] text-muted-foreground">{clockNote}</p>}
      {camera.zones_stale && canOperate && (
        <Button
          variant="outline"
          size="sm"
          className="mt-3"
          disabled={confirming}
          onClick={() => onConfirmView(camera.id)}
        >
          {confirming && <Loader2 />}
          الزوايا صحيحة — تأكيد
        </Button>
      )}
    </div>
  )
}

export default function CamerasPage({
  cameras,
  sites,
  meta,
  canOperate,
  canManageZones,
  unavailable,
  unavailableRetryScheduled = false,
  retryUnavailable,
  databaseDown,
  onLive,
  refresh,
  notify,
}: {
  cameras: Camera[]
  sites: Site[]
  meta?: SystemMeta
  canOperate: boolean
  /** Zone geometry is its own capability: the safety manager owns the zones of a site and
   *  not its cameras, so the editor must not hide behind the camera flag. */
  canManageZones: boolean
  /** The camera list could not be read, with what the API said about why. */
  unavailable?: ReadFailure | null
  /** Whether the camera read still has its retry scheduled, so the card may show the clock. */
  unavailableRetryScheduled?: boolean
  retryUnavailable?: () => void
  databaseDown?: boolean
  onLive: (id: number) => void
  refresh: () => Promise<void>
  notify: (message: string, error?: boolean) => void
}) {
  const listUnavailable = Boolean(unavailable)
  // Nothing on this screen can be done without the list: adding a camera, starting one, drawing
  // its zones. They stay visible and disabled, so the screen says what is unavailable rather
  // than pretending the actions were never there.
  const mayOperate = canOperate && !listUnavailable
  const [query, setQuery] = useState("")
  const [form, setForm] = useState<Camera | "new" | null>(null)
  const [target, setTarget] = useState<Camera | null>(null)
  const [zonesFor, setZonesFor] = useState<Camera | null>(null)
  const toggle = useMutation({
    mutationFn: (camera: Camera) =>
      sourceIsBusy(camera) ? stopCamera(camera.id) : startCamera(camera.id),
    onSuccess: async () => {
      await refresh()
      notify("تم تحديث حالة الكاميرا")
    },
    onError: async (error) => {
      notify(getErrorMessage(error, "تعذّر تشغيل المصدر"), true)
      await refresh()
    },
  })
  const confirmView = useMutation({
    mutationFn: (id: number) => confirmCameraView(id),
    onSuccess: async () => {
      await refresh()
      notify("تم تأكيد زاوية التصوير، وأصبحت المناطق صالحة")
    },
    onError: async (error) => {
      notify(getErrorMessage(error, "تعذّر تأكيد الزاوية"), true)
      await refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (id: number) => deleteCamera(id),
    onSuccess: async () => {
      setTarget(null)
      await refresh()
      notify("تم حذف الكاميرا")
    },
  })
  const list = cameras.filter((item) =>
    `${item.name} ${sites.find((site) => site.id === item.site_id)?.name ?? ""}`.includes(query),
  )
  // Counted over every camera, not over the filtered list: a search for one camera must not
  // make the other blind ones disappear from the count at the top of the screen.
  const blind = camerasWithNoPpeAlert(cameras)
  return (
    <div className="space-y-7">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative w-full max-w-xs">
          <Search className="absolute start-3 top-3.5 size-4 text-muted-foreground" />
          <input
            className="field ps-10"
            aria-label="البحث في الكاميرات"
            placeholder={listUnavailable ? "القائمة غير متاحة الآن" : "ابحث عن كاميرا أو موقع…"}
            disabled={listUnavailable}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <div className="flex items-center gap-3">
          <span className="text-xs text-muted-foreground">
            {listUnavailable ? "القائمة غير متاحة" : cameraCount(cameras.length)}
          </span>
          {mayOperate && (
            <Button onClick={() => setForm("new")}>
              <Plus />
              إضافة كاميرا
            </Button>
          )}
        </div>
      </div>
      {unavailable && (
        <ReadUnavailableCard
          failure={unavailable}
          subject="قائمة الكاميرات"
          resource="cameras"
          retryScheduled={unavailableRetryScheduled}
          retry={retryUnavailable ?? (() => {})}
          databaseDown={databaseDown}
          extra="الإضافة والتشغيل ورسم المناطق تحتاج القائمة، فهي معطّلة حتى تعود. حالة المواقع أدناه تبقى كما هي."
        />
      )}
      {!listUnavailable && (
        <CannotAlertBanner
          cameras={blind}
          canManageZones={canManageZones}
          onDrawZones={setZonesFor}
        />
      )}
      {listUnavailable ? null : !list.length ? (
        <div className="panel">
          <Empty
            icon={query ? <Search /> : <Cctv />}
            title={query ? "لا توجد نتائج" : "ابدأ بأول مصدر للمراقبة"}
            description={
              query
                ? "جرّب اسم كاميرا أو موقع آخر."
                : "أضف كاميرا RTSP من شبكة الموقع، أو ارفع مقطع فيديو من صفحة التحليل."
            }
            action={
              canOperate && !query ? (
                <Button onClick={() => setForm("new")}>
                  <Plus />
                  إضافة مصدر كاميرا
                </Button>
              ) : undefined
            }
          />
        </div>
      ) : (
        <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-3">
          {list.map((camera) => (
            <article key={camera.id} className="panel panel-hover overflow-hidden">
              <div className="camera-preview">
                <Cctv />
                <HealthBadge camera={camera} />
                {cannotRaisePpeAlert(camera) && (
                  // On the thumbnail, where a grid of cameras is scanned: the badge says the
                  // one thing the picture cannot, that no PPE alert comes from this camera.
                  <span className="badge badge-danger absolute bottom-4 start-4">
                    لا تنبيه للوقاية
                  </span>
                )}
                <span className="latin absolute bottom-4 end-4 text-[9px] text-muted-foreground">
                  CAM-{String(camera.id).padStart(3, "0")}
                </span>
              </div>
              <div className="p-6">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h2 className="text-sm">{camera.name}</h2>
                    <p className="mt-1.5 text-[11px] text-muted-foreground">
                      {sites.find((site) => site.id === camera.site_id)?.name ?? "موقع غير معيّن"}
                    </p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1.5">
                    <span className="badge latin text-[9px]">
                      {SOURCE_LABEL[camera.source_type]}
                    </span>
                    {/* What the camera actually delivers, next to the sentence that
                        judges it, so the two can be read together. */}
                    {camera.health?.resolution && (
                      <span className="badge latin text-[9px]" dir="ltr">
                        {camera.health.resolution.width}×{camera.health.resolution.height}
                      </span>
                    )}
                  </div>
                </div>
                <div
                  className={`my-5 truncate rounded-lg bg-muted p-3 text-[10px] text-muted-foreground ${
                    sourceAddressIsUrl(camera) ? "latin" : ""
                  }`}
                  dir={sourceAddressIsUrl(camera) ? "ltr" : "rtl"}
                >
                  {sourceAddress(camera)}
                </div>
                {camera.last_error && (
                  <p className="notice notice-error mb-5" role="alert">
                    {camera.last_error}
                  </p>
                )}
                <HealthNotice
                  camera={camera}
                  canOperate={canOperate}
                  confirming={confirmView.isPending}
                  onConfirmView={(id) => confirmView.mutate(id)}
                />
                {cannotRaisePpeAlert(camera) ? (
                  <CannotAlertCard
                    camera={camera}
                    canManageZones={canManageZones}
                    onDrawZones={setZonesFor}
                  />
                ) : (
                  <ZoneNotAppliedNotice
                    camera={camera}
                    canManageZones={canManageZones}
                    onDrawZones={setZonesFor}
                  />
                )}
                {camera.source_type === "usb" && (
                  <p className="source-help mb-5">
                    USB محلي — تطوير وتجربة فقط، غير مسموح للإنتاج.
                  </p>
                )}
                <div className="mb-5 flex flex-wrap gap-1.5">
                  {camera.enabled_classes.map((key) => (
                    <span
                      key={key}
                      className="text-[10px] text-muted-foreground after:ms-1.5 after:text-muted-foreground after:content-['·'] last:after:content-none"
                    >
                      {RULE_LABEL[key]}
                    </span>
                  ))}
                </div>
                <ZoneGateDrops camera={camera} />
                {(camera.rules_the_checkpoint_cannot_raise?.length ?? 0) > 0 && (
                  <p className="source-help mb-5" role="status">
                    لا تنبيه من الوزن المُحمّل لهذه القواعد:{" "}
                    {camera.rules_the_checkpoint_cannot_raise
                      ?.map((key) => RULE_LABEL[key])
                      .join("، ")}
                    . القاعدة مفعّلة ومحفوظة، لكن الوزن الحالي لا يُصدر فئتها السالبة، فلن تُنتج
                    تنبيهًا.
                  </p>
                )}
                <div className="flex flex-wrap items-center gap-2 border-t border-border pt-5">
                  <Button
                    variant={camera.is_running ? "default" : "outline"}
                    size="sm"
                    className="flex-1"
                    onClick={() => onLive(camera.id)}
                  >
                    المراقبة
                  </Button>
                  {canOperate && (
                    <>
                      <Button
                        variant="outline"
                        size="icon"
                        aria-label={`${sourceIsBusy(camera) ? "إيقاف" : "تشغيل"} ${camera.name}`}
                        disabled={toggle.isPending}
                        onClick={() => toggle.mutate(camera)}
                      >
                        {toggle.isPending && toggle.variables?.id === camera.id ? (
                          <Loader2 />
                        ) : sourceIsBusy(camera) ? (
                          <Square />
                        ) : (
                          <Play />
                        )}
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={`تعديل ${camera.name}`}
                        onClick={() => setForm(camera)}
                      >
                        <Pencil />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={`حذف ${camera.name}`}
                        onClick={() => setTarget(camera)}
                      >
                        <Trash2 />
                      </Button>
                    </>
                  )}
                  {canManageZones && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`مناطق ${camera.name}`}
                      onClick={() => setZonesFor(camera)}
                    >
                      <Map />
                    </Button>
                  )}
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
      <Modal
        open={form !== null}
        onClose={() => setForm(null)}
        title={form === "new" ? "إضافة مصدر كاميرا" : "إعدادات الكاميرا"}
        description="اختر نوع المصدر أولًا. قناة الـDVR هي الخيار الافتراضي للمصانع التي عندها أجهزة تسجيل؛ وRTSP للكاميرا التي تبث مباشرة. ملف الفيديو وUSB للتجربة فقط."
      >
        {form && (
          <CameraForm
            key={form === "new" ? "new" : form.id}
            camera={form === "new" ? undefined : form}
            sites={sites}
            meta={meta}
            onSuccess={(saved) => {
              setForm(null)
              void refresh()
              // Accepted, not refused: the rule stays on the camera for the checkpoint a
              // site installs later, but saving it silently would leave a rule that can
              // never fire looking exactly like a rule that fires and finds nothing.
              const blocked = saved.rules_the_checkpoint_cannot_raise ?? []
              notify(
                blocked.length
                  ? `تم حفظ إعدادات الكاميرا. هذه القواعد مفعّلة ولا يمكن للوزن المُحمّل إطلاق تنبيه لها: ${blocked
                      .map((key) => RULE_LABEL[key])
                      .join("، ")}. تبقى محفوظة، ولن تُنتج تنبيهًا حتى يُستبدل الوزن.`
                  : "تم حفظ إعدادات الكاميرا",
                false,
              )
            }}
          />
        )}
      </Modal>
      {zonesFor && <ZoneEditor camera={zonesFor} open onClose={() => setZonesFor(null)} />}
      <Modal
        open={target !== null}
        onClose={() => {
          if (!remove.isPending) setTarget(null)
        }}
        title="تأكيد حذف الكاميرا"
        description={`سيتم إيقاف «${target?.name ?? ""}» وحذف سجل أحداثها المرتبط. لا يمكن التراجع عن هذا الإجراء.`}
      >
        <InlineError error={remove.error} />
        <div className="flex justify-end gap-2">
          <Button variant="outline" disabled={remove.isPending} onClick={() => setTarget(null)}>
            إلغاء
          </Button>
          <Button
            variant="destructive"
            disabled={remove.isPending}
            onClick={() => {
              if (target) remove.mutate(target.id)
            }}
          >
            {remove.isPending && <Loader2 />}تأكيد الحذف
          </Button>
        </div>
      </Modal>
    </div>
  )
}
