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
  it("tells a whole-frame camera the truth: it alerts on everything and names no zone", () => {
    // It drops nothing, so "recorded outside every zone" would be false, and a red configuration
    // error would send someone hunting for a fault that is a deliberate setting.
    const markup = render(camera({ zone_mode: "whole_frame", zone_missing: true }))
    expect(markup).toContain("الكاميرا بلا منطقة عمل، وتُنبّه على الإطار كله")
    expect(markup).toContain("لا يحمل أي تنبيه اسم منطقة")
    expect(markup).not.toContain("خطأ إعداد")
    // The way to fix it is on the card, for the account that may draw zones.
    expect(markup).toContain("رسم المناطق")
  })

  it("says a camera whose gate is off is not applying its zones", () => {
    const markup = render(
      camera({ zone_mode: "silent", zone_gate_mode: "off", zone_missing: true }),
    )
    expect(markup).toContain("مناطق هذه الكاميرا لا تُطبَّق")
    expect(markup).toContain("وضع بوابة المناطق مغلق")
    // Not the PPE flag: with the gate off a silent mode is inert and the camera does alert.
    expect(markup).not.toContain("لا تنبيه لمعدات الوقاية")
  })

  it("says who can fix it when this account cannot", () => {
    const markup = render(camera({ zone_mode: "whole_frame", zone_missing: true }), false)
    expect(markup).toContain("صلاحية إدارة المناطق")
  })

  it("stays quiet when the server did not say the camera has none", () => {
    const markup = render(camera())
    expect(markup).not.toContain("خطأ إعداد: الكاميرا بلا مناطق")
  })
})

describe("a camera that cannot alert", () => {
  it("says no PPE alert will come from it until a work zone is drawn", () => {
    const markup = render(camera({ zone_missing: true, work_zone_missing: true }))
    expect(markup).toContain("لا تنبيه لمعدات الوقاية من هذه الكاميرا")
    expect(markup).toContain("لن يُرسل أي تنبيه لمعدات الوقاية")
    // The way to fix it is on the card, for the account that may draw zones.
    expect(markup).toContain("رسم المناطق")
    // And it is visible on the thumbnail, where a grid of cameras is scanned.
    expect(markup).toContain("لا تنبيه للوقاية")
  })

  it("does not claim a whole-frame camera with no zone is blind", () => {
    // It alerts on the whole picture: loud, and a different problem from being silent.
    const markup = render(
      camera({ zone_mode: "whole_frame", zone_missing: true, work_zone_missing: true }),
    )
    expect(markup).not.toContain("لا تنبيه لمعدات الوقاية")
    // What is true instead: no work zone, alerts on the whole picture, no zone named.
    expect(markup).toContain("الكاميرا بلا منطقة عمل، وتُنبّه على الإطار كله")
  })

  it("does not flag a camera whose only zones are not work zones as if it had none", () => {
    // The sentence has to fit the state: the zones are there, the work zone is not.
    const markup = render(camera({ zone_missing: false, work_zone_missing: true }))
    expect(markup).toContain("المناطق المرسومة عليها ليست مناطق عمل")
    expect(markup).toContain("تنبيهات الدخول إلى المناطق المحظورة تعمل")
    expect(markup).not.toContain("ولا توجد منطقة مرسومة عليها")
  })

  it("says who can fix it when this account cannot draw zones", () => {
    const markup = render(camera({ zone_missing: true, work_zone_missing: true }), false)
    expect(markup).toContain("صلاحية إدارة المناطق")
  })
})

describe("the count of cameras that cannot alert", () => {
  it("is at the top of the screen, with the cameras named", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const markup = renderToStaticMarkup(
      <QueryClientProvider client={client}>
        <CamerasPage
          cameras={[
            camera({ id: 1, name: "كاميرا البوابة", zone_missing: true, work_zone_missing: true }),
            camera({ id: 2, name: "كاميرا الساحة", zone_missing: false, work_zone_missing: true }),
            camera({ id: 3, name: "كاميرا خط التعبئة", work_zone_missing: false }),
          ]}
          sites={[]}
          canOperate
          canManageZones
          onLive={() => {}}
          refresh={async () => {}}
          notify={() => {}}
        />
      </QueryClientProvider>,
    )
    // Two cameras, counted with the dual verb, named, and each with its way to fix it.
    expect(markup).toContain("كاميرتان لا تُنبّهان على معدات الوقاية")
    expect(markup).toContain("كاميرا البوابة")
    expect(markup).toContain("كاميرا الساحة")
  })

  it("is absent when every camera has what it needs to alert", () => {
    const markup = render(camera({ zone_missing: false, work_zone_missing: false }))
    expect(markup).not.toContain("لا تُنبّه على معدات الوقاية")
  })
})

describe("the cameras screen when the list cannot be read", () => {
  function renderUnavailable() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return renderToStaticMarkup(
      <QueryClientProvider client={client}>
        <CamerasPage
          cameras={[]}
          sites={[{ id: 1, name: "مصنع أ", kind: "factory", location: "العبور", created_at: "" }]}
          canOperate
          canManageZones
          unavailable={{ kind: "unreadable", reason: "permission_denied", retryAfter: 5 }}
          retryUnavailable={() => {}}
          onLive={() => {}}
          refresh={async () => {}}
          notify={() => {}}
        />
      </QueryClientProvider>,
    )
  }

  it("keeps the page and names the cause instead of a full-page error", () => {
    const markup = renderUnavailable()
    expect(markup).toContain("الخدمة لا تستطيع قراءة هذه البيانات الآن")
    expect(markup).toContain("قائمة الكاميرات")
    // The page passes no scheduled retry to the card, so it shows the button and no clock.
    expect(markup).not.toContain("إعادة المحاولة تلقائيًا بعد")
    expect(markup).toContain("إعادة المحاولة الآن")
  })

  it("does not pretend the site has no cameras", () => {
    const markup = renderUnavailable()
    // The empty state would say "start with your first source", which is a lie about a list
    // nobody could read.
    expect(markup).not.toContain("ابدأ بأول مصدر للمراقبة")
    expect(markup).toContain("القائمة غير متاحة")
  })

  it("takes away the actions that need the list, and says so", () => {
    const markup = renderUnavailable()
    expect(markup).not.toContain("إضافة كاميرا")
    expect(markup).toContain("تحتاج القائمة، فهي معطّلة حتى تعود")
  })
})
