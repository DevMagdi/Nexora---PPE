import { ArrowUpLeft, Map, TriangleAlert } from "lucide-react"
import { Button } from "@/components/ui/button"
import { cameraCount } from "@/lib/formatters"
import type { Camera } from "@/types"

/**
 * The camera that cannot alert, said in the two places a person looks.
 *
 * The card is for the camera itself; the banner is the count at the top of the screen. Both say
 * the same three things: this camera is in silent mode, no work zone is drawn on it, and until
 * one is drawn no alert will come from it. The configuration error the other notice describes
 * (a detection recorded outside every zone) is not what happens here: with silent mode and no
 * zone there is no detection left to record.
 */

export function CannotAlertCard({
  camera,
  canManageZones,
  onDrawZones,
}: {
  camera: Camera
  canManageZones: boolean
  onDrawZones: (camera: Camera) => void
}) {
  return (
    <div role="alert" className="notice notice-error mb-5 flex items-start gap-3">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-xs font-semibold text-destructive">هذه الكاميرا لا تُنبّه أحدًا</p>
        <p className="mt-1 text-[11px] leading-relaxed">
          لن يُرسل أي تنبيه من «{camera.name}» حتى تُرسم لها منطقة عمل واحدة. وضعها «صامتة حتى تُرسم
          منطقة عمل»، ولا توجد منطقة مرسومة عليها، فكل رصد لمعدات الوقاية منها يُهمَل قبل أن يصبح
          تنبيهًا.
          {canManageZones
            ? " ارسم منطقة عمل من الزر أدناه."
            : " رسم المناطق يحتاج صلاحية إدارة المناطق؛ أبلغ مسؤول السلامة في موقعك."}
        </p>
        {canManageZones && (
          <Button variant="outline" size="sm" className="mt-3" onClick={() => onDrawZones(camera)}>
            <Map />
            رسم المناطق
          </Button>
        )}
      </div>
    </div>
  )
}

export function CannotAlertBanner({
  cameras,
  canManageZones,
  onDrawZones,
}: {
  cameras: Camera[]
  canManageZones: boolean
  onDrawZones: (camera: Camera) => void
}) {
  if (!cameras.length) return null
  const count = cameras.length
  // Arabic counts the pair with a dual verb, so "كاميرتان لا تُنبّه أحدًا" would be wrong.
  const verb = count === 2 ? "لا تُنبّهان أحدًا" : "لا تُنبّه أحدًا"
  return (
    <section role="alert" className="notice notice-error">
      <div className="flex items-start gap-3">
        <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-destructive">
            {cameraCount(count)} {verb}
          </p>
          <p className="mt-1 text-[11px] leading-relaxed">
            وضعها «صامتة حتى تُرسم منطقة عمل» ولا توجد منطقة مرسومة عليها، فلا يصلك منها تنبيه واحد
            مهما رأت. لا خطأ في الاتصال ولا في الوزن يُظهر هذا؛ الإعداد وحده. حتى تُرسم منطقة عمل
            لهذه الكاميرات، لا تُنبّه.
          </p>
          {!canManageZones && (
            <p className="mt-1 text-[11px] text-muted-foreground">
              رسم المناطق يحتاج صلاحية إدارة المناطق؛ أبلغ مسؤول السلامة في موقعك.
            </p>
          )}
          <ul className="mt-2 space-y-1.5 text-[11px]">
            {cameras.map((camera) => (
              <li key={camera.id} className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{camera.name}</span>
                {canManageZones && (
                  <Button variant="outline" size="sm" onClick={() => onDrawZones(camera)}>
                    <Map />
                    رسم المناطق
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  )
}

/**
 * The same count on the overview, where the numbers are read before the camera cards.
 *
 * One line and a way in: a supervisor who is not allowed to draw zones still has to know that
 * the site is not watched, and the account that is allowed goes straight to the editor.
 */
export function CannotAlertSummary({
  cameras,
  onOpenCameras,
}: {
  cameras: Camera[]
  onOpenCameras: () => void
}) {
  if (!cameras.length) return null
  const count = cameras.length
  const verb = count === 2 ? "لا تُنبّهان أحدًا" : "لا تُنبّه أحدًا"
  return (
    <section role="alert" className="notice notice-error">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
          <div className="min-w-0">
            <p className="text-xs font-semibold text-destructive">
              {cameraCount(count)} {verb}
            </p>
            <p className="mt-1 text-[11px] leading-relaxed">
              وضعها «صامتة حتى تُرسم منطقة عمل» ولا توجد منطقة مرسومة عليها، فلا يصلك منها تنبيه
              واحد مهما رأت. لا خطأ في الاتصال ولا في الوزن يُظهر هذا؛ الإعداد وحده.
            </p>
            <p className="mt-1 text-[11px] text-muted-foreground">
              {cameras.map((camera) => camera.name).join("، ")}
            </p>
          </div>
        </div>
        <Button variant="outline" size="sm" onClick={onOpenCameras}>
          افتح إدارة الكاميرات
          <ArrowUpLeft />
        </Button>
      </div>
    </section>
  )
}
