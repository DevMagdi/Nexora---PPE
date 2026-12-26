import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import AuditLogView from "./AuditLogView"
import { EMPTY_FILTERS, type AuditFilters } from "./filters"
import type { AuditChainVerdict, AuditLogEntry } from "@/types"

function entry(overrides: Partial<AuditLogEntry> = {}): AuditLogEntry {
  return {
    id: 12,
    actor_user_id: 1,
    action: "violation.closed",
    target_type: "violation",
    target_id: "4",
    ip_hash: "9f2",
    details: { camera_id: 1, reason: null },
    created_at: "2026-10-24T10:00:00",
    ...overrides,
  }
}

const verdict: AuditChainVerdict = {
  ok: true,
  first_bad_id: null,
  reason: "the trail is intact; checkpoint 3 anchors 25 row(s)",
  unsealed: 0,
  checkpoint: { id: 3, row_count: 25, at: "2026-10-24T11:00:00" },
  tail_anchored: true,
  checked_rows: 25,
  total_rows: 25,
  complete: true,
  computed_at: "2026-10-24T12:00:00",
  cached: false,
}

function render(
  entries: AuditLogEntry[],
  options: {
    filters?: AuditFilters
    verdict?: AuditChainVerdict | null
    verdictPending?: boolean
    verdictError?: unknown
    scope?: "site" | "installation" | null
    actorNames?: Record<number, string>
    hasMore?: boolean
  } = {},
) {
  return renderToStaticMarkup(
    <AuditLogView
      entries={entries}
      scope={options.scope === undefined ? "installation" : options.scope}
      note={null}
      filters={options.filters ?? EMPTY_FILTERS}
      onFilters={() => {}}
      actorNames={options.actorNames ?? {}}
      verdict={options.verdict === undefined ? verdict : options.verdict}
      verdictPending={options.verdictPending ?? false}
      verdictError={options.verdictError ?? null}
      onRetryVerdict={() => {}}
      loadingOlder={false}
      hasMore={options.hasMore ?? false}
      onLoadOlder={() => {}}
    />,
  )
}

/** React separates interpolated text with comment markers; the reader never sees them. */
function text(markup: string): string {
  return markup.replace(/<!-- -->/g, "").replace(/\s+/g, " ")
}

describe("the trail as a record", () => {
  it("shows the newest row first, with the actor, the action and the target", () => {
    const markup = text(
      render([entry({ id: 12 }), entry({ id: 11, action: "auth.login" })], {
        actorNames: { 1: "site.admin" },
      }),
    )
    expect(markup).toContain("site.admin")
    expect(markup).toContain("violation.closed")
    expect(markup).toContain("auth.login")
    expect(markup.indexOf("#12")).toBeLessThan(markup.indexOf("#11"))
  })

  it("names an actor by id when the account may not read the account list", () => {
    expect(text(render([entry({ actor_user_id: 7 })]))).toContain("#7")
  })

  it("says a row with no actor has none instead of showing a blank", () => {
    expect(text(render([entry({ actor_user_id: null, action: "auth.login_failed" })]))).toContain(
      "بلا فاعل معروف",
    )
  })

  it("shows the recorded details, not a shape the console invented", () => {
    expect(text(render([entry({ details: { reason: "locked" } })]))).toContain("reason=locked")
  })

  it("says which scope the account reads, from the server's answer", () => {
    expect(text(render([entry()], { scope: "site" }))).toContain("يقرأ سجل موقعه فقط")
    expect(text(render([entry()], { scope: "installation" }))).toContain("سجل التركيب كله")
    // No scope header means the screen claims nothing about it.
    expect(text(render([entry()], { scope: null }))).toContain("لم يصل مع الاستجابة")
  })

  it("does not read an empty trail as a quiet one", () => {
    expect(text(render([]))).toContain("لا توجد صفوف في السجل")
  })
})

describe("the filters", () => {
  it("narrow the loaded rows and say how many of how many", () => {
    const rows = [
      entry({ id: 3, action: "violation.closed" }),
      entry({ id: 2, action: "auth.login" }),
      entry({ id: 1, action: "auth.login_failed" }),
    ]
    const markup = text(render(rows, { filters: { ...EMPTY_FILTERS, action: "auth." } }))
    // Both auth rows match the substring; the closure does not.
    expect(markup).toContain('dir="ltr">auth.login')
    expect(markup).toContain('dir="ltr">auth.login_failed')
    // Every action name still appears in the datalist the input offers; the row must not.
    expect(markup).not.toContain('dir="ltr">violation.closed')
    expect(markup).toContain("المعروض: صفان · المحمّل: 3 صفوف")
  })

  it("say so when nothing matches, rather than looking like an empty trail", () => {
    const markup = text(render([entry()], { filters: { ...EMPTY_FILTERS, actor: "99" } }))
    expect(markup).toContain("لا صف يطابق التصفية")
    expect(markup).not.toContain("لا توجد صفوف في السجل")
  })

  it("offer the actors and actions the loaded rows hold", () => {
    const markup = render([
      entry({ id: 1, actor_user_id: 4, action: "violation.reopened" }),
      entry({ id: 2, actor_user_id: 1, action: "auth.login" }),
    ])
    expect(markup).toContain('value="4"')
    expect(markup).toContain('value="violation.reopened"')
  })
})

describe("the verifier's verdict", () => {
  it("shows the whole-trail answer as covering the whole trail", () => {
    const markup = text(render([entry()]))
    expect(markup).toContain("السلسلة سليمة")
    expect(markup).toContain("الحكم على السلسلة كاملة")
    expect(markup).toContain("الذيل مُثبَّت بمرساة #3")
  })

  it("does not let a bounded check pass for a whole-trail one", () => {
    const markup = text(
      render([entry()], {
        verdict: {
          ...verdict,
          checked_rows: 200,
          total_rows: 900,
          complete: false,
          reason: "the newest 200 of 900 rows verified",
        },
      }),
    )
    expect(markup).toContain("السلسلة سليمة")
    expect(markup).toContain("فُحص آخر 200 صفًا من 900")
    expect(markup).toContain("الحكم على الجزء المفحوص")
    expect(markup).not.toContain("الحكم على السلسلة كاملة")
  })

  it("says a broken chain is broken, and where", () => {
    const markup = text(
      render([entry()], {
        verdict: {
          ...verdict,
          ok: false,
          first_bad_id: 41,
          reason: "the contents do not match the seal",
        },
      }),
    )
    expect(markup).toContain("السلسلة مكسورة")
    expect(markup).toContain("the contents do not match the seal")
  })

  it("says plainly when there is no anchor at all", () => {
    const markup = text(
      render([entry()], {
        verdict: { ...verdict, checkpoint: null, tail_anchored: false },
      }),
    )
    expect(markup).toContain("لا توجد مرساة")
  })

  it("keeps the record visible when the verifier cannot answer", () => {
    const markup = text(
      render([entry()], {
        verdict: null,
        verdictError: new Error("boom"),
      }),
    )
    expect(markup).toContain("violation.closed")
    expect(markup).toContain("لا تملك حكمًا على سلامته الآن")
    expect(markup).toContain("إعادة الفحص")
  })

  it("says it is checking rather than showing an old answer as the current one", () => {
    expect(text(render([entry()], { verdict: null, verdictPending: true }))).toContain(
      "جارٍ فحص السلسلة",
    )
  })

  it("states the append-only guarantee the deployment enforces at startup", () => {
    expect(text(render([entry()]))).toContain("لا يملك تعديل أو حذف صفوف سجل التدقيق")
  })
})

describe("paging the trail", () => {
  it("offers older rows while the server has them", () => {
    expect(text(render([entry()], { hasMore: true }))).toContain("تحميل صفوف أقدم")
  })

  it("says when the account's trail has been read to its beginning", () => {
    expect(text(render([entry()], { hasMore: false }))).toContain("وصلت إلى بداية السجل")
  })
})
