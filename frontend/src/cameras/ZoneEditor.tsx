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
} from "@/lib/api"
import { getErrorMessage } from "@/lib/utils"
import type { Camera, ZoneKind } from "@/types"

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
  const [error, setError] = useState<string | null>(null)

  const zones = useQuery({
    queryKey: ["camera-zones", camera.id],
    queryFn: () => getCameraZones(camera.id),
    enabled: open,
  })

  const save = useMutation({
    mutationFn: () =>
      createCameraZone(camera.id, { name: name.trim() || "منطقة", kind, polygon: points }),
    onSuccess: () => {
      setPoints([])
      setError(null)
      queryClient.invalidateQueries({ queryKey: ["camera-zones", camera.id] })
      queryClient.invalidateQueries({ queryKey: ["cameras"] })
    },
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
    const drawPolygon = (polygon: number[][], stroke: string, fill: string | null) => {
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
      context.stroke()
    }
    zones.data?.forEach((zone) =>
      drawPolygon(
        zone.polygon,
        zone.kind === "work" ? "#f2c14e" : "#ef4444",
        zone.kind === "work" ? "rgba(242,193,78,0.18)" : "rgba(239,68,68,0.18)",
      ),
    )
    if (points.length) {
      drawPolygon(
        points,
        "#38bdf8",
        points.length >= 3 ? "rgba(56,189,248,0.25)" : null,
      )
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
            اضغط على الصورة لإضافة نقطة. ثلاث نقاط على الأقل. النقاط تُخزَّن نسبية للإطار فلا
            تتأثر بتغيّر الدقة.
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
            </select>
          </div>
          {error && <p className="text-xs text-red-400">{error}</p>}
          <Button
            className="w-full"
            disabled={points.length < 3 || save.isPending}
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
                    {zone.name} ·{" "}
                    {zone.kind === "work" ? "منطقة عمل" : "منطقة تجاهل"} ·{" "}
                    {zone.polygon.length - 1} نقطة
                  </span>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`حذف ${zone.name}`}
                    disabled={remove.isPending}
                    onClick={() => remove.mutate(zone.id)}
                  >
                    <Trash2 />
                  </Button>
                </div>
              ))
            ) : (
              <p className="text-xs text-muted-foreground">لا توجد مناطق بعد.</p>
            )}
          </div>

          {workZones.length === 0 && (
            <p className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
              هذه الكاميرا بلا منطقة عمل. حسب الإعداد الحالي فهي إمّا صامتة تمامًا، وإمّا تحتسب
              الإنذار على الإطار كله — راجع «وضع المنطقة» في بطاقة الكاميرا.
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
