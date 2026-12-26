import type { Camera } from "@/types"

/**
 * Whether this camera raises a PPE alert at all, as the console can tell from the server.
 *
 * A camera in `silent` mode with no work zone drawn is not a quiet camera. The zone gate throws
 * every negative PPE detection away before it can become an alert (`app/core/zones.py`: a camera
 * derives `silent` from its configured mode whenever it has no **work** zone, and `silent` then
 * `continue`s past every `NO-*` box). An install that registers cameras and never draws a work
 * zone looks healthy and never alerts anyone.
 *
 * The predicate keys on the work zone, not on "no zones at all": a camera whose only zone is a
 * restricted or ignore polygon derives `silent` for PPE exactly the same way, and an operator who
 * drew the hazard area on the gate camera and no work zone on it is the second most likely
 * first-day mistake. `work_zone_missing` is the server's own answer to that question.
 *
 * What this does NOT say is that the camera is blind. A restricted zone is evaluated separately
 * from the PPE gate (`app/core/restricted.py`), so a camera with one still alerts on intrusion
 * while raising no PPE alert. Every sentence built on this predicate is scoped to PPE.
 *
 * Two exclusions keep the claim honest:
 * - a camera whose gate is off applies no zones, so it still raises PPE alerts everywhere;
 * - a response that did not answer `work_zone_missing` (an older API), or answered `null`
 *   because the caller did not load the zones, says "not asked", not "none drawn", and the
 *   console must not turn silence into an alarm.
 */
export function cannotRaisePpeAlert(camera: Camera): boolean {
  return (
    camera.zone_mode === "silent" &&
    camera.work_zone_missing === true &&
    camera.zone_gate_mode !== "off"
  )
}

/** The cameras that will raise no PPE alert until a work zone is drawn. */
export function camerasWithNoPpeAlert(cameras: Camera[]): Camera[] {
  return cameras.filter(cannotRaisePpeAlert)
}
