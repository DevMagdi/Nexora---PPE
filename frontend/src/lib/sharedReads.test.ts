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
  return {
    asked: true,
    pending: false,
    failed: false,
    fetching: false,
    retry: () => {},
    ...overrides,
  }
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
    expect(degradedReads("supervisor", state)).toHaveLength(1)
    // The cost is named in this screen's terms, not as "something is missing".
    expect(degradedReads("supervisor", state)[0].sentence).toContain("تظهر برقمها")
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
    // The cameras screen is no longer taken down by it: it keeps its frame, says which read
    // failed and why, and disables what needs the list (CamerasPage renders the card itself).
    expect(blockingRead("cameras", camerasDown)).toBeNull()

    const sitesDown = reads({ sites: read({ failed: true }) })
    expect(blockingRead("sites", sitesDown)?.name).toBe("sites")
    expect(blockingRead("reports", sitesDown)?.name).toBe("sites")
    expect(blockingRead("live", sitesDown)).toBeNull()
    expect(degradedReads("live", sitesDown)[0].name).toBe("sites")
    expect(degradedReads("live", sitesDown)[0].sentence).toContain("موقع غير معيّن")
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

  it("says nothing about a read the screen never shows", () => {
    // The reports screen is built on sites and does not read cameras: a dead camera list is
    // not its news, and a notice about it would be noise on a screen that never used it.
    const camerasDown = reads({ cameras: read({ failed: true }) })
    expect(degradedReads("reports", camerasDown)).toEqual([])
    expect(degradedReads("users", camerasDown)).toEqual([])
  })

  it("names every tab's dependencies once, for the shell to read", () => {
    expect(requiredReads("live")).toEqual(["cameras"])
    expect(requiredReads("sites")).toEqual(["sites"])
    expect(requiredReads("supervisor")).toEqual([])
    expect(READ_LABEL.cameras).toBe("قائمة الكاميرات")
    expect(READ_LABEL.sites).toBe("قائمة المواقع")
  })
})
