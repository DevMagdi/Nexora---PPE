import { useEffect, useRef, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Loader2, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import Modal from "@/components/Modal"
import {
  createCameraZone,
  deleteCameraZone,
  getCameraZones,
  getMjpegStreamUrl,
  setCameraZoneGateMode,
  setCameraZoneMode,
  updateCameraZone,
} from "@/lib/api"
import { getErrorMessage } from "@/lib/utils"
import { VEST_COLOURS, defaultTolerance, vestColour } from "./vestColours"
import { windowProblem } from "./zoneWindow"
import type { Camera, VestColour, ZoneKind } from "@/types"

// ISO weekdays, the numbering the API stores. The site works Sunday to Thursday, so the
// list starts on Sunday: an operator looking for "الجمعة" should not count from Monday.
const WEEKDAYS: { value: number; label: string }[] = [
  { value: 7, label: "الأحد" },
  { value: 1, label: "الاثنين" },
  { value: 2, label: "الثلاثاء" },
  { value: 3, label: "الأربعاء" },
  { value: 4, label: "الخميس" },
  { value: 5, label: "الجمعة" },
  { value: 6, label: "السبت" },
]

const ZONE_KIND_LABELS: Record<ZoneKind, string> = {
  work: "منطقة عمل",
  ignore: "منطقة تجاهل",
  restricted: "منطقة محظورة",
}

const CANVAS = 480

/**
 * Draw the work area a camera actually watches.
 *
 * Points are stored normalized (0..1) by the API, so a resolution change cannot move
 * the zone. The canvas is only a drawing surface.
 */
export default function ZoneEditor({
  camera,
  open,
  onClose,
}: {
  camera: Camera
  open: boolean
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const [points, setPoints] = useState<number[][]>([])
  const [kind, setKind] = useState<ZoneKind>("work")
  const [name, setName] = useState("منطقة العمل")
  // Hours are only meaningful for a restricted zone: a work or ignore zone is a statement
  // about ground, not about time, and the API refuses a window on one.
  const [windowMode, setWindowMode] = useState<"always" | "hours">("always")
  const [days, setDays] = useState<number[]>([])
  const [start, setStart] = useState("22:00")
  const [end, setEnd] = useState("06:00")
  // The colour a restricted zone accepts, and how far a reading may sit from it. Both only
  // matter for a restricted zone, and the API refuses them anywhere else.
  const [vest, setVest] = useState<VestColour>("blue")
  const [tolerance, setTolerance] = useState<number>(defaultTolerance("blue"))
  // Which saved zone is being edited. The polygon is not editable here on purpose: redrawing
  // the ground an alert is measured on is a new zone, and it leaves a create/delete trail.
  const [editing, setEditing] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  // The window rules the form can check itself. The API refuses the same shapes, in English,
  // after the request; a rule this screen can state is a rule it should not hand over.
  const windowError =
    kind === "restricted" ? windowProblem({ mode: windowMode, days, start, end }) : null
  // Local copy: the camera object handed in is a snapshot, so after a successful save the
  // radio would keep showing the old policy until the whole list refetched.
  const [mode, setLocalMode] = useState<"silent" | "whole_frame">(camera.zone_mode)
  const [gate, setLocalGate] = useState<"anchored" | "unanchored" | "off">(
    camera.zone_gate_mode ?? "anchored",
  )

  const zones = useQuery({
    queryKey: ["camera-zones", camera.id],
    queryFn: () => getCameraZones(camera.id),
    enabled: open,
  })

  const save = useMutation({
    mutationFn: () =>
      createCameraZone(camera.id, {
        name: name.trim() || "منطقة",
        kind,
        polygon: points,
        window:
          kind === "restricted" && windowMode === "hours"
            ? { mode: "hours", days, start, end }
            : null,
        vest_colour: kind === "restricted" ? vest : null,
        vest_tolerance_degrees: kind === "restricted" ? tolerance : null,
      }),
    onSuccess: () => {
      setPoints([])
      setError(null)
      queryClient.invalidateQueries({ queryKey: ["camera-zones", camera.id] })
      queryClient.invalidateQueries({ queryKey: ["cameras"] })
    },
    onError: (err) => setError(getErrorMessage(err)),
  })

  const setMode = useMutation({
    mutationFn: (mode: "silent" | "whole_frame") => setCameraZoneMode(camera.id, mode),
    onSuccess: (_data, saved) => {
      setError(null)
      setLocalMode(saved)
      queryClient.invalidateQueries({ queryKey: ["cameras"] })
    },
    onError: (err) => setError(getErrorMessage(err)),
  })

  const setGate = useMutation({
    mutationFn: (next: "anchored" | "unanchored" | "off") => setCameraZoneGateMode(camera.id, next),
    onSuccess: (_data, saved) => {
      setError(null)
      setLocalGate(saved)
      queryClient.invalidateQueries({ queryKey: ["cameras"] })
    },
    onError: (err) => setError(getErrorMessage(err)),
  })

  const saveEdit = useMutation({
    mutationFn: (zoneId: number) =>
      updateCameraZone(camera.id, zoneId, {
        name: name.trim() || "منطقة",
        window:
          kind === "restricted" && windowMode === "hours"
            ? { mode: "hours", days, start, end }
            : null,
        vest_colour: kind === "restricted" ? vest : null,
        vest_tolerance_degrees: kind === "restricted" ? tolerance : null,
      }),
    onSuccess: () => {
      setError(null)
      setEditing(null)
      queryClient.invalidateQueries({ queryKey: ["camera-zones", camera.id] })
    },
    onError: (err) => setError(getErrorMessage(err)),
  })

  const toggle = useMutation({
    mutationFn: (zone: { id: number; is_enabled: boolean }) =>
      updateCameraZone(camera.id, zone.id, { is_enabled: !zone.is_enabled }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["camera-zones", camera.id] }),
    onError: (err) => setError(getErrorMessage(err)),
  })

  const remove = useMutation({
    mutationFn: (zoneId: number) => deleteCameraZone(camera.id, zoneId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["camera-zones", camera.id] }),
    onError: (err) => setError(getErrorMessage(err)),
  })

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const context = canvas.getContext("2d")
    if (!context) return
    context.clearRect(0, 0, CANVAS, CANVAS)
    // Translucent over the live frame so the operator draws on the real scene; opaque
    // when the camera is stopped and there is nothing behind the canvas.
    context.fillStyle = camera.is_running ? "rgba(11,18,32,0.25)" : "#0b1220"
    context.fillRect(0, 0, CANVAS, CANVAS)
    context.strokeStyle = "rgba(148,163,184,0.18)"
    context.lineWidth = 1
    for (let step = 1; step < 6; step += 1) {
      const at = (CANVAS / 6) * step
      context.beginPath()
      context.moveTo(at, 0)
      context.lineTo(at, CANVAS)
      context.moveTo(0, at)
      context.lineTo(CANVAS, at)
      context.stroke()
    }
    const drawPolygon = (
      polygon: number[][],
      stroke: string,
      fill: string | null,
      dashed = false,
    ) => {
      if (polygon.length < 2) return
      context.beginPath()
      polygon.forEach(([x, y], index) => {
        const px = x * CANVAS
        const py = y * CANVAS
        if (index === 0) context.moveTo(px, py)
        else context.lineTo(px, py)
      })
      if (fill) {
        context.closePath()
        context.fillStyle = fill
        context.fill()
      }
      context.strokeStyle = stroke
      context.lineWidth = 2
      context.setLineDash(dashed ? [8, 6] : [])
      context.stroke()
      context.setLineDash([])
    }
    zones.data?.forEach((zone) =>
      drawPolygon(
        zone.polygon,
        zone.kind === "work" ? "#f2c14e" : zone.kind === "ignore" ? "#94a3b8" : "#ef4444",
        zone.kind === "work"
          ? "rgba(242,193,78,0.18)"
          : zone.kind === "ignore"
            ? "rgba(148,163,184,0.14)"
            : "rgba(239,68,68,0.22)",
        zone.kind === "restricted",
      ),
    )
    if (points.length) {
      drawPolygon(points, "#38bdf8", points.length >= 3 ? "rgba(56,189,248,0.25)" : null)
      points.forEach(([x, y]) => {
        context.beginPath()
        context.arc(x * CANVAS, y * CANVAS, 4, 0, Math.PI * 2)
        context.fillStyle = "#38bdf8"
        context.fill()
      })
    }
  }, [points, zones.data, camera.is_running])

  const workZones = zones.data?.filter((zone) => zone.kind === "work") ?? []

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`مناطق العمل — ${camera.name}`}
      description="ارسم حدود المنطقة التي يعمل فيها الناس. الإنذارات تُحتسب فقط لمن يقف داخل منطقة عمل."
      wide
    >
      <div className="grid gap-5 md:grid-cols-[480px_1fr]">
        <div className="space-y-3">
          <div className="relative">
            {camera.is_running && (
              <img
                src={getMjpegStreamUrl(camera.id)}
                alt=""
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 h-full w-full rounded-xl object-cover opacity-60"
              />
            )}
            <canvas
              ref={canvasRef}
              width={CANVAS}
              height={CANVAS}
              className="relative cursor-crosshair rounded-xl border border-border"
              onClick={(event) => {
                const rect = event.currentTarget.getBoundingClientRect()
                const x = (event.clientX - rect.left) / rect.width
                const y = (event.clientY - rect.top) / rect.height
                setPoints((current) => [...current, [Number(x.toFixed(4)), Number(y.toFixed(4))]])
              }}
            />
          </div>
          {!camera.is_running && (
            <p className="rounded-lg border border-border px-3 py-2 text-xs text-muted-foreground">
              الكاميرا متوقفة الآن، لذلك لا تظهر صورة خلف الرسم. شغّلها من بطاقة الكاميرا لترسم
              المنطقة على المشهد الحقيقي.
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            اضغط على الصورة لإضافة نقطة. ثلاث نقاط على الأقل. النقاط تُخزَّن نسبية للإطار فلا تتأثر
            بتغيّر الدقة.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => setPoints([])}>
              مسح الرسم
            </Button>
            <span className="text-xs text-muted-foreground">{points.length} نقطة</span>
          </div>
        </div>

        <div className="space-y-4">
          <div className="space-y-2">
            <label className="field-label" htmlFor="zone-name">
              اسم المنطقة
            </label>
            <input
              id="zone-name"
              className="field"
              // ZoneCreate.name is max_length=100. Without a cap here the field accepted a name
              // the server refuses, and the answer was a 422 instead of a stopped keystroke.
              maxLength={100}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
            <label className="field-label" htmlFor="zone-kind">
              النوع
            </label>
            <select
              id="zone-kind"
              className="field"
              value={kind}
              onChange={(event) => setKind(event.target.value as ZoneKind)}
            >
              <option value="work">منطقة عمل — يُحتسب داخلها الإنذار</option>
              <option value="ignore">منطقة تجاهل — لا يُحتسب داخلها شيء</option>
              <option value="restricted">
                منطقة محظورة — تنبيه على أي شخص يدخلها، بدون اشتراط أي مهمة
              </option>
            </select>
            {kind === "restricted" && (
              <div className="space-y-2 rounded-lg border border-red-500/40 bg-red-500/5 p-3">
                <label className="block text-xs font-medium" htmlFor="zone-window-mode">
                  متى تكون المنطقة محظورة؟
                </label>
                <select
                  id="zone-window-mode"
                  className="field"
                  value={windowMode}
                  onChange={(event) => {
                    const next = event.target.value as "always" | "hours"
                    setWindowMode(next)
                    // Hours with no day ticked is the state the API refuses, so the seven days
                    // are ticked for the operator instead of left as a rule to discover. A
                    // window they then narrow is a decision they made, and what is ticked is
                    // visible before they save.
                    if (next === "hours" && days.length === 0)
                      setDays(WEEKDAYS.map((day) => day.value))
                  }}
                >
                  <option value="always">على مدار اليوم</option>
                  <option value="hours">في ساعات وأيام محددة</option>
                </select>
                {windowMode === "hours" && (
                  <>
                    <div className="flex flex-wrap gap-2">
                      {WEEKDAYS.map((day) => (
                        <label key={day.value} className="flex items-center gap-1 text-xs">
                          <input
                            type="checkbox"
                            checked={days.includes(day.value)}
                            onChange={(event) =>
                              setDays((current) =>
                                event.target.checked
                                  ? [...current, day.value]
                                  : current.filter((value) => value !== day.value),
                              )
                            }
                          />
                          {day.label}
                        </label>
                      ))}
                    </div>
                    <div className="flex items-center gap-2">
                      <label className="text-xs" htmlFor="zone-window-start">
                        من
                      </label>
                      <input
                        id="zone-window-start"
                        type="time"
                        className="field"
                        value={start}
                        onChange={(event) => setStart(event.target.value)}
                      />
                      <label className="text-xs" htmlFor="zone-window-end">
                        إلى
                      </label>
                      <input
                        id="zone-window-end"
                        type="time"
                        className="field"
                        value={end}
                        onChange={(event) => setEnd(event.target.value)}
                      />
                    </div>
                    <p className="text-[11px] text-muted-foreground">
                      الوقت بتوقيت الموقع. لو «إلى» قبل «من» فالمنطقة تمتد بعد منتصف الليل: 22:00
                      إلى 06:00 يوم الجمعة يعني من ليلة الجمعة حتى صباح السبت. خارج هذه الساعات لا
                      يصدر أي تنبيه.
                    </p>
                    {windowError && (
                      <p role="alert" className="text-[11px] font-medium text-amber-300">
                        {windowError}
                      </p>
                    )}
                  </>
                )}
                <div className="space-y-2 border-t border-red-500/20 pt-3">
                  <label className="field-label" htmlFor="zone-vest">
                    لون الفيست المسموح داخل المنطقة
                  </label>
                  <div className="flex items-center gap-2">
                    <span
                      aria-hidden
                      className="size-4 shrink-0 rounded-full border border-border"
                      style={{ background: vestColour(vest)?.swatch ?? "#64748b" }}
                    />
                    <select
                      id="zone-vest"
                      className="field"
                      value={vest}
                      onChange={(event) => {
                        const next = event.target.value as VestColour
                        setVest(next)
                        // A new colour starts at its own tolerance: the yellows need a tighter
                        // one than green or purple, so carrying the old number over would be
                        // either too loose or too strict for no reason.
                        setTolerance(defaultTolerance(next))
                      }}
                    >
                      {VEST_COLOURS.map((colour) => (
                        <option key={colour.value} value={colour.value}>
                          {colour.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <label className="field-label" htmlFor="zone-tolerance">
                    سماحية اللون: {tolerance}°
                  </label>
                  <input
                    id="zone-tolerance"
                    type="range"
                    min={5}
                    max={60}
                    step={1}
                    className="w-full accent-red-500"
                    value={tolerance}
                    onChange={(event) => setTolerance(Number(event.target.value))}
                  />
                  <p className="text-[11px] text-muted-foreground">
                    السماحية هي مقدار اختلاف درجة اللون المسموح به قبل أن يُعتبر لونًا آخر. الرقم
                    الأعلى أسمح في الإضاءة الضعيفة، لكنه يقرّب اللون من جاره: الأصفر الفسفوري
                    والأخضر الليموني، والكحلي والأزرق، والأسود والرمادي. ابدأ بالرقم الافتراضي للون،
                    ولا ترفعه إلا إذا كانت إضاءة الموقع تجعل الفيست الصحيح يُقرأ لونًا آخر.
                  </p>
                  <p className="text-[11px] text-muted-foreground">
                    هذه الطبقة تحتاج شخصًا بحجم كافٍ في الصورة: الصندوق أقصر من ٤٠ بكسل لا يكفي
                    لقراءة لون الفيست بثقة. في هذه الحالة تكون النتيجة «غير محدد» مع السبب، ولا
                    تُحتسب «مصرح». كاميرا بعيدة عن المدخل تُظهر الأشخاص أصغر من ذلك، فالتثبيت القريب
                    من نقطة الدخول هو شرط عمل هذه الطبقة.
                  </p>
                </div>
                <p className="text-[11px] text-muted-foreground">
                  التنبيه لا يعرف هوية الشخص: يسجّل المكان والوقت وصورة الدليل، ويصل للمشرف على
                  تلجرام وواتساب. هذا ليس تصريح دخول ولا استثناء لأحد.
                </p>
              </div>
            )}
            {/* A second, separate choice: what to do with a PPE box whose person cannot be
                found. It does not change what counts as a violation for any camera that
                keeps the default. */}
            <label className="field-label" htmlFor="zone-gate">
              صندوق الوقاية بلا شخص
            </label>
            <select
              id="zone-gate"
              className="field"
              value={gate}
              disabled={setGate.isPending}
              onChange={(event) =>
                setGate.mutate(event.target.value as "anchored" | "unanchored" | "off")
              }
            >
              <option value="anchored">
                مرتبط بالشخص — الافتراضي (لا يُحتسب إلا داخل المنطقة)
              </option>
              <option value="unanchored">
                يُحتسب بلا شخص — يُنبَّه ويُذكر أن الشخص لم يُحدَّد
              </option>
              <option value="off">إيقاف المناطق لهذه الكاميرا — يُحتسب في الإطار كله</option>
            </select>
            <p className="text-[11px] text-muted-foreground">
              هذا لا يغيّر ما يُعدّ مخالفة في أي كاميرا تبقى على الافتراضي. الكاميرا التي ترى
              الواقيات ولا ترى الأشخاص تُخفَّض حالتها وتقول ذلك في بطاقتها.
            </p>
          </div>
          {error && <p className="text-xs text-red-400">{error}</p>}
          {editing !== null && (
            <div className="space-y-2 rounded-lg border border-amber-500/40 bg-amber-500/5 p-3">
              <p className="text-xs font-medium">تعديل «{name}»: الاسم والساعات ولون الفيست</p>
              <p className="text-[11px] text-muted-foreground">
                المضلع لا يتغير من هنا. لتغيير الأرض التي يُقاس عليها التنبيه، احذف المنطقة وارسمها
                من جديد.
              </p>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  disabled={saveEdit.isPending || windowError !== null}
                  onClick={() => saveEdit.mutate(editing)}
                >
                  حفظ التعديل
                </Button>
                <Button variant="outline" size="sm" onClick={() => setEditing(null)}>
                  إلغاء
                </Button>
              </div>
            </div>
          )}
          <Button
            className="w-full"
            disabled={points.length < 3 || save.isPending || windowError !== null}
            onClick={() => save.mutate()}
          >
            {save.isPending ? <Loader2 className="animate-spin" /> : null}
            حفظ المنطقة
          </Button>

          <div className="space-y-2">
            <p className="text-xs font-medium">المناطق المحفوظة</p>
            {zones.data?.length ? (
              zones.data.map((zone) => (
                <div
                  key={zone.id}
                  className="flex items-center justify-between rounded-lg border border-border px-3 py-2 text-xs"
                >
                  <span>
                    {zone.name} · {ZONE_KIND_LABELS[zone.kind]} ·{" "}
                    {zone.kind === "restricted"
                      ? `${zone.window?.summary ?? "على مدار اليوم"} · فيست ${
                          vestColour(zone.vest_colour)?.label ?? "غير محدد"
                        } (±${zone.vest_tolerance_degrees ?? "افتراضي"}°) · `
                      : ""}
                    {zone.polygon.length - 1} نقطة
                    {!zone.is_enabled ? " · موقوفة" : ""}
                  </span>
                  <span className="flex items-center gap-1">
                    {zone.kind === "restricted" && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setEditing(zone.id)
                          setName(zone.name)
                          setKind(zone.kind)
                          setWindowMode(zone.window?.mode ?? "always")
                          setDays(zone.window?.days ?? [])
                          setStart(zone.window?.start ?? "22:00")
                          setEnd(zone.window?.end ?? "06:00")
                          const colour = zone.vest_colour ?? "blue"
                          setVest(colour)
                          setTolerance(zone.vest_tolerance_degrees ?? defaultTolerance(colour))
                          setPoints([])
                        }}
                      >
                        تعديل
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={toggle.isPending}
                      onClick={() => toggle.mutate(zone)}
                    >
                      {zone.is_enabled ? "إيقاف" : "تفعيل"}
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`حذف ${zone.name}`}
                      disabled={remove.isPending}
                      onClick={() => remove.mutate(zone.id)}
                    >
                      <Trash2 />
                    </Button>
                  </span>
                </div>
              ))
            ) : (
              <p className="text-xs text-muted-foreground">لا توجد مناطق بعد.</p>
            )}
          </div>

          <div className="space-y-2 rounded-lg border border-border p-3">
            <p className="text-xs font-medium">وضع المنطقة</p>
            <label className="flex items-start gap-2 text-xs">
              <input
                type="radio"
                name="zone-mode"
                className="mt-0.5"
                checked={mode === "silent"}
                disabled={setMode.isPending}
                onChange={() => setMode.mutate("silent")}
              />
              <span>
                <span className="font-medium">صامتة حتى تُرسم منطقة عمل</span>
                <span className="block text-muted-foreground">
                  لا إنذارات إطلاقًا من هذه الكاميرا قبل رسم منطقة. هذا هو الوضع الافتراضي للكاميرات
                  الجديدة، واختياره يعني أن الكاميرا تراقب ولا تنبّه.
                </span>
              </span>
            </label>
            <label className="flex items-start gap-2 text-xs">
              <input
                type="radio"
                name="zone-mode"
                className="mt-0.5"
                checked={mode === "whole_frame"}
                disabled={setMode.isPending}
                onChange={() => setMode.mutate("whole_frame")}
              />
              <span>
                <span className="font-medium">الإطار كله عند غياب المنطقة</span>
                <span className="block text-muted-foreground">
                  تُحتسب الإنذارات في أي مكان بالصورة قبل رسم منطقة — وهو سلوك الكاميرات القديمة،
                  ويُنتج إنذارات على الزائرين والمارة. بمجرد رسم منطقة عمل يعود الحساب داخلها فقط.
                </span>
              </span>
            </label>
            {setMode.isPending && <p className="text-xs text-muted-foreground">جارٍ الحفظ…</p>}
          </div>

          {workZones.length === 0 && kind !== "restricted" && (
            <p className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
              هذه الكاميرا بلا منطقة عمل، والوضع الحالي:{" "}
              {mode === "silent"
                ? "صامتة — لا إنذارات حتى تُرسم منطقة."
                : "الإطار كله — إنذارات على أي شخص في الصورة، بما فيهم الزائرون."}
            </p>
          )}
          <p className="rounded-lg border border-border px-3 py-2 text-xs text-muted-foreground">
            حدّ معروف: لا يُحتسب إنذار لمن لا يوجد له صندوق شخص (Person) يمكن ربطه بالمنطقة. لذلك
            دقة استدعاء المناطق محدودة بدقة استدعاء الأشخاص، وخصوصًا البعيدين عن الكاميرا.
          </p>
        </div>
      </div>
    </Modal>
  )
}
