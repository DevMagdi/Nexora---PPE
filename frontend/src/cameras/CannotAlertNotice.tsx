import { ArrowUpLeft, Info, Map, TriangleAlert } from "lucide-react"
import { Button } from "@/components/ui/button"
import { cameraCount } from "@/lib/formatters"
import type { Camera } from "@/types"

/**
 * The camera that raises no PPE alert, said in the three places a person looks.
 *
 * Every sentence here is scoped to PPE on purpose. The camera's zone mode silences the PPE gate;
 * it does not silence a restricted zone, which is evaluated separately and still fires on
 * intrusion. A widened "this camera alerts nobody" would trade one silence for one lie.
 *
 * The card is for the camera itself; the banner is the count at the top of the screen. Both say
 * the same thing: no work zone is drawn, so no PPE alert will come from it until one is. The
 * configuration error the other notice describes (a detection recorded outside every zone) is not
 * what happens here: with silent mode and no work zone there is no PPE detection left to record.
 */

/** Why there is no work zone, in the words that fit what the server said about the camera. */
function whyNoWorkZone(camera: Camera): string {
  if (camera.zone_missing === false)
    // Zones exist, none of them is a work zone: the operator drew the hazard area and stopped.
    // This is the common case, so it is the one written to be read twice.
    return "وضعها «صامتة حتى تُرسم منطقة عمل»، والمناطق المرسومة عليها ليست مناطق عمل: تنبيهات الدخول إلى المناطق المحظورة تعمل، أما رصدات الوقاية فلا تُحتسب في أي منها."
  return "وضعها «صامتة حتى تُرسم منطقة عمل»، ولا توجد منطقة مرسومة عليها، فكل رصد لمعدات الوقاية منها يُهمَل قبل أن يصبح تنبيهًا."
}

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
    <div role="status" className="notice notice-error mb-5 flex items-start gap-3">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-xs font-semibold text-destructive">
          لا تنبيه لمعدات الوقاية من هذه الكاميرا
        </p>
        <p className="mt-1 text-[11px] leading-relaxed">
          لن يُرسل أي تنبيه لمعدات الوقاية من «{camera.name}» حتى تُرسم لها منطقة عمل واحدة.{" "}
          {whyNoWorkZone(camera)}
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
  const verb = count === 2 ? "لا تُنبّهان على معدات الوقاية" : "لا تُنبّه على معدات الوقاية"
  return (
    <section role="status" className="notice notice-error">
      <div className="flex items-start gap-3">
        <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-destructive">
            {cameraCount(count)} {verb}
          </p>
          <p className="mt-1 text-[11px] leading-relaxed">
            وضعها «صامتة حتى تُرسم منطقة عمل» ولا توجد لها منطقة عمل مرسومة، فلا يصلك منها تنبيه
            لمعدات الوقاية مهما رأت — سواء لم تُرسم عليها أي منطقة، أو رُسمت عليها مناطق ليست مناطق
            عمل. لا خطأ في الاتصال ولا في الوزن يُظهر هذا؛ الإعداد وحده. تنبيهات الدخول إلى المناطق
            المحظورة تعمل كما هي.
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
  camerasUnreadable = false,
  onOpenCameras,
}: {
  cameras: Camera[]
  /** Whether the camera list itself failed to load, so the count is unknown rather than zero. */
  camerasUnreadable?: boolean
  onOpenCameras: () => void
}) {
  if (camerasUnreadable)
    // A safety warning that disappears when its data fails reads as "no camera has this
    // problem", which is the one reading that must never appear on this screen. The count is
    // unknown, and the line says so in those words instead of printing nothing.
    return (
      <section role="status" className="notice">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <div className="min-w-0">
              <p className="text-xs font-medium">عدد الكاميرات التي لا تُنبّه غير معروف الآن</p>
              <p className="mt-1 text-[11px] leading-relaxed">
                لا يمكن معرفة عدد الكاميرات التي لا تُنبّه على معدات الوقاية: قائمة الكاميرات غير
                مقروءة. هذا لا يعني أنها سليمة؛ يعني أننا لا نعرف.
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
  if (!cameras.length) return null
  const count = cameras.length
  const verb = count === 2 ? "لا تُنبّهان على معدات الوقاية" : "لا تُنبّه على معدات الوقاية"
  return (
    <section role="status" className="notice notice-error">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
          <div className="min-w-0">
            <p className="text-xs font-semibold text-destructive">
              {cameraCount(count)} {verb}
            </p>
            <p className="mt-1 text-[11px] leading-relaxed">
              وضعها «صامتة حتى تُرسم منطقة عمل»، ولا توجد لها منطقة عمل مرسومة، فلا يصلك منها تنبيه
              لمعدات الوقاية مهما رأت. لا خطأ في الاتصال ولا في الوزن يُظهر هذا؛ الإعداد وحده.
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

/**
 * The camera whose zones are not doing the work, in the two states that are not silence.
 *
 * - `whole_frame`: no work zone is drawn, so the camera alerts on everything it sees - visitors
 *   and passers-by included - and no alert names a zone, so none can be attributed to a zone
 *   owner. `app/db/models.py` calls this the grandfathered behaviour and asks the console to say
 *   the camera is unzoned. It drops nothing, so it is not a configuration error.
 * - gate off: the zones are not applied at all, drawn or not, so every PPE detection alerts
 *   wherever it is.
 *
 * The silent camera with no work zone is the card above, not this: that one really does drop
 * every PPE detection. A notice that says "detections are recorded outside every zone" is true
 * for neither of these, which is why the old catch-all notice is gone.
 */
export function ZoneNotAppliedNotice({
  camera,
  canManageZones,
  onDrawZones,
}: {
  camera: Camera
  canManageZones: boolean
  onDrawZones: (camera: Camera) => void
}) {
  const gateOff = camera.zone_gate_mode === "off"
  const unzoned = (camera.work_zone_missing ?? camera.zone_missing) === true
  if (!gateOff && !(camera.zone_mode === "whole_frame" && unzoned)) return null
  return (
    <div role="status" className="notice mb-5 flex items-start gap-3">
      <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-xs font-medium">
          {gateOff
            ? "مناطق هذه الكاميرا لا تُطبَّق"
            : "الكاميرا بلا منطقة عمل، وتُنبّه على الإطار كله"}
        </p>
        <p className="mt-1 text-[11px] leading-relaxed">
          {gateOff
            ? `وضع بوابة المناطق مغلق على «${camera.name}»، فكل رصد لمعدات الوقاية يُنبّه في أي مكان بالصورة، والمناطق المرسومة عليها لا تُحتسب. هذا اختيار صريح وليس خطأ إعداد، لكن التنبيه لن يحمل اسم منطقة. أعِد تشغيل البوابة من محرر المناطق لتصبح المناطق فعّالة.`
            : `لم تُرسم منطقة عمل على «${camera.name}»، ووضعها «الإطار كله عند غياب المنطقة»: تُحتسب كل مخالفة لمعدات الوقاية في الإطار كله، بما فيها مخالفات الزائرين والمارة، ولا يحمل أي تنبيه اسم منطقة، فلا يُنسب إلى مسؤول منطقة.`}
          {!gateOff && canManageZones
            ? " ارسم منطقة عمل ليقتصر الحساب عليها."
            : !gateOff
              ? " رسم المناطق يحتاج صلاحية إدارة المناطق؛ أبلغ مسؤول السلامة في موقعك."
              : ""}
        </p>
        {!gateOff && canManageZones && (
          <Button variant="outline" size="sm" className="mt-3" onClick={() => onDrawZones(camera)}>
            <Map />
            رسم المناطق
          </Button>
        )}
      </div>
    </div>
  )
}
