// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import ZoneEditor from "./ZoneEditor"
import type { Camera } from "@/types"

vi.mock("@/lib/api", () => ({
  createCameraZone: vi.fn(),
  deleteCameraZone: vi.fn(),
  getCameraZones: vi.fn(async () => []),
  getMjpegStreamUrl: () => "/frames/1",
  setCameraZoneGateMode: vi.fn(),
  setCameraZoneMode: vi.fn(),
  updateCameraZone: vi.fn(),
}))

/** The console does not run vitest with globals, so Testing Library cannot register its own
 * cleanup: without this the second test's dialog opens behind the first one's, which Radix
 * marks aria-hidden, and every query fails on an empty accessibility tree. */
afterEach(cleanup)

function camera(): Camera {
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
  }
}

/** Open the editor and draw a triangle, so the save button is blocked by nothing but the window. */
function openWithAPolygon() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ZoneEditor camera={camera()} open onClose={() => {}} />
    </QueryClientProvider>,
  )
  const canvas = document.querySelector("canvas")
  if (!canvas) throw new Error("the editor drew no canvas")
  // jsdom reports a zero-sized box, so every click would land on a division by zero.
  canvas.getBoundingClientRect = () =>
    ({ left: 0, top: 0, right: 480, bottom: 480, width: 480, height: 480, x: 0, y: 0 }) as DOMRect
  for (const [x, y] of [
    [60, 60],
    [420, 60],
    [420, 420],
  ])
    fireEvent.click(canvas, { clientX: x, clientY: y })
}

function chooseRestrictedHours() {
  fireEvent.change(screen.getByLabelText("النوع"), { target: { value: "restricted" } })
  fireEvent.change(screen.getByLabelText("متى تكون المنطقة محظورة؟"), {
    target: { value: "hours" },
  })
}

function saveButton(): HTMLButtonElement {
  return screen.getByRole("button", { name: /حفظ المنطقة/ }) as HTMLButtonElement
}

describe("the zone form and the hours it is asked for", () => {
  it("ticks the seven days when hours are chosen, so the save is not refused for a missing day", () => {
    openWithAPolygon()
    chooseRestrictedHours()
    const days = screen.getAllByRole("checkbox") as HTMLInputElement[]
    expect(days).toHaveLength(7)
    expect(days.every((day) => day.checked)).toBe(true)
    expect(screen.queryByRole("alert")).toBeNull()
    expect(saveButton().disabled).toBe(false)
  })

  it("stops the save in the browser, with the reason, when no day is left ticked", () => {
    // The server answers this with a 422 whose sentence is in English, after the request and
    // with nothing saved. A rule the form can state is a rule it should not hand over.
    openWithAPolygon()
    chooseRestrictedHours()
    for (const day of screen.getAllByRole("checkbox")) fireEvent.click(day)
    expect(screen.getByRole("alert").textContent).toContain("اختر يومًا واحدًا على الأقل")
    expect(saveButton().disabled).toBe(true)
    // And it comes back as soon as the operator ticks one day again.
    fireEvent.click(screen.getAllByRole("checkbox")[0])
    expect(screen.queryByRole("alert")).toBeNull()
    expect(saveButton().disabled).toBe(false)
  })

  it("stops the save when the two times are the same minute", () => {
    openWithAPolygon()
    chooseRestrictedHours()
    fireEvent.change(screen.getByLabelText("من"), { target: { value: "03:00" } })
    fireEvent.change(screen.getByLabelText("إلى"), { target: { value: "03:00" } })
    expect(screen.getByRole("alert").textContent).toContain("نفس الدقيقة")
    expect(saveButton().disabled).toBe(true)
  })

  it("lets a night window through, because an end before the start runs past midnight", () => {
    // 22:00 to 06:00 is the shape a night shift needs. The form must not invent a rule the
    // server does not have, or the operator draws the zone as always-on instead.
    openWithAPolygon()
    chooseRestrictedHours()
    fireEvent.change(screen.getByLabelText("من"), { target: { value: "22:00" } })
    fireEvent.change(screen.getByLabelText("إلى"), { target: { value: "06:00" } })
    expect(screen.queryByRole("alert")).toBeNull()
    expect(saveButton().disabled).toBe(false)
  })
})
