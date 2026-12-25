import { describe, expect, it } from "vitest"
import {
  isOverdue,
  levelOf,
  mayClose,
  overdueLabel,
  ownerLabel,
  statusLabel,
  statusOf,
  statusTone,
} from "./lifecycle"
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
}

describe("the state a row is in", () => {
  it("reads the server's status", () => {
    expect(statusOf({ ...base, status: "acknowledged" })).toBe("acknowledged")
    expect(statusLabel({ ...base, status: "acknowledged" })).toBe("مستلمة")
    expect(statusTone({ ...base, status: "closed" })).toBe("badge-success")
  })

  it("falls back to the two fields an older response always carried", () => {
    expect(statusOf(base)).toBe("open")
    expect(statusOf({ ...base, is_resolved: true, resolved_at: "2026-12-25T05:00:00Z" })).toBe(
      "closed",
    )
  })

  it("takes overdue from the server, not from this device's clock", () => {
    expect(isOverdue(base)).toBe(false)
    expect(isOverdue({ ...base, is_overdue: true, minutes_overdue: 45 })).toBe(true)
  })

  it("says how late in the units a supervisor would use", () => {
    expect(overdueLabel(12)).toBe("متأخرة 12 دقيقة")
    expect(overdueLabel(90)).toBe("متأخرة 1 ساعة")
    expect(overdueLabel(60 * 30)).toBe("متأخرة 1 يوم")
  })
})

describe("who the row is waiting on", () => {
  it("names the owner, then the role, then says it is unassigned", () => {
    expect(ownerLabel({ ...base, owner_name: "أحمد" })).toBe("أحمد")
    expect(ownerLabel({ ...base, responsible_role_label: "مشرف الموقع" })).toBe("مشرف الموقع")
    expect(ownerLabel(base)).toBe("غير مُسند")
  })

  it("offers the close action only to an account the row belongs to", () => {
    const escalated = { ...base, responsible_role: "hse_manager" }
    expect(mayClose(escalated, true, levelOf("site_supervisor"))).toBe(false)
    expect(mayClose(escalated, true, levelOf("hse_manager"))).toBe(true)
    expect(mayClose(escalated, false, levelOf("hse_manager"))).toBe(false)
    expect(mayClose({ ...base, status: "closed" }, true, levelOf("hse_manager"))).toBe(false)
    // A row from a backend without the lifecycle carries no owner role: the capability decides.
    expect(mayClose(base, true, levelOf("site_supervisor"))).toBe(true)
  })

  it("knows the seniority the server publishes", () => {
    expect(levelOf("platform_admin")).toBe(100)
    expect(levelOf("site_supervisor")).toBe(40)
    expect(levelOf("nonsense")).toBe(0)
    expect(levelOf(undefined)).toBe(0)
  })
})
