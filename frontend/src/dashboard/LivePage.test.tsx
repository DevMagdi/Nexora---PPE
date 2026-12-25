import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import LivePage from "./LivePage"
import type { DetectionGate } from "@/lib/detection"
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

function render(detection: DetectionGate, cam: Camera = camera()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <LivePage
        cameras={[cam]}
        sites={[{ id: 1, name: "مصنع أ", kind: "factory", location: "العبور", created_at: "" }]}
        selectedId={cam.id}
        onSelect={() => {}}
        canOperate
        refresh={async () => {}}
        detection={detection}
        onRetryDetection={() => {}}
      />
    </QueryClientProvider>,
  )
}

describe("live monitoring when this deployment cannot detect", () => {
  it("does not offer a source start that cannot load a detector", () => {
    const markup = render({ state: "off", reason: "no runtime" })
    expect(markup).toContain("الرصد غير مُفعَّل")
    expect(markup).toContain("لن يبدأ أي بث")
    // The control is still there, visibly off - not hidden, and not a button that fails.
    expect(markup).toContain("بدء البث")
    expect(markup).toContain("تشغيل المصدر")
  })

  it("offers the start when the deployment can detect", () => {
    const markup = render({ state: "on" })
    expect(markup).not.toContain("الرصد غير مُفعَّل")
    expect(markup).toContain("بدء البث")
  })

  it("still lets a running source be stopped", () => {
    // Stopping is not detection work: a source already running is stopped whatever the state.
    const markup = render({ state: "off", reason: "no runtime" }, camera({ is_running: true }))
    expect(markup).toContain("إيقاف البث")
    expect(markup).not.toContain("لن يبدأ أي بث")
  })
})
