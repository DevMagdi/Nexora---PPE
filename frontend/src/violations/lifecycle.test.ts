import { describe, expect, it } from "vitest"
import {
  isOverdue,
  mayClose,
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

/**
 * The ranks the API publishes, read from its own catalogue fixture. The console holds no level
 * table any more: it ranks a role only with the number the server sent.
 */
const LEVELS: Record<string, number> = {
  platform_admin: 100,
  site_admin: 70,
  hse_manager: 60,
  auditor: 55,
  hse_officer: 50,
  site_supervisor: 40,
  viewer: 20,
}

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

  it("offers the close action only to an account the row belongs to", () => {
    const escalated = { ...base, responsible_role: "hse_manager" }
    expect(mayClose(escalated, true, LEVELS.site_supervisor, LEVELS)).toBe(false)
    expect(mayClose(escalated, true, LEVELS.hse_manager, LEVELS)).toBe(true)
    expect(mayClose(escalated, false, LEVELS.hse_manager, LEVELS)).toBe(false)
    expect(mayClose({ ...base, status: "closed" }, true, LEVELS.hse_manager, LEVELS)).toBe(false)
    // A row from a backend without the lifecycle carries no owner role: the capability decides.
    expect(mayClose(base, true, LEVELS.site_supervisor, LEVELS)).toBe(true)
  })

  it("does not rank a role the server did not rank", () => {
    // No catalogue yet: the rank is unknown, so the action is not offered.
    expect(mayClose({ ...base, responsible_role: "hse_manager" }, true, null, LEVELS)).toBe(false)
    // A role key the catalogue does not carry is not guessed at either.
    expect(mayClose({ ...base, responsible_role: "legacy_hse" }, true, 60, LEVELS)).toBe(false)
  })
})
