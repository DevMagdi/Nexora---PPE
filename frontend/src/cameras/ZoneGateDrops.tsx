import { delivering, statusLabel } from "@/cameras/health"
import { num } from "@/lib/formatters"
import type { Camera } from "@/types"

/**
 * Detections the work-zone gate threw away, on the card of the camera that saw them.
 *
 * The gate is right and silent: a detection only counts when its person stands inside a work
 * zone, so a camera whose zone misses the walkway raises nothing and reads as calm. This is
 * the number that separates "the camera sees nothing" from "the zone covers nothing".
 *
 * A zero here is a measurement, and only a camera that is delivering can make one. A camera
 * that is not delivering shows its own state in the value instead of a zero the operator
 * would read as a clean zone; drops it recorded before it stopped stay visible beside it.
 */
export default function ZoneGateDrops({ camera }: { camera: Camera }) {
  const measured = delivering(camera)
  const status = statusLabel(camera)
  const recorded = Boolean(camera.zone_gate_dropped_last_hour || camera.zone_gate_dropped_last_day)
  const figure = (count: number | undefined) => (measured || count ? num(count) : status)
  return (
    <div className="mb-5 rounded-lg border border-border bg-muted px-4 py-3">
      <p className="text-[11px] font-medium">رصدات خارج منطقة العمل لم تُحتسب</p>
      <div className="mt-2 grid grid-cols-2 gap-3">
        {[
          { label: "آخر ساعة", count: camera.zone_gate_dropped_last_hour },
          { label: "آخر 24 ساعة", count: camera.zone_gate_dropped_last_day },
        ].map((item) => (
          <div key={item.label}>
            <p
              className={
                measured || item.count
                  ? "latin text-sm font-medium text-foreground"
                  : "text-[11px] font-medium text-foreground"
              }
            >
              {figure(item.count)}
            </p>
            <p className="mt-0.5 text-[10px] text-muted-foreground">{item.label}</p>
          </div>
        ))}
      </div>
      {!measured && recorded && (
        <p className="mt-2 text-[11px] text-muted-foreground">
          {status}. الأعداد المسجّلة من آخر بثّ.
        </p>
      )}
    </div>
  )
}
