import type { Camera } from "@/types"

/**
 * Whether this camera raises an alert at all, as the console can tell from the server.
 *
 * A camera in `silent` mode with no work zone drawn is not a quiet camera. The zone gate throws
 * every negative PPE detection away before it can become an alert (`app/core/zones.py`:
 * `if mode == SILENT: continue`), so an install that registers cameras and never draws a zone
 * looks healthy and never alerts anyone. The server answers `zone_missing` when no zone is drawn
 * at all, which is the one case the console can state without guessing.
 *
 * Two exclusions keep the claim honest:
 * - a camera whose gate is off applies no zones, so it still alerts everywhere;
 * - a response that did not answer `zone_missing` (an older API) says "not asked", not "none",
 *   and the console must not turn silence into an alarm.
 */
export function cannotAlert(camera: Camera): boolean {
  return (
    camera.zone_mode === "silent" && camera.zone_missing === true && camera.zone_gate_mode !== "off"
  )
}

/** The cameras whose alerts nobody will receive until a work zone is drawn. */
export function camerasThatCannotAlert(cameras: Camera[]): Camera[] {
  return cameras.filter(cannotAlert)
}
