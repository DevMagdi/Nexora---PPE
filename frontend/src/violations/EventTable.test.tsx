import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import EventTable from "./EventTable"
import type { Violation } from "@/types"

const base: Violation = {
  id: 7,
  camera_id: 1,
  violation_type: "NO-Hardhat",
  zone: "خط التعبئة",
  confidence: 0.91,
  timestamp: "2026-12-25T04:00:00Z",
  resolved_at: null,
  is_resolved: false,
  frame_path: "camera_1/evidence.jpg",
  frame_url: "/frames/camera_1/evidence.jpg",
  status: "open",
  severity: "high",
  responsible_role: "site_supervisor",
  responsible_role_label: "مشرف الموقع",
  // The server's per-viewer answer. This fixture's account may close and reopen the row.
  closeable: true,
}

function render(item: Violation, canOperate = true) {
  return renderToStaticMarkup(
    <EventTable
      items={[item]}
      cameras={[]}
      canOperate={canOperate}
      onAcknowledge={() => {}}
      onClose={() => {}}
      onReopen={() => {}}
      onEvidence={() => {}}
    />,
  )
}

/**
 * The defect this file exists for: the server refuses a second closure with 409 and tells the
 * operator to reopen the violation first, and the console offered no control that did it. A
 * closed row showed the evidence button and nothing else, so the product sent people to a door
 * with no handle.
 */
describe("what a closed row offers", () => {
  const closed: Violation = {
    ...base,
    status: "closed",
    is_resolved: true,
    resolved_at: "2026-12-25T05:00:00Z",
    closed_by: 3,
    closed_by_name: "مشرف الوردية",
    action_taken: "أُوقف العامل وأُحضرت خوذة بديلة",
  }

  it("offers the reopen the server tells the operator to use", () => {
    const markup = render(closed)
    expect(markup).toContain("إعادة فتح")
    expect(markup).toContain("إعادة فتح الحدث 7")
  })

  it("does not offer a second closure the API would refuse", () => {
    const markup = render(closed)
    expect(markup).not.toContain(">إغلاق<")
  })

  it("keeps the evidence reachable", () => {
    expect(render(closed)).toContain("عرض دليل الحدث 7")
  })

  it("offers nothing that changes state when the server says this account may not", () => {
    // `closeable` is the server's answer, computed per viewer by the same rule the routes
    // enforce. A row it refuses gets no control, whatever the local role name says.
    const markup = render({ ...closed, closeable: false })
    expect(markup).not.toContain("إعادة فتح")
    expect(markup).not.toContain(">إغلاق<")
    expect(markup).toContain("عرض دليل الحدث 7")
  })
})

describe("what an open row offers", () => {
  it("closes, and does not pretend the row can be reopened", () => {
    const markup = render(base)
    expect(markup).toContain(">إغلاق<")
    expect(markup).not.toContain("إعادة فتح")
  })

  it("acknowledges only while nobody has taken it", () => {
    expect(render(base)).toContain("استلام")
    const acknowledged = render({
      ...base,
      status: "acknowledged",
      acknowledged_at: base.timestamp,
    })
    expect(acknowledged).not.toContain(">استلام<")
    expect(acknowledged).toContain(">إغلاق<")
  })
})

describe("a row that has been round once", () => {
  it("says who sent it back, when, and why", () => {
    const reopened: Violation = {
      ...base,
      reopened_at: "2026-12-25T06:30:00Z",
      reopened_by: 3,
      reopened_by_name: "مشرف الوردية",
      reopen_reason: "الإجراء المكتوب لا يطابق ما تحقق منه المشرف",
    }
    const markup = render(reopened)
    expect(markup).toContain("أُعيد فتحه بواسطة مشرف الوردية")
    expect(markup).toContain("سبب إعادة الفتح: الإجراء المكتوب لا يطابق ما تحقق منه المشرف")
    // It is open again, so it offers the close, not a second reopen.
    expect(markup).toContain(">إغلاق<")
    expect(markup).not.toContain("إعادة فتح")
  })

  it("falls back to the actor's id when the server sent no name", () => {
    const markup = render({
      ...base,
      reopened_at: "2026-12-25T06:30:00Z",
      reopened_by: 9,
    })
    expect(markup).toContain("أُعيد فتحه بواسطة #9")
  })

  it("claims nothing when the server did not say it was reopened", () => {
    const markup = render(base)
    expect(markup).not.toContain("أُعيد فتحه")
    expect(markup).not.toContain("سبب إعادة الفتح")
  })
})
