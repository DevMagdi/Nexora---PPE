import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import { ReadUnavailableCard } from "./ReadUnavailable"
import type { ReadFailure } from "@/lib/readFailure"

function render(failure: ReadFailure, extra?: string) {
  return renderToStaticMarkup(
    <ReadUnavailableCard
      failure={failure}
      subject="قائمة الكاميرات"
      resource="cameras"
      retryInFlight={false}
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
    expect(markup).toContain("إعادة المحاولة الآن")
  })

  it("never prints a countdown it cannot keep", () => {
    // The card holds no timer. The retry belongs to the read (one attempt, on the API's
    // Retry-After); the card offers the button and says what happened, nothing more. A clock here
    // could count down to an attempt that never comes, which is the loop this screen was fixed
    // for - see lib/retryEngine.test.ts for the retry itself.
    const markup = render({ kind: "unreadable", reason: "permission_denied", retryAfter: 5 })
    expect(markup).not.toContain("إعادة المحاولة تلقائيًا بعد")
    expect(markup).toContain("إعادة المحاولة الآن")
  })

  it("shows an operator no sentence in a language they do not read", () => {
    const markup = render({
      kind: "unreadable",
      reason: "permission_denied",
      retryAfter: 5,
      resource: "cameras",
      detail: "دور قاعدة البيانات لا يقرأ جدول الكاميرات",
    })
    // Seen on screen in the E2E pass: with the grant revoked, the camera card printed the API's
    // English detail under «السبب التقني كما أرسله الخادم» in the middle of an all-Arabic
    // console, while the same state on the overview said nothing. The card's own Arabic sentence
    // for the state is what the operator reads; the raw text stays on ReadFailure for the log.
    expect(markup).toContain("الخدمة لا تستطيع قراءة هذه البيانات الآن")
    expect(markup).toContain("لا يقرأ قائمة الكاميرات")
    const visible = markup.replace(/<[^>]*>/g, " ")
    expect(visible).not.toMatch(/[A-Za-z]/)
    expect(visible).not.toContain("the database role")
  })

  it("still shows the server's sentence when it is already in Arabic", () => {
    // The rule is the operator's language, not a blanket refusal to repeat what the server said:
    // a deployment that answers in Arabic is shown as it answered.
    const markup = render({
      kind: "unreadable",
      reason: "permission_denied",
      retryAfter: 5,
      resource: "cameras",
      detail: "دور قاعدة البيانات لا يقرأ جدول الكاميرات",
    })
    expect(markup).toContain("دور قاعدة البيانات لا يقرأ جدول الكاميرات")
    expect(markup).toContain("السبب التقني كما أرسله الخادم")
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
          detail: "دور قاعدة البيانات لا يقرأ جدول الكاميرات",
        }}
        subject="سجل المخالفات"
        resource="violations"
        retryInFlight={false}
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
          detail: "دور قاعدة البيانات لا يقرأ جدول الكاميرات",
        }}
        subject="قائمة الكاميرات"
        resource="cameras"
        retryInFlight={false}
        retry={() => {}}
      />,
    )
    const two = renderToStaticMarkup(
      <ReadUnavailableCard
        failure={{
          kind: "unreadable",
          reason: "permission_denied",
          resource: "violations",
          detail: "دور قاعدة البيانات لا يقرأ جدول المخالفات",
        }}
        subject="سجل المخالفات"
        resource="violations"
        retryInFlight={false}
        retry={() => {}}
      />,
    )
    // Attribution still decides which sentence appears, even though the rule about language
    // now hides the API's English ones: each card shows what the server said about its own
    // read, and never the other one's.
    expect(one).toContain("جدول الكاميرات")
    expect(two).toContain("جدول المخالفات")
    expect(one).not.toContain("جدول المخالفات")
  })

  it("prints nothing when the API did not say which read failed", () => {
    const markup = renderToStaticMarkup(
      <ReadUnavailableCard
        failure={{ kind: "unreadable", reason: "timeout", detail: "the request timed out" }}
        subject="سجل المخالفات"
        resource="violations"
        retryInFlight={false}
        retry={() => {}}
      />,
    )
    expect(markup).not.toContain("the request timed out")
    expect(markup).toContain("سجل المخالفات")
  })
})
