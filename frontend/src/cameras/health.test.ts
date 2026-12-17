import { describe, expect, it } from "vitest"
import { badgeState } from "./health"
import type { Camera, CameraHealthState } from "@/types"

function camera(health: CameraHealthState | null, connection: Camera["connection_status"]): Camera {
  return {
    id: 1,
    name: "CAM-001",
    source_type: "rtsp",
    source_uri: "rtsp://192.168.10.20/live",
    site_id: 1,
    enabled_classes: [],
    is_active: true,
    created_at: "",
    is_running: connection === "running",
    connection_status: connection,
    last_error: null,
    device_index: null,
    port: null,
    auth_mode: "basic",
    onvif_device_uri: null,
    zone_mode: "silent",
    zone_gate_mode: "anchored",
    dvr_vendor: null,
    dvr_channel: null,
    dvr_stream: null,
    zones_stale: false,
    health:
      health === null
        ? null
        : {
            state: health,
            reasons: [],
            frame_age_seconds: 1,
            last_frame_at: null,
            resolution: null,
            view_changed: false,
            clock_drift_seconds: null,
            clock_measured: false,
            clock_note: null,
          },
  }
}

describe("the camera badge takes the worse of the two states", () => {
  it("never says ok while the API is retrying the stream", () => {
    expect(badgeState(camera("ok", "retrying"))).toBe("degraded")
  })

  it("never says ok when the health snapshot says the camera is blind", () => {
    // The reverse direction: a health state that says blind must not be talked over by a
    // connection row that still looks fine.
    expect(badgeState(camera("blind", "running"))).toBe("blind")
  })

  it("keeps the worse of a degraded health and a healthy connection", () => {
    expect(badgeState(camera("degraded", "running"))).toBe("degraded")
  })

  it("is ok only when both sources agree the camera is fine", () => {
    expect(badgeState(camera("ok", "running"))).toBe("ok")
  })

  it("treats a camera stopped on purpose as stopped, not as a fault", () => {
    expect(badgeState(camera("off", "stopped"))).toBe("off")
  })

  it("falls back to the connection label when there is no health snapshot yet", () => {
    expect(badgeState(camera(null, "starting"))).toBeNull()
    expect(badgeState(camera(null, "retrying"))).toBe("degraded")
  })
})
