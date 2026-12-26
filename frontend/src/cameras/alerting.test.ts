import { describe, expect, it } from "vitest"
import { camerasThatCannotAlert, cannotAlert } from "./alerting"
import type { Camera } from "@/types"

function camera(overrides: Partial<Camera> = {}): Camera {
  return {
    id: 1,
    name: "كاميرا",
    source_type: "rtsp",
    source_uri: "rtsp://10.0.0.4/stream",
    site_id: 1,
    enabled_classes: ["helmet"],
    is_active: true,
    created_at: "2026-12-24T10:00:00Z",
    is_running: true,
    connection_status: "running",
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
    health: null,
    zones_stale: false,
    ...overrides,
  }
}

describe("a camera that cannot alert", () => {
  it("is a silent camera with no zone drawn", () => {
    expect(cannotAlert(camera({ zone_missing: true }))).toBe(true)
  })

  it("is not a silent camera that has a zone", () => {
    // The gate has something to match, so the camera alerts inside it.
    expect(cannotAlert(camera({ zone_missing: false }))).toBe(false)
  })

  it("is not a whole-frame camera with no zone", () => {
    // The grandfathered behaviour: it alerts on the whole picture. Loud, but not blind.
    expect(cannotAlert(camera({ zone_mode: "whole_frame", zone_missing: true }))).toBe(false)
  })

  it("is not a camera whose zone gate is off", () => {
    // With the gate off the zones are not applied at all, so a silent mode is inert.
    expect(cannotAlert(camera({ zone_missing: true, zone_gate_mode: "off" }))).toBe(false)
  })

  it("is not a camera the API did not answer for", () => {
    // An older response leaves zone_missing out. "Not asked" is not "none drawn".
    expect(cannotAlert(camera())).toBe(false)
    expect(cannotAlert(camera({ zone_missing: undefined }))).toBe(false)
  })
})

describe("the cameras that cannot alert", () => {
  it("counts only the blind ones", () => {
    const list = camerasThatCannotAlert([
      camera({ id: 1, zone_missing: true }),
      camera({ id: 2, zone_mode: "whole_frame", zone_missing: true }),
      camera({ id: 3, zone_missing: false }),
      camera({ id: 4, zone_missing: true }),
    ])
    expect(list.map((item) => item.id)).toEqual([1, 4])
  })
})
