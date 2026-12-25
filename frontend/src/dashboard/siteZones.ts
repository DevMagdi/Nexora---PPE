import type { Camera, CameraZone } from "@/types"

/**
 * The zone names a site actually has, read from its cameras.
 *
 * A zone is drawn on a camera, so the cameras are the only place the real names exist. The
 * server refuses an account zone that no camera carries, which means a free-text field can only
 * ever produce a 422: the account screen offers these names and nothing else.
 */
export interface SiteZones {
  /** Every zone name drawn on the site's cameras, in the order the cameras gave them. */
  names: string[]
  /** How many of the site's cameras answered with their zones. */
  answered: number
  /** Whether any camera on the site has at least one zone drawn. */
  drawn: boolean
}

export function siteZoneNames(
  cameras: Camera[],
  zonesByCamera: Record<number, CameraZone[] | undefined>,
  siteId: number | null,
): SiteZones {
  const onSite = cameras.filter((camera) => siteId === null || camera.site_id === siteId)
  const names: string[] = []
  let answered = 0
  for (const camera of onSite) {
    const zones = zonesByCamera[camera.id]
    if (!zones) continue
    answered += 1
    for (const zone of zones) {
      const name = (zone.name ?? "").trim()
      if (name && !names.includes(name)) names.push(name)
    }
  }
  return { names, answered, drawn: names.length > 0 }
}

/**
 * The empty state, said as a state rather than left as an empty dropdown.
 *
 * "No zones" is not a value the administrator can pick around: until a zone is drawn on a
 * camera, no account on that site can be given one. So the sentence names who draws them and
 * where, and it says plainly when this account cannot.
 */
export function noZonesSentence(siteName: string | null, canDrawZones: boolean): string {
  const site = siteName?.trim() ? `«${siteName.trim()}»` : "هذا الموقع"
  const head = `لم تُرسم أي منطقة على كاميرات ${site} بعد، فلا توجد منطقة تُعيَّن لحساب عليه.`
  return canDrawZones
    ? `${head} المنطقة تُرسم على الكاميرا من «إدارة الكاميرات» ← زر المناطق، ثم تظهر هنا للاختيار.`
    : `${head} رسم المناطق يحتاج صلاحية إدارة المناطق؛ أبلغ مسؤول السلامة في موقعك.`
}

/** What a refused zone write says, so a 422 reads as something a person can act on. */
export const ZONE_REFUSED_SENTENCE =
  "المنطقة المختارة غير موجودة على كاميرات هذا الموقع. أعد تحميل الصفحة واختر من المناطق المعروضة."
