import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import ZoneGateDrops from "./ZoneGateDrops"
import type { Camera } from "@/types"

/** A camera as the API sends it; only the fields this block reads matter here. */
function camera(overrides: Partial<Camera> = {}): Camera {
  return {
    id: 1,
    name: "كاميرا 2: بوابة خط التعبئة",
    source_type: "rtsp",
    source_uri: "rtsp://192.168.10.20/live",
    site_id: 1,
    enabled_classes: ["helmet", "vest"],
    is_active: true,
    created_at: "",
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

describe("the zone-gate counter on a camera card", () => {
  it("shows what the gate discarded in the last hour and the last day", () => {
    const html = renderToStaticMarkup(
      <ZoneGateDrops
        camera={camera({ zone_gate_dropped_last_hour: 3, zone_gate_dropped_last_day: 17 })}
      />,
    )
    // The heading is the console's own words for a detection, a zone and the gate counting one.
    expect(html).toContain("رصدات خارج منطقة العمل لم تُحتسب")
    expect(html).toContain("آخر ساعة")
    expect(html).toContain("آخر 24 ساعة")
    expect(html).toContain(">3<")
    expect(html).toContain(">17<")
  })

  it("prints a measured zero as 0, not as a blank and not as a dash", () => {
    const html = renderToStaticMarkup(
      <ZoneGateDrops
        camera={camera({ zone_gate_dropped_last_hour: 0, zone_gate_dropped_last_day: 0 })}
      />,
    )
    // Two figures, both a real zero.
    expect(html.match(/>0</g)).toHaveLength(2)
    expect(html).not.toContain("—")
    expect(html).not.toContain("متوقفة")
  })

  it("does not print a zero for a camera that is not reporting", () => {
    const html = renderToStaticMarkup(
      <ZoneGateDrops
        camera={camera({
          is_running: false,
          connection_status: "stopped",
          zone_gate_dropped_last_hour: 0,
          zone_gate_dropped_last_day: 0,
        })}
      />,
    )
    // A camera that has measured nothing says so, and never reads as a clean zone.
    expect(html).not.toContain(">0<")
    expect(html).toContain("متوقفة، لا أعداد لهذه الفترة.")
  })

  it("keeps the drops a camera recorded before its stream stopped, and names the state", () => {
    const html = renderToStaticMarkup(
      <ZoneGateDrops
        camera={camera({
          is_running: false,
          connection_status: "retrying",
          zone_gate_dropped_last_hour: 0,
          zone_gate_dropped_last_day: 40,
        })}
      />,
    )
    // The recorded day count is a fact and stays, with the state named beside it rather than
    // letting the numbers stand as a live measurement.
    expect(html).toContain(">40<")
    expect(html).toContain("تحتاج مراجعة. الأعداد المسجّلة من آخر بثّ.")
  })

  it("counts a blind camera as not reporting even while its worker holds the stream", () => {
    const html = renderToStaticMarkup(
      <ZoneGateDrops
        camera={camera({
          is_running: true,
          connection_status: "running",
          health: {
            state: "blind",
            reasons: ["لا إطارات"],
            frame_age_seconds: 900,
            last_frame_at: null,
            resolution: null,
            view_changed: false,
            clock_drift_seconds: null,
            clock_measured: false,
            clock_note: null,
          },
          zone_gate_dropped_last_hour: 0,
          zone_gate_dropped_last_day: 0,
        })}
      />,
    )
    expect(html).not.toContain(">0<")
    expect(html).toContain("لا تبث فيديو")
  })
})
