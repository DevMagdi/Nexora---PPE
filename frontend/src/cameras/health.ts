import { CONNECTION_LABEL } from "@/cameras/sources"
import type { Camera, CameraHealthState, ConnectionStatus } from "@/types"

// The camera's own health, as the card says it.
export const HEALTH_LABEL: Record<CameraHealthState, string> = {
  ok: "سليمة",
  degraded: "تحتاج مراجعة",
  blind: "لا تبث فيديو",
  off: "متوقفة",
  completed: "انتهى المقطع",
}

// One camera, two sources that describe it: the health snapshot the worker publishes and
// the connection state the API reports. They are sampled at different moments, so the
// badge must never take the kinder of the two: a stale health snapshot must not paint a
// green badge on a camera nobody can see, and a stale connection row must not talk over a
// health state that says the camera is blind.
const SEVERITY: Record<CameraHealthState, number> = {
  ok: 0,
  off: 0,
  // A finished one-off clip delivered every frame it had; it is not a fault.
  completed: 0,
  degraded: 1,
  blind: 2,
}

// A camera that stopped delivering frames is reported as "retrying", which is a fault.
// "error" keeps its own label on the card, so it is not folded in here.
const CONNECTION_FAULT: ConnectionStatus[] = ["retrying"]

export function badgeState(camera: Camera): CameraHealthState | null {
  const health = camera.health?.state
  // Stopped on purpose, or finished on purpose, is not a fault, whatever the connection row says.
  if (health === "off") return "off"
  if (health === "completed") return "completed"
  const connection: CameraHealthState = CONNECTION_FAULT.includes(camera.connection_status)
    ? "degraded"
    : "ok"
  if (health === undefined) return connection === "ok" ? null : connection
  return SEVERITY[connection] > SEVERITY[health] ? connection : health
}

/**
 * What the card says about the camera, in one word or phrase: the worse of its health
 * snapshot and its connection state, and the connection label when there is no snapshot yet.
 * The badge and the counters that depend on the camera's state read it from here, so a card
 * cannot call the same camera two different things.
 */
export function statusLabel(camera: Camera): string {
  const state = badgeState(camera)
  if (state && state !== "ok") return HEALTH_LABEL[state]
  return CONNECTION_LABEL[camera.connection_status] ?? (camera.is_running ? "متصلة" : "متوقفة")
}

/**
 * Whether the camera is delivering frames right now.
 *
 * The zone-gate counter is a stored number, and a camera that is not delivering has measured
 * nothing: its count reads 0 for the same reason a switched-off camera does. Only while the
 * camera delivers may the screen call that 0 a measured zero.
 */
export function delivering(camera: Camera): boolean {
  if (!camera.is_running || camera.connection_status !== "running") return false
  // A worker holding a stream open but publishing no frame is blind, not measuring.
  const health = camera.health?.state
  return health !== "blind" && health !== "off"
}

export function badgeTone(camera: Camera, state: CameraHealthState | null): string {
  if (state === "blind" || camera.connection_status === "error") return "badge-danger"
  if (state === "degraded") return "badge-warning"
  if (state === "ok" && camera.is_running) return "badge-success"
  return ""
}
