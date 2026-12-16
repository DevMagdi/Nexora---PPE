import { useMemo, useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Check, ChevronDown, Play, RotateCcw, Volume2, VolumeX } from "lucide-react"
import { Button } from "@/components/ui/button"
import { ErrorPanel, Loading } from "@/components/Feedback"
import Modal from "@/components/Modal"
import { useAlertSoundSettings } from "@/hooks/useNexora"
import { clearAlertSound, saveAlertSound } from "@/lib/api"
import { getErrorMessage } from "@/lib/utils"
import type {
  AlertSoundEntry,
  AlertSoundScope,
  AlertSoundSettings,
  Camera,
  EffectiveSound,
  Site,
} from "@/types"
import { alertPlayer, soundUrl } from "./sounds"
import { setAudioEnabled, useAudioEnabled } from "./useAlertAudio"

const SOURCE_LABEL: Record<EffectiveSound["source"], string> = {
  camera: "تخصيص الكاميرا",
  site: "تخصيص الموقع",
  default: "افتراضي المنصة",
  builtin: "الافتراضي المدمج",
}

function soundLabel(settings: AlertSoundSettings, sound: string): string {
  return settings.sounds.find((option) => option.key === sound)?.label_ar ?? sound
}
function sourceText(
  source: EffectiveSound["source"],
  names: { site?: string; camera?: string },
): { title: string; detail: string } {
  if (source === "camera") return { title: "مخصّص على هذه الكاميرا", detail: names.camera ?? "" }
  if (source === "site") return { title: "موروث من تخصيص الموقع", detail: names.site ?? "" }
  if (source === "default") return { title: "موروث من افتراضي المنصة", detail: "كل المواقع" }
  return { title: "الافتراضي المدمج", detail: "لم يُخصَّص بعد" }
}

const SCOPES: { key: AlertSoundScope; label: string }[] = [
  { key: "default", label: "الافتراضي" },
  { key: "site", label: "موقع" },
  { key: "camera", label: "كاميرا" },
]

function findOverride(
  settings: AlertSoundSettings,
  scope: AlertSoundScope,
  targetId: number | null,
  alertType: string,
): AlertSoundEntry | undefined {
  return settings.overrides.find(
    (row) =>
      row.alert_type === alertType &&
      row.scope === scope &&
      (scope === "default" ||
        (scope === "site" ? row.site_id === targetId : row.camera_id === targetId)),
  )
}

function scopeEffective(
  settings: AlertSoundSettings,
  scope: AlertSoundScope,
  targetId: number | null,
  alertType: string,
): EffectiveSound {
  if (scope === "default") return settings.defaults[alertType]
  const bucket = scope === "site" ? settings.sites : settings.cameras
  return bucket[String(targetId)]?.[alertType] ?? settings.defaults[alertType]
}

export default function AlertSoundPage({
  sites,
  cameras,
  canOperate,
  notify,
}: {
  sites: Site[]
  cameras: Camera[]
  canOperate: boolean
  notify: (message: string, error?: boolean) => void
}) {
  const query = useAlertSoundSettings()
  const client = useQueryClient()
  const audioOn = useAudioEnabled()
  const [scope, setScope] = useState<AlertSoundScope>("default")
  const [siteId, setSiteId] = useState<number | null>(sites[0]?.id ?? null)
  const [cameraId, setCameraId] = useState<number | null>(cameras[0]?.id ?? null)
  const [picker, setPicker] = useState<string | null>(null)

  const activeTarget = scope === "site" ? siteId : scope === "camera" ? cameraId : null
  const canEdit =
    canOperate && (scope === "default" || activeTarget !== null) && query.data !== undefined

  const refresh = () => client.invalidateQueries({ queryKey: ["alert-sounds"] })
  const save = useMutation({
    mutationFn: saveAlertSound,
    onSuccess: async () => {
      await refresh()
      notify("تم حفظ صوت الإنذار")
    },
    onError: (error) => notify(getErrorMessage(error), true),
  })
  const clear = useMutation({
    mutationFn: clearAlertSound,
    onSuccess: async () => {
      await refresh()
      notify("تمت إعادة الصوت للافتراضي")
    },
    onError: (error) => notify(getErrorMessage(error), true),
  })

  const rows = useMemo(() => query.data?.alert_types ?? [], [query.data])

  if (query.isPending) return <Loading />
  if (query.isError) return <ErrorPanel error={query.error} retry={() => void query.refetch()} />
  const settings = query.data

  function playPreview(sound: string) {
    if (!audioOn) setAudioEnabled(true)
    alertPlayer.play(soundUrl(settings, sound))
  }

  function customize(alertType: string, effective: EffectiveSound) {
    save.mutate({
      scope,
      site_id: scope === "site" ? siteId : null,
      camera_id: scope === "camera" ? cameraId : null,
      alert_type: alertType,
      sound: effective.sound,
      enabled: effective.enabled,
    })
  }

  function change(
    alertType: string,
    values: { sound: string; enabled: boolean },
    patch: Partial<{ sound: string; enabled: boolean }>,
  ) {
    save.mutate({
      scope,
      site_id: scope === "site" ? siteId : null,
      camera_id: scope === "camera" ? cameraId : null,
      alert_type: alertType,
      sound: patch.sound ?? values.sound,
      enabled: patch.enabled ?? values.enabled,
    })
  }

  return (
    <div className="space-y-5">
      <div className="panel p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <span className="metric-icon">{audioOn ? <Volume2 /> : <VolumeX />}</span>
            <div>
              <h2 className="text-sm font-semibold text-foreground">
                {audioOn ? "تنبيهات الصوت مفعّلة في هذا المتصفح" : "تنبيهات الصوت مكتومة"}
              </h2>
              <p className="mt-1 max-w-2xl text-xs leading-relaxed text-muted-foreground">
                المتصفحات تمنع أي صوت قبل أول لمسة على الصفحة. اضغط «تشغيل الإنذارات» مرة واحدة على
                هذا الجهاز، وبعدها يعمل الصوت مع كل إنذار جديد. الاختيار محفوظ لهذا المتصفح.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant={audioOn ? "outline" : "default"}
              onClick={() => {
                setAudioEnabled(!audioOn)
                notify(audioOn ? "تم كتم تنبيهات الصوت" : "تم تشغيل تنبيهات الصوت")
              }}
            >
              {audioOn ? <VolumeX /> : <Volume2 />}
              {audioOn ? "كتم الصوت" : "تشغيل الإنذارات"}
            </Button>
            <Button
              variant="outline"
              onClick={() =>
                playPreview(
                  settings.alert_types[0]
                    ? scopeEffective(settings, scope, activeTarget, settings.alert_types[0].key)
                        .sound
                    : "chime",
                )
              }
            >
              <Play />
              اختبار الصوت
            </Button>
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-end justify-between gap-4">
        <p className="max-w-2xl text-xs leading-relaxed text-muted-foreground">
          لكل نوع إنذار صوته الخاص. عدّل الافتراضي لكل الموقع، أو خصّص موقعًا، أو خصّص كاميرا واحدة؛
          التخصيص الأدق هو الذي يُسمع. كتم نوع واحد لا يغيّر بقية الأنواع.
        </p>
        <div className="flex flex-wrap items-end gap-3">
          <div className="segmented" role="group" aria-label="نطاق التخصيص">
            {SCOPES.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-pressed={scope === item.key}
                onClick={() => setScope(item.key)}
              >
                {item.label}
              </button>
            ))}
          </div>
          {scope === "site" && (
            <div>
              <label className="field-label" htmlFor="alert-site">
                الموقع
              </label>
              <select
                id="alert-site"
                className="field min-w-44"
                value={siteId ?? ""}
                onChange={(event) =>
                  setSiteId(event.target.value ? Number(event.target.value) : null)
                }
              >
                {sites.map((site) => (
                  <option key={site.id} value={site.id}>
                    {site.name}
                  </option>
                ))}
              </select>
            </div>
          )}
          {scope === "camera" && (
            <div>
              <label className="field-label" htmlFor="alert-camera">
                الكاميرا
              </label>
              <select
                id="alert-camera"
                className="field min-w-52"
                value={cameraId ?? ""}
                onChange={(event) =>
                  setCameraId(event.target.value ? Number(event.target.value) : null)
                }
              >
                {cameras.map((camera) => (
                  <option key={camera.id} value={camera.id}>
                    {camera.name}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
      </div>

      <div className="panel overflow-hidden">
        <div className="overflow-x-auto">
          <table className="event-table">
            <thead>
              <tr>
                <th scope="col">نوع الإنذار</th>
                <th scope="col">الصوت</th>
                <th scope="col">معاينة</th>
                <th scope="col">الحالة</th>
                <th scope="col">المصدر</th>
                <th scope="col">التخصيص</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((alert) => {
                const effective = scopeEffective(settings, scope, activeTarget, alert.key)
                const override = findOverride(settings, scope, activeTarget, alert.key)
                const sound = override?.sound ?? effective.sound
                const enabled = override?.enabled ?? effective.enabled
                const busy = save.isPending || clear.isPending
                const unsupported = alert.supported === false
                const cameraSiteId = cameras.find((item) => item.id === cameraId)?.site_id ?? null
                const siteName =
                  sites.find((item) => item.id === (scope === "camera" ? cameraSiteId : siteId))
                    ?.name ?? ""
                const source = sourceText(effective.source, {
                  site: siteName,
                  camera: cameras.find((item) => item.id === cameraId)?.name,
                })
                return (
                  <tr key={alert.key}>
                    <td>
                      <div className="text-xs font-medium text-foreground">{alert.label_ar}</div>
                      <div className="latin mt-1 text-[10px] text-muted-foreground">
                        {alert.key}
                      </div>
                    </td>
                    <td>
                      <Button
                        variant="outline"
                        size="sm"
                        className="min-w-56 justify-between"
                        aria-label={`صوت ${alert.label_ar}`}
                        aria-haspopup="dialog"
                        disabled={unsupported || !override || !canEdit || busy}
                        onClick={() => setPicker(alert.key)}
                      >
                        <span>{soundLabel(settings, sound)}</span>
                        <ChevronDown />
                      </Button>
                    </td>
                    <td>
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={`معاينة صوت ${alert.label_ar}`}
                        onClick={() => playPreview(sound)}
                      >
                        <Play />
                        معاينة
                      </Button>
                    </td>
                    <td>
                      {unsupported ? (
                        <span className="badge">غير مدعوم</span>
                      ) : (
                        <span className={`badge ${enabled ? "badge-success" : ""}`}>
                          <span className="status-dot" />
                          {enabled ? "مفعّل" : "مكتوم"}
                        </span>
                      )}
                    </td>
                    <td>
                      {unsupported ? (
                        <span className="text-[11px] text-muted-foreground">—</span>
                      ) : (
                        <div
                          className={`source-cell ${override ? "source-cell-own" : ""}`}
                          title={SOURCE_LABEL[effective.source]}
                        >
                          <span className="source-cell-title">
                            {override ? "مخصّص هنا" : source.title}
                          </span>
                          {!override && <span className="source-cell-detail">{source.detail}</span>}
                        </div>
                      )}
                    </td>
                    <td>
                      {unsupported ? (
                        <span className="text-[10px] leading-relaxed text-muted-foreground">
                          الوزن الحالي لا يصدّر هذه الفئة، فلا يمكن أن يصدر هذا الإنذار.
                        </span>
                      ) : !canEdit ? (
                        <span className="text-[10px] text-muted-foreground">قراءة فقط</span>
                      ) : override ? (
                        <div className="flex gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={busy}
                            onClick={() =>
                              change(alert.key, override, { enabled: !override.enabled })
                            }
                          >
                            {override.enabled ? <VolumeX /> : <Volume2 />}
                            {override.enabled ? "كتم" : "تشغيل"}
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={busy}
                            onClick={() =>
                              clear.mutate({
                                scope,
                                alert_type: alert.key,
                                site_id: scope === "site" ? siteId : null,
                                camera_id: scope === "camera" ? cameraId : null,
                              })
                            }
                          >
                            <RotateCcw />
                            إعادة للافتراضي
                          </Button>
                        </div>
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy}
                          onClick={() => customize(alert.key, effective)}
                        >
                          <Check />
                          تخصيص هنا
                        </Button>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      <Modal
        open={picker !== null}
        onClose={() => setPicker(null)}
        title={`صوت: ${rows.find((item) => item.key === picker)?.label_ar ?? ""}`}
        description="اختر النغمة التي تُشغَّل لهذا النوع من الإنذارات. كل نغمة مولّدة داخل المشروع، والمعاينة تعمل على هذا الجهاز."
      >
        <div className="space-y-2">
          {settings.sounds.map((option) => {
            const row = rows.find((item) => item.key === picker)
            const currentSound =
              findOverride(settings, scope, activeTarget, picker ?? "")?.sound ??
              (picker ? scopeEffective(settings, scope, activeTarget, picker).sound : "")
            return (
              <div
                key={option.key}
                className={`sound-option ${option.key === currentSound ? "sound-option-active" : ""}`}
              >
                <button
                  type="button"
                  className="sound-option-main"
                  aria-label={option.label_ar}
                  aria-pressed={option.key === currentSound}
                  onClick={() => {
                    if (!row || !picker) return
                    const override = findOverride(settings, scope, activeTarget, picker)
                    const enabled =
                      override?.enabled ??
                      scopeEffective(settings, scope, activeTarget, picker).enabled
                    if (override) change(picker, override, { sound: option.key })
                    else {
                      save.mutate({
                        scope,
                        site_id: scope === "site" ? siteId : null,
                        camera_id: scope === "camera" ? cameraId : null,
                        alert_type: picker,
                        sound: option.key,
                        enabled,
                      })
                    }
                    setPicker(null)
                  }}
                >
                  <span className="sound-option-name">{option.label_ar}</span>
                  <span className="sound-option-note">{option.description_ar}</span>
                </button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`معاينة ${option.label_ar}`}
                  onClick={() => playPreview(option.key)}
                >
                  <Play />
                  معاينة
                </Button>
              </div>
            )
          })}
        </div>
      </Modal>

      <p className="text-[10px] leading-relaxed text-muted-foreground">
        الصوت يُشغَّل على شاشة المراقبة المفتوحة في هذا المتصفح. الأصوات مولّدة داخل المشروع (بدون
        ملفات صوت خارجية أو ترخيص)، ويمكن استبدال نغمة أي نوع في أي وقت.
      </p>
    </div>
  )
}
