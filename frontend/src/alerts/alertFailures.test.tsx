import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import { AlertFailureNotice } from "./AlertFailuresPanel"
import type { AlertFailureSummary } from "@/types"

function summary(overrides: Partial<AlertFailureSummary> = {}): AlertFailureSummary {
  return {
    can_deliver: true,
    configured_channels: ["telegram"],
    delivery_message: null,
    delivery_summary: "التنبيهات تصل عبر قناة واحدة: تلجرام.",
    unattributed_count: 0,
    last_7_days: 0,
    previous_7_days: 0,
    recent: [],
    by_handler: {},
    zone_gate: [],
    ...overrides,
  }
}

describe("the alert-failure panel and the zone gate", () => {
  it("names the camera and both counts the gate discarded", () => {
    const html = renderToStaticMarkup(
      <AlertFailureNotice
        summary={summary({
          last_7_days: 3,
          previous_7_days: 1,
          recent: [
            {
              id: 91,
              handler_type: "telegram",
              channel: "تلجرام",
              code: "chat_not_found",
              detail: "chat not found",
              sent_at: "2026-12-17T05:40:00",
              violation_id: 1042,
              camera: "كاميرا 2: بوابة خط التعبئة",
            },
          ],
          zone_gate: [
            { camera: "كاميرا 2: بوابة خط التعبئة", last_hour: 3, last_day: 17 },
            { camera: "كاميرا 4: ساحة التحميل", last_hour: 0, last_day: 40 },
          ],
        })}
      />,
    )
    expect(html).toContain("رصدات خارج منطقة العمل لم تُحتسب")
    // The camera that dropped something is named, next to its own two numbers.
    expect(html).toContain("كاميرا 2: بوابة خط التعبئة")
    expect(html).toContain("كاميرا 4: ساحة التحميل")
    expect(html).toContain(">3<")
    expect(html).toContain(">17<")
    expect(html).toContain(">40<")
    // The hour the gate dropped nothing is a real zero on this camera, and prints as one.
    expect(html).toContain(">0<")
  })

  it("shows the gate rows on a site whose alert channels all work", () => {
    // No delivery failure at all: without the gate rows the panel would hide, and the reason
    // nothing was raised is exactly what the operator is looking for.
    const html = renderToStaticMarkup(
      <AlertFailureNotice
        summary={summary({
          zone_gate: [{ camera: "كاميرا 1: صالة الإنتاج", last_hour: 2, last_day: 9 }],
        })}
      />,
    )
    expect(html).toContain("رصدات خارج منطقة العمل لم تُحتسب")
    expect(html).toContain("كاميرا 1: صالة الإنتاج")
    expect(html).toContain(">9<")
    // Nothing was lost on a channel, so the panel does not claim anything was.
    expect(html).not.toContain("لم يُرسل في آخر 7 أيام")
  })

  it("renders nothing when nothing failed and the gate discarded nothing", () => {
    expect(renderToStaticMarkup(<AlertFailureNotice summary={summary()} />)).toBe("")
  })
})
