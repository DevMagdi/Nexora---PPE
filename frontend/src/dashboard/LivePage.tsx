import { useState } from "react"
import { useMutation } from "@tanstack/react-query"
import {
  Cctv,
  HardHat,
  Loader2,
  Play,
  RefreshCw,
  ShieldAlert,
  Square,
  TriangleAlert,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import DetectionNotice from "@/components/DetectionNotice"
import { Empty, InlineError } from "@/components/Feedback"
import { CONNECTION_LABEL, sourceIsBusy } from "@/cameras/sources"
import { cannotRaisePpeAlert } from "@/cameras/alerting"
import useLiveCamera from "@/hooks/useLiveCamera"
import { getMjpegStreamUrl, startCamera, stopCamera } from "@/lib/api"
import { gateAllows, type DetectionGate } from "@/lib/detection"
import { RULE_LABEL, num } from "@/lib/formatters"
import { replayProgress } from "./replayProgress"
import type { Camera, RuleKey, Site } from "@/types"

export default function LivePage({
  cameras,
  sites,
  selectedId,
  onSelect,
  canOperate,
  refresh,
  rulesThatCannotAlert,
  detection,
  onRetryDetection,
}: {
  cameras: Camera[]
  sites: Site[]
  selectedId: number | null
  onSelect: (id: number) => void
  canOperate: boolean
  refresh: () => Promise<void>
  // Rules the loaded checkpoint cannot raise, from the server's own capability report.
  // A permanent zero here means two different things and the screen must say which.
  rulesThatCannotAlert?: RuleKey[] | null
  // Whether this deployment can detect at all. Starting a source without a detector loads
  // nothing and then reports a source error, so the control says that before the click.
  detection: DetectionGate
  onRetryDetection: () => void
}) {
  const detectionReady = gateAllows(detection)
  const [attempt, setAttempt] = useState(0)
  const [imageError, setImageError] = useState(false)
  const camera = cameras.find((item) => item.id === selectedId) ?? cameras[0]
  const live = useLiveCamera(camera?.id, camera?.is_running ?? false, attempt)
  const toggle = useMutation({
    mutationFn: () => (sourceIsBusy(camera) ? stopCamera(camera.id) : startCamera(camera.id)),
    onSuccess: async () => {
      setImageError(false)
      setAttempt((value) => value + 1)
      await refresh()
    },
    onError: async () => {
      await refresh()
    },
  })
  const choose = (id: number) => {
    setImageError(false)
    onSelect(id)
  }
  if (!camera)
    return (
      <div className="panel">
        <Empty
          icon={<Cctv />}
          title="لا توجد مصادر للمراقبة"
          description="أضف كاميرا RTSP أو ارفع فيديو لبدء رصد معدات الوقاية الصناعية."
        />
      </div>
    )
  // A file replay has an end and the worker reports how far it got; a live camera has neither.
  const replay = replayProgress(camera)
  const negatives: { key: RuleKey; label: string; value?: number }[] = [
    { key: "helmet", label: "بدون خوذة", value: live.counts?.no_hardhat },
    { key: "vest", label: "بدون سترة", value: live.counts?.no_vest },
    { key: "gloves", label: "بدون قفازات", value: live.counts?.no_gloves },
    { key: "boots", label: "بدون حذاء أمان", value: live.counts?.no_boot },
    { key: "goggles", label: "بدون نظارات", value: live.counts?.no_goggles },
  ]
  return (
    <div className="grid items-start gap-8 xl:grid-cols-[minmax(0,1fr)_288px]">
      <section className="panel min-w-0 overflow-hidden">
        <div className="panel-header">
          <div>
            <h2>{camera.name}</h2>
            <p>{sites.find((site) => site.id === camera.site_id)?.name ?? "موقع غير معيّن"}</p>
          </div>
          <span className={`badge ${live.status === "مباشر" ? "badge-success" : ""}`}>
            <span className="status-dot" />
            {camera.is_running
              ? live.status
              : (CONNECTION_LABEL[camera.connection_status] ?? "متوقفة")}
          </span>
        </div>
        {camera.last_error && (
          <p className="notice notice-error mx-5 mt-5" role="alert">
            {camera.last_error}
          </p>
        )}
        {cannotRaisePpeAlert(camera) && (
          // The screen where "the system is watching" is believed: the feed and the counters
          // keep working here, and no PPE alert comes out of it. Said before the picture, not
          // under it - and scoped to PPE, because a restricted zone still fires.
          <div className="notice notice-error mx-5 mt-5 flex items-start gap-3" role="status">
            <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
            <div>
              <p className="text-xs font-semibold text-destructive">
                لا تنبيه لمعدات الوقاية من هذه الكاميرا
              </p>
              <p className="mt-1 text-[11px] leading-relaxed">
                وضعها «صامتة حتى تُرسم منطقة عمل» ولا توجد لها منطقة عمل مرسومة، فما تراه هنا من رصد
                لمعدات الوقاية لا يُرسل منه تنبيه حتى تُرسم لها منطقة عمل واحدة. المناطق المحظورة،
                إن كانت مرسومة، تُنبّه على الدخول كما هي.
              </p>
            </div>
          </div>
        )}
        <div className="live-stage">
          <div className="live-canvas">
            {camera.is_running && !imageError ? (
              <>
                <img
                  key={`${camera.id}-${attempt}`}
                  src={getMjpegStreamUrl(camera.id)}
                  alt={`بث مباشر من ${camera.name}`}
                  onError={() => setImageError(true)}
                />
                <span className="badge absolute start-4 top-4 latin">LIVE / CAM-{camera.id}</span>
              </>
            ) : (
              <div className="empty-state">
                <span className="empty-state-icon" aria-hidden="true">
                  <Cctv />
                </span>
                <h3>
                  {imageError
                    ? "تعذّر عرض البث"
                    : camera.connection_status === "completed"
                      ? "اكتملت معالجة الفيديو"
                      : camera.connection_status === "error"
                        ? "فشل اتصال المصدر"
                        : sourceIsBusy(camera)
                          ? "إعادة اتصال بالمصدر"
                          : "مصدر المراقبة متوقف"}
                </h3>
                <p>
                  {imageError
                    ? "تحقق من الاتصال وصلاحية جلسة البث، ثم أعد المحاولة."
                    : "شغّل المصدر لبدء الاستدلال. لا يتم عرض إطارات أو عدادات تجريبية."}
                </p>
                {imageError ? (
                  <Button
                    variant="outline"
                    onClick={() => {
                      setImageError(false)
                      setAttempt((value) => value + 1)
                    }}
                  >
                    <RefreshCw />
                    إعادة الاتصال
                  </Button>
                ) : (
                  canOperate && (
                    <>
                      <Button
                        disabled={toggle.isPending || (!sourceIsBusy(camera) && !detectionReady)}
                        onClick={() => toggle.mutate()}
                      >
                        {toggle.isPending ? <Loader2 /> : <Play />}
                        {sourceIsBusy(camera)
                          ? "إيقاف المحاولة"
                          : detection.state === "checking"
                            ? "جارٍ التحقق من محرك الرصد…"
                            : "تشغيل المصدر"}
                      </Button>
                      {!sourceIsBusy(camera) && (
                        <div className="mt-4 w-full max-w-md text-start">
                          <DetectionNotice
                            gate={detection}
                            action="start"
                            onRetry={onRetryDetection}
                          />
                        </div>
                      )}
                    </>
                  )
                )}
              </div>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-5 py-4">
          <span className="text-[11px] text-muted-foreground">
            مراقبة صناعية · معدات الوقاية المفعّلة فقط
          </span>
          {canOperate && (
            <div className="flex flex-wrap items-center justify-end gap-3">
              {!sourceIsBusy(camera) && (
                <DetectionNotice gate={detection} action="start" onRetry={onRetryDetection} />
              )}
              <Button
                variant="outline"
                size="sm"
                disabled={toggle.isPending || (!sourceIsBusy(camera) && !detectionReady)}
                onClick={() => toggle.mutate()}
              >
                {toggle.isPending ? <Loader2 /> : sourceIsBusy(camera) ? <Square /> : <Play />}
                {sourceIsBusy(camera)
                  ? "إيقاف البث"
                  : detection.state === "checking"
                    ? "جارٍ التحقق من محرك الرصد…"
                    : "بدء البث"}
              </Button>
            </div>
          )}
        </div>
        {toggle.error && (
          <div className="p-4 pt-0">
            <InlineError error={toggle.error} />
          </div>
        )}
        {replay && (
          // Stated, not inferred from the bar: a stopped clip keeps its counts, and "12 of 480"
          // is the difference between a partial analysis and a finished one.
          <div role="status" className="border-t border-border px-5 py-4">
            <div className="flex items-baseline justify-between gap-3">
              <p className="text-[11px] leading-relaxed">{replay.sentence}</p>
              <span className="text-[11px] text-muted-foreground latin">{replay.percent}%</span>
            </div>
            <div
              className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-muted"
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={replay.percent}
              aria-label={`تحليل المقطع: ${replay.percent}%`}
            >
              <div
                className={`h-full ${replay.complete ? "bg-success" : "bg-primary"}`}
                style={{ width: `${replay.percent}%` }}
              />
            </div>
          </div>
        )}
        <div className="quiet-strip">
          {[
            { label: "رصد أشخاص", value: live.counts?.person },
            { label: "رصد خوذات", value: live.counts?.hardhat },
            { label: "رصد سترات", value: live.counts?.vest },
          ].map((item) => (
            <div key={item.label}>
              <div className="quiet-strip-value">{num(item.value)}</div>
              <p className="quiet-strip-label">{item.label}</p>
            </div>
          ))}
        </div>
      </section>
      <div className="space-y-6">
        <section className="panel p-6">
          <label htmlFor="live-camera" className="field-label">
            مصدر المراقبة
          </label>
          <select
            id="live-camera"
            className="field"
            value={camera.id}
            onChange={(e) => choose(Number(e.target.value))}
          >
            {cameras.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
                {` · ${CONNECTION_LABEL[item.connection_status] ?? "متوقفة"}`}
              </option>
            ))}
          </select>
          <p className="mt-4 text-[10px] text-muted-foreground">قواعد المصدر</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {camera.enabled_classes.map((rule) => (
              <span className="badge" key={rule}>
                {RULE_LABEL[rule]}
              </span>
            ))}
          </div>
        </section>
        <section className="panel p-6">
          <div className="mb-2 flex items-center gap-2">
            <HardHat className="size-4 shrink-0 text-muted-foreground" strokeWidth={1.5} />
            <h2 className="text-sm font-medium">حالة الخوذة على الرؤوس</h2>
          </div>
          <div>
            <div className="stat-row">
              <span className="text-muted-foreground">خوذة مؤكدة</span>
              <span className="latin">{num(live.counts?.head_helmet)}</span>
            </div>
            <div className="stat-row">
              <span className="text-muted-foreground">بدون خوذة</span>
              <span
                className={`latin ${live.counts?.head_no_helmet ? "text-destructive" : "text-foreground"}`}
              >
                {num(live.counts?.head_no_helmet)}
              </span>
            </div>
            <div className="stat-row">
              <span className="text-muted-foreground">غير محسوم</span>
              {live.counts?.head_uncertain ? (
                <span className="badge badge-warning latin">{num(live.counts.head_uncertain)}</span>
              ) : (
                <span className="latin">{num(live.counts?.head_uncertain)}</span>
              )}
            </div>
          </div>
          <p className="mt-5 border-t border-border pt-4 text-[10px] leading-[1.9] text-muted-foreground">
            «غير محسوم» رأس ظهر بغطاء لا يميّزه الوزن عن الخوذة (طاقية أو قبعة قماش أو حجاب)، أو
            بدليل خوذة أضعف من الحد. ليست مخالفة وليست التزامًا، وتحتاج مراجعة بشرية على البث.
          </p>
        </section>
        <section className="panel p-6">
          <div className="mb-2 flex items-center gap-2">
            <ShieldAlert className="size-4 shrink-0 text-muted-foreground" strokeWidth={1.5} />
            <h2 className="text-sm font-medium">المخالفات في الإطار الحالي</h2>
          </div>
          <div>
            {negatives.map((row) => {
              const cannotFire = Boolean(rulesThatCannotAlert?.includes(row.key))
              return (
                <div key={row.key} className="stat-row">
                  <span className="text-muted-foreground">{row.label}</span>
                  {cannotFire ? (
                    // Not a zero: this checkpoint emits no negative class for the rule, so
                    // the counter can never move. Saying "0" would claim a quiet site.
                    <span className="text-[10px] text-muted-foreground" role="status">
                      لا يعمل مع هذا الوزن
                    </span>
                  ) : (
                    <span className={`latin ${row.value ? "text-destructive" : "text-foreground"}`}>
                      {num(row.value)}
                    </span>
                  )}
                </div>
              )
            })}
          </div>
          <p className="mt-5 border-t border-border pt-4 text-[10px] leading-[1.9] text-muted-foreground">
            العدادات لحظية لكل إطار، وليست هويات أو أعداداً فريدة للعاملين. التنبيه يحتاج دليلاً
            مستمراً خلال مدة الثبات. «لا يعمل مع هذا الوزن» تعني أن الوزن المُحمّل لا يُصدر فئة
            المخالفة لهذه القاعدة، فالصفر ليس نتيجة رصد.
          </p>
        </section>
      </div>
    </div>
  )
}
