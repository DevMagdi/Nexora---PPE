import { describe, expect, it } from "vitest"
import {
  EMPTY_FILTERS,
  actionsPresent,
  actorsPresent,
  dayOf,
  detailsSummary,
  filterEntries,
  filtersActive,
} from "./filters"
import type { AuditLogEntry } from "@/types"

function entry(overrides: Partial<AuditLogEntry> = {}): AuditLogEntry {
  return {
    id: 1,
    actor_user_id: 1,
    action: "auth.login",
    target_type: "user",
    target_id: "1",
    ip_hash: "abc",
    details: { session_id: 4 },
    // Local noon, so the day is the same in every timezone the console may run in.
    created_at: "2026-10-24T10:00:00",
    ...overrides,
  }
}

describe("the day a trail row falls on", () => {
  it("is the operator's own day, not UTC's", () => {
    // 23:30 local on the 24th is the 25th in UTC east of Greenwich; the filter means the day
    // the person reading it wrote on the paper log.
    const local = new Date(2026, 9, 24, 23, 30)
    expect(dayOf(local.toISOString())).toBe("2026-10-24")
  })

  it("reads the server's naive timestamp as UTC, not as this machine's local time", () => {
    // The API sends naive UTC. `new Date("2026-10-24T23:30:00")` reads that as local time, which
    // moves a row near midnight onto the neighbouring day and makes a filter for today miss it.
    const naive = "2026-10-24T23:30:00"
    const utc = new Date(`${naive}Z`)
    const pad = (value: number) => String(value).padStart(2, "0")
    const expected = `${utc.getFullYear()}-${pad(utc.getMonth() + 1)}-${pad(utc.getDate())}`
    expect(dayOf(naive)).toBe(expected)
    const asLocal = new Date(naive)
    if (asLocal.getDate() !== utc.getDate()) {
      // In a zone where the two readings differ, the old implementation would have been wrong.
      expect(dayOf(naive)).not.toBe(
        `${asLocal.getFullYear()}-${pad(asLocal.getMonth() + 1)}-${pad(asLocal.getDate())}`,
      )
    }
  })

  it("says nothing for an instant it cannot parse", () => {
    expect(dayOf("not a date")).toBe("")
  })
})

describe("filtering the loaded rows", () => {
  const rows = [
    entry({ id: 3, actor_user_id: 2, action: "violation.closed" }),
    entry({ id: 2, actor_user_id: 1, action: "violation.reopened" }),
    entry({ id: 1, actor_user_id: null, action: "auth.login_failed" }),
  ]

  it("narrows by actor, keeping the order it was given", () => {
    const filtered = filterEntries(rows, { ...EMPTY_FILTERS, actor: "1" })
    expect(filtered.map((row) => row.id)).toEqual([2])
  })

  it("matches the action as a substring, in any case", () => {
    expect(
      filterEntries(rows, { ...EMPTY_FILTERS, action: "VIOLATION." }).map((row) => row.id),
    ).toEqual([3, 2])
    expect(
      filterEntries(rows, { ...EMPTY_FILTERS, action: "reopen" }).map((row) => row.id),
    ).toEqual([2])
  })

  it("takes both ends of the day range as inclusive", () => {
    const day = (value: string) => ({ ...EMPTY_FILTERS, from: value, to: value })
    expect(filterEntries(rows, day("2026-10-24")).map((row) => row.id)).toEqual([3, 2, 1])
    expect(filterEntries(rows, day("2026-10-25"))).toEqual([])
  })

  it("combines the three filters instead of letting the last one win", () => {
    const filtered = filterEntries(rows, {
      actor: "1",
      action: "violation.",
      from: "2026-10-24",
      to: "2026-10-24",
    })
    expect(filtered.map((row) => row.id)).toEqual([2])
  })

  it("returns everything for an empty filter", () => {
    expect(filterEntries(rows, EMPTY_FILTERS)).toHaveLength(3)
    expect(filtersActive(EMPTY_FILTERS)).toBe(false)
    expect(filtersActive({ ...EMPTY_FILTERS, action: " " })).toBe(false)
    expect(filtersActive({ ...EMPTY_FILTERS, from: "2026-10-24" })).toBe(true)
  })
})

describe("what the filters can be set to", () => {
  it("offers the actors and actions the loaded rows actually hold", () => {
    const rows = [
      entry({ id: 1, actor_user_id: 4, action: "violation.closed" }),
      entry({ id: 2, actor_user_id: 2, action: "auth.login" }),
      entry({ id: 3, actor_user_id: 4, action: "auth.login" }),
      entry({ id: 4, actor_user_id: null, action: "auth.login_failed" }),
    ]
    expect(actorsPresent(rows)).toEqual([2, 4, null])
    expect(actionsPresent(rows)).toEqual(["auth.login", "auth.login_failed", "violation.closed"])
  })
})

describe("the recorded details on one line", () => {
  it("keeps the pairs and serialises a nested value instead of [object Object]", () => {
    expect(detailsSummary({ reason: "locked", session_id: 4 })).toBe("reason=locked · session_id=4")
    expect(detailsSummary({ before: { status: "closed" } })).toBe('before={"status":"closed"}')
  })

  it("cuts a long line rather than pushing the row open", () => {
    const long = detailsSummary({ note: "ا".repeat(400) }, 40)
    expect(long.length).toBe(40)
    expect(long.endsWith("…")).toBe(true)
  })

  it("says nothing for no details", () => {
    expect(detailsSummary({})).toBe("")
  })
})
