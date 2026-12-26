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

describe("alerts the repeat rules held back", () => {
  it("counts them, names the camera and says the violation is not resolved by the silence", () => {
    const html = renderToStaticMarkup(
      <AlertFailureNotice
        summary={summary({
          suppressed: [{ camera: "كاميرا خط التعبئة", last_hour: 177, last_day: 177 }],
          suppressed_by_reason: { cooldown: 12, rearm: 177 },
        })}
      />,
    )
    expect(html).toContain("177 تنبيهًا محتجزًا لم يُرسل")
    expect(html).toContain("كاميرا خط التعبئة")
    // The supervisor has to understand that the incident was not resolved by the quiet, and
    // that the repeats above are not violations of their own: only the incident is in the log.
    expect(html).toContain("صفحة هادئة هنا لا تعني أنها انتهت")
    expect(html).toContain("الحادثة مسجّلة في السجل مرة واحدة")
    expect(html).toContain("هذه التكرارات ليست مخالفات جديدة")
    expect(html).not.toContain("المخالفة مسجّلة في السجل")
    // Counted by the rule that held them, in Arabic rather than the handler's key.
    expect(html).toContain("التهدئة")
    expect(html).toContain("إعادة التسليح")
    expect(html).not.toContain("cooldown")
    expect(html).not.toContain("rearm")
  })

  it("says one and two the way the console counts them", () => {
    const one = renderToStaticMarkup(
      <AlertFailureNotice
        summary={summary({ suppressed: [{ camera: "أ", last_hour: 1, last_day: 1 }] })}
      />,
    )
    expect(one).toContain("تنبيه واحد محتجز لم يُرسل")
    const two = renderToStaticMarkup(
      <AlertFailureNotice
        summary={summary({ suppressed: [{ camera: "أ", last_hour: 2, last_day: 2 }] })}
      />,
    )
    expect(two).toContain("تنبيهان محتجزان لم يُرسلا")
  })

  it("keeps them on screen when no channel is configured at all", () => {
    // The loudest state is also the one where a held-back alert is read as a calm one: the
    // counts stay under the notice instead of disappearing with it.
    const html = renderToStaticMarkup(
      <AlertFailureNotice
        summary={summary({
          can_deliver: false,
          configured_channels: [],
          delivery_message: "لا توجد قناة تنبيه مضبوطة.",
          suppressed: [{ camera: "كاميرا خط التعبئة", last_hour: 40, last_day: 177 }],
        })}
      />,
    )
    expect(html).toContain("التنبيهات لا تصل إلى أي شخص")
    expect(html).toContain("177 تنبيهًا محتجزًا لم يُرسل")
    expect(html).toContain("كاميرا خط التعبئة")
  })
})
