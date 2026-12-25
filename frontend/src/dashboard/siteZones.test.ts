import { describe, expect, it } from "vitest"
import { noZonesSentence, siteZoneNames } from "./siteZones"
import type { Camera, CameraZone } from "@/types"

function camera(id: number, siteId: number | null): Camera {
  return {
    id,
    name: `كاميرا ${id}`,
    source_type: "rtsp",
    source_uri: "rtsp://10.0.0.1/s",
    site_id: siteId,
    enabled_classes: ["helmet"],
    is_active: true,
    created_at: "2026-12-24T10:00:00Z",
    is_running: false,
    connection_status: "stopped",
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
  }
}

function zone(name: string): CameraZone {
  return {
    id: 1,
    camera_id: 1,
    name,
    kind: "work",
    polygon: [],
    is_enabled: true,
    window: null,
    vest_colour: null,
    vest_tolerance_degrees: null,
  }
}

describe("the zone names a site really has", () => {
  it("reads them from the site's cameras and repeats none", () => {
    const cameras = [camera(1, 1), camera(2, 1), camera(3, 2)]
    const zones = {
      1: [zone("خط التعبئة"), zone("الممر")],
      2: [zone("خط التعبئة")],
      3: [zone("ساحة")],
    }
    const found = siteZoneNames(cameras, zones, 1)
    expect(found.names).toEqual(["خط التعبئة", "الممر"])
    expect(found.answered).toBe(2)
    expect(found.drawn).toBe(true)
  })

  it("is empty, and says so, when no camera on the site has a zone", () => {
    const found = siteZoneNames([camera(1, 1)], { 1: [] }, 1)
    expect(found.names).toEqual([])
    expect(found.drawn).toBe(false)
  })

  it("does not report zones from another site's cameras", () => {
    const found = siteZoneNames([camera(3, 2)], { 3: [zone("ساحة")] }, 1)
    expect(found.drawn).toBe(false)
  })

  it("names who draws the zones when the site has none", () => {
    const mine = noZonesSentence("مصنع أ", true)
    expect(mine).toContain("لم تُرسم أي منطقة")
    expect(mine).toContain("إدارة الكاميرات")
    // An account that cannot draw them is told who can, not left with an empty control.
    const theirs = noZonesSentence("مصنع أ", false)
    expect(theirs).toContain("صلاحية إدارة المناطق")
  })
})
