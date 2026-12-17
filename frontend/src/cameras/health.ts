import type { Camera, CameraHealthState, ConnectionStatus } from "@/types"

// One camera, two sources that describe it: the health snapshot the worker publishes and
// the connection state the API reports. They are sampled at different moments, so the
// badge must never take the kinder of the two: a stale health snapshot must not paint a
// green badge on a camera nobody can see, and a stale connection row must not talk over a
// health state that says the camera is blind.
const SEVERITY: Record<CameraHealthState, number> = {
  ok: 0,
  off: 0,
  degraded: 1,
  blind: 2,
}

// A camera that stopped delivering frames is reported as "retrying", which is a fault.
// "error" keeps its own label on the card, so it is not folded in here.
const CONNECTION_FAULT: ConnectionStatus[] = ["retrying"]

export function badgeState(camera: Camera): CameraHealthState | null {
  const health = camera.health?.state
  // Stopped on purpose is not a fault, whatever the connection row says.
  if (health === "off") return "off"
  const connection: CameraHealthState = CONNECTION_FAULT.includes(camera.connection_status)
    ? "degraded"
    : "ok"
  if (health === undefined) return connection === "ok" ? null : connection
  return SEVERITY[connection] > SEVERITY[health] ? connection : health
}

export function badgeTone(camera: Camera, state: CameraHealthState | null): string {
  if (state === "blind" || camera.connection_status === "error") return "badge-danger"
  if (state === "degraded") return "badge-warning"
  if (state === "ok" && camera.is_running) return "badge-success"
  return ""
}
