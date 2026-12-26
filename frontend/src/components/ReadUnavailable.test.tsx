import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import { ReadUnavailableCard } from "./ReadUnavailable"
import type { ReadFailure } from "@/lib/readFailure"

function render(failure: ReadFailure, extra?: string) {
  return renderToStaticMarkup(
    <ReadUnavailableCard
      failure={failure}
      subject="قائمة الكاميرات"
      retryScheduled
      retry={() => {}}
      extra={extra}
    />,
  )
}

describe("a failed read on a screen that keeps working", () => {
  it("names an unreadable table as the server's own problem, with the wait it asked for", () => {
    const markup = render({ kind: "unreadable", reason: "permission_denied", retryAfter: 5 })
    expect(markup).toContain("الخدمة لا تستطيع قراءة هذه البيانات الآن")
    expect(markup).toContain("قائمة الكاميرات")
    // The countdown is on screen: the reader sees a wait, not a hang.
    expect(markup).toContain("إعادة المحاولة تلقائيًا بعد")
    expect(markup).toContain(">5<")
    expect(markup).toContain("إعادة المحاولة الآن")
  })

  it("promises no wait when no retry is scheduled for the read", () => {
    // A cancelled retry - the query unobserved after the screen switched branches - leaves a
    // card that must not count down to an attempt that cannot come. The button is the offer.
    const markup = renderToStaticMarkup(
      <ReadUnavailableCard
        failure={{ kind: "unreadable", reason: "permission_denied", retryAfter: 5 }}
        subject="قائمة الكاميرات"
        retryScheduled={false}
        retry={() => {}}
      />,
    )
    expect(markup).not.toContain("إعادة المحاولة تلقائيًا بعد")
    expect(markup).toContain("إعادة المحاولة الآن")
    expect(markup).toContain("الخدمة لا تستطيع قراءة هذه البيانات الآن")
  })

  it("keeps the server's own sentence out of the Arabic paragraph", () => {
    const markup = render({
      kind: "unreadable",
      reason: "permission_denied",
      retryAfter: 5,
      detail: "the database role this API runs as lacks SELECT on cameras",
    })
    // The sentence survives: it is the honest evidence of what the server said.
    expect(markup).toContain("the database role this API runs as lacks SELECT on cameras")
    // But in its own left-to-right block, labelled, not inside the right-to-left paragraph.
    expect(markup).toContain('dir="ltr"')
    expect(markup).toContain("السبب التقني كما أرسله الخادم")
    const labelAt = markup.indexOf("السبب التقني كما أرسله الخادم")
    const detailAt = markup.indexOf("the database role")
    expect(detailAt).toBeGreaterThan(labelAt)
  })

  it("never schedules a retry for a refusal", () => {
    const markup = render({ kind: "refused" })
    expect(markup).toContain("صلاحيات حسابك لا تتيح قراءة هذه البيانات")
    expect(markup).not.toContain("إعادة المحاولة تلقائيًا بعد")
  })

  it("says what is disabled, so nobody hunts for a button that did nothing", () => {
    const markup = render({ kind: "offline" }, "إضافة كاميرا معطّلة حتى تعود القائمة.")
    expect(markup).toContain("تعذّر الوصول إلى الخادم")
    expect(markup).toContain("إضافة كاميرا معطّلة حتى تعود القائمة.")
  })

  it("prints the API's sentence only when it names this card's own read", () => {
    // The server blamed the cameras table; this card is the violations read. Repeating the
    // sentence here would send the reader to grant SELECT on the wrong table.
    const wrong = renderToStaticMarkup(
      <ReadUnavailableCard
        failure={{
          kind: "unreadable",
          reason: "permission_denied",
          retryAfter: 5,
          resource: "cameras",
          detail: "the database role this API runs as lacks SELECT on cameras",
        }}
        subject="سجل المخالفات"
        resource="violations"
        retry={() => {}}
      />,
    )
    expect(wrong).not.toContain("lacks SELECT on cameras")
    expect(wrong).not.toContain("السبب التقني كما أرسله الخادم")
  })

  it("gives two failing reads two different technical lines", () => {
    const one = renderToStaticMarkup(
      <ReadUnavailableCard
        failure={{
          kind: "unreadable",
          reason: "permission_denied",
          resource: "cameras",
          detail: "the database role this API runs as lacks SELECT on cameras",
        }}
        subject="قائمة الكاميرات"
        resource="cameras"
        retry={() => {}}
      />,
    )
    const two = renderToStaticMarkup(
      <ReadUnavailableCard
        failure={{
          kind: "unreadable",
          reason: "permission_denied",
          resource: "violations",
          detail: "the database role this API runs as lacks SELECT on violations",
        }}
        subject="سجل المخالفات"
        resource="violations"
        retry={() => {}}
      />,
    )
    expect(one).toContain("lacks SELECT on cameras")
    expect(two).toContain("lacks SELECT on violations")
    expect(one).not.toContain("lacks SELECT on violations")
  })

  it("prints nothing when the API did not say which read failed", () => {
    const markup = renderToStaticMarkup(
      <ReadUnavailableCard
        failure={{ kind: "unreadable", reason: "timeout", detail: "the request timed out" }}
        subject="سجل المخالفات"
        resource="violations"
        retry={() => {}}
      />,
    )
    expect(markup).not.toContain("the request timed out")
    expect(markup).toContain("سجل المخالفات")
  })
})
