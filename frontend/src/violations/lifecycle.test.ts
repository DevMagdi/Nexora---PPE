import { describe, expect, it } from "vitest"
import {
  isOverdue,
  zoneIsOutside,
  zoneText,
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

describe("where the detection happened", () => {
  it("names the zone the server recorded", () => {
    expect(zoneText(base)).toBe("خط التعبئة")
    expect(zoneIsOutside(base)).toBe(false)
  })

  it("says a row outside every zone as that, not as a blank cell", () => {
    const outside = { ...base, zone: null, outside_zones: true }
    expect(zoneText(outside)).toBe("خارج المناطق")
    expect(zoneIsOutside(outside)).toBe(true)
  })

  it("claims nothing when an older API says nothing", () => {
    const silent = { ...base, zone: null }
    expect(zoneText(silent)).toBe("")
    expect(zoneIsOutside(silent)).toBe(false)
  })
})

describe("who the row is waiting on", () => {
  it("names the owner, then the role, then says it is unassigned", () => {
    expect(ownerLabel({ ...base, owner_name: "أحمد" })).toBe("أحمد")
    expect(ownerLabel({ ...base, responsible_role_label: "مشرف الموقع" })).toBe("مشرف الموقع")
    expect(ownerLabel(base)).toBe("غير مُسند")
  })
})
