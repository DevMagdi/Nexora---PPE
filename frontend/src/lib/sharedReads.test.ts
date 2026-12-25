import { describe, expect, it } from "vitest"
import {
  READ_LABEL,
  blockingRead,
  degradedReads,
  requiredReads,
  type SharedReadName,
  type SharedReadState,
} from "./sharedReads"

function read(overrides: Partial<SharedReadState> = {}): SharedReadState {
  return { asked: true, pending: false, failed: false, retry: () => {}, ...overrides }
}

function reads(overrides: Partial<Record<SharedReadName, SharedReadState>> = {}) {
  return {
    cameras: read(),
    sites: read(),
    ...overrides,
  } as Record<SharedReadName, SharedReadState>
}

describe("what the shell's shared reads are worth to a tab", () => {
  it("does not take the supervisor's queue down with a dead camera list", () => {
    // The defect: the queue answered, the camera list did not, and the whole tab went blank.
    const state = reads({ cameras: read({ failed: true, error: new Error("500") }) })
    expect(blockingRead("supervisor", state)).toBeNull()
    expect(degradedReads("supervisor", state)).toEqual(["cameras"])
  })

  it("does not take the overview or the record down either", () => {
    const state = reads({
      cameras: read({ failed: true }),
      sites: read({ failed: true }),
    })
    for (const tab of ["overview", "violations", "users", "uploads"] as const) {
      expect(blockingRead(tab, state), tab).toBeNull()
    }
  })

  it("takes down only the tab that is built on the read that failed", () => {
    const camerasDown = reads({ cameras: read({ failed: true }) })
    expect(blockingRead("live", camerasDown)?.name).toBe("cameras")
    expect(blockingRead("cameras", camerasDown)?.name).toBe("cameras")

    const sitesDown = reads({ sites: read({ failed: true }) })
    expect(blockingRead("sites", sitesDown)?.name).toBe("sites")
    expect(blockingRead("reports", sitesDown)?.name).toBe("sites")
    expect(blockingRead("live", sitesDown)).toBeNull()
    expect(degradedReads("live", sitesDown)).toEqual(["sites"])
  })

  it("still waits rather than rendering an empty screen while a required read loads", () => {
    const pending = reads({ cameras: read({ pending: true }) })
    expect(blockingRead("live", pending)?.read.pending).toBe(true)
  })

  it("never blocks on a read the account never asked for", () => {
    // A role without view_live does not fetch cameras: that is not a failure, and it must not
    // leave a live-only viewer, or anyone else, staring at a spinner for ever.
    const notAsked = reads({ cameras: read({ asked: false, pending: true, failed: true }) })
    expect(blockingRead("live", notAsked)).toBeNull()
    expect(degradedReads("live", notAsked)).toEqual([])
  })

  it("names every tab's dependencies once, for the shell to read", () => {
    expect(requiredReads("live")).toEqual(["cameras"])
    expect(requiredReads("sites")).toEqual(["sites"])
    expect(requiredReads("supervisor")).toEqual([])
    expect(READ_LABEL.cameras).toBe("قائمة الكاميرات")
    expect(READ_LABEL.sites).toBe("قائمة المواقع")
  })
})
