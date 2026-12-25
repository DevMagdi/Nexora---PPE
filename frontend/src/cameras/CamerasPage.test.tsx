import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import CamerasPage from "./CamerasPage"
import type { Camera } from "@/types"

function camera(overrides: Partial<Camera> = {}): Camera {
  return {
    id: 4,
    name: "خط التعبئة",
    source_type: "rtsp",
    source_uri: "rtsp://10.0.0.4/stream",
    site_id: 1,
    enabled_classes: ["helmet", "vest"],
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
    ...overrides,
  }
}

function render(cam: Camera, canManageZones = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <CamerasPage
        cameras={[cam]}
        sites={[{ id: 1, name: "مصنع أ", kind: "factory", location: "العبور", created_at: "" }]}
        canOperate
        canManageZones={canManageZones}
        onLive={() => {}}
        refresh={async () => {}}
        notify={() => {}}
      />
    </QueryClientProvider>,
  )
}

describe("a camera with no zones", () => {
  it("is a configuration error on the camera, not a quiet camera", () => {
    const markup = render(camera({ zone_missing: true }))
    expect(markup).toContain("خطأ إعداد: الكاميرا بلا مناطق")
    expect(markup).toContain("خارج")
    // The way to fix it is on the card, for the account that may draw zones.
    expect(markup).toContain("رسم المناطق")
  })

  it("says who can fix it when this account cannot", () => {
    const markup = render(camera({ zone_missing: true }), false)
    expect(markup).toContain("صلاحية إدارة المناطق")
  })

  it("stays quiet when the server did not say the camera has none", () => {
    const markup = render(camera())
    expect(markup).not.toContain("خطأ إعداد: الكاميرا بلا مناطق")
  })
})
