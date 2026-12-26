import { describe, expect, it } from "vitest"
import { camerasWithNoPpeAlert, cannotRaisePpeAlert } from "./alerting"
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

describe("a camera that raises no PPE alert", () => {
  it("is a silent camera with no work zone", () => {
    expect(cannotRaisePpeAlert(camera({ work_zone_missing: true, zone_missing: true }))).toBe(true)
  })

  it("is a silent camera whose only zones are not work zones", () => {
    // The gate derives silent from the configured mode whenever no work zone exists, so a camera
    // with a restricted or ignore polygon and nothing else drops every PPE detection too. This is
    // the operator who drew the hazard area on the gate camera and stopped.
    expect(cannotRaisePpeAlert(camera({ work_zone_missing: true, zone_missing: false }))).toBe(true)
  })

  it("is not a silent camera that has a work zone", () => {
    expect(cannotRaisePpeAlert(camera({ work_zone_missing: false, zone_missing: false }))).toBe(
      false,
    )
  })

  it("is not a whole-frame camera with no work zone", () => {
    // The grandfathered behaviour: it raises PPE alerts on the whole picture. Loud, not silent.
    expect(
      cannotRaisePpeAlert(
        camera({ zone_mode: "whole_frame", work_zone_missing: true, zone_missing: true }),
      ),
    ).toBe(false)
  })

  it("is not a camera whose zone gate is off", () => {
    // With the gate off the zones are not applied at all, so a silent mode is inert.
    expect(cannotRaisePpeAlert(camera({ work_zone_missing: true, zone_gate_mode: "off" }))).toBe(
      false,
    )
  })

  it("is not a camera the API did not answer for", () => {
    // An older response leaves work_zone_missing out. "Not asked" is not "none drawn", and the
    // old `zone_missing` answer does not stand in for it.
    expect(cannotRaisePpeAlert(camera())).toBe(false)
    expect(cannotRaisePpeAlert(camera({ zone_missing: true }))).toBe(false)
    expect(cannotRaisePpeAlert(camera({ work_zone_missing: undefined }))).toBe(false)
    // `null` is the server saying it did not load the zones for this response.
    expect(cannotRaisePpeAlert(camera({ work_zone_missing: null }))).toBe(false)
  })
})

describe("the cameras that raise no PPE alert", () => {
  it("counts only those, including the ones whose zones are not work zones", () => {
    const list = camerasWithNoPpeAlert([
      camera({ id: 1, work_zone_missing: true, zone_missing: true }),
      camera({ id: 2, zone_mode: "whole_frame", work_zone_missing: true }),
      camera({ id: 3, work_zone_missing: false }),
      camera({ id: 4, work_zone_missing: true, zone_missing: false }),
    ])
    expect(list.map((item) => item.id)).toEqual([1, 4])
  })
})
