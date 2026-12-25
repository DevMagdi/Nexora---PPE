import { describe, expect, it } from "vitest"
import { readVideoMeta } from "./videoEstimate"

describe("reading a clip's own metadata before upload", () => {
  it("answers with nulls rather than hanging when the browser cannot read the file", async () => {
    // jsdom has no media pipeline: the element never reports metadata. The screen must still
    // settle - no estimate line at all is better than a line that waits forever.
    const meta = await readVideoMeta(new File([new Uint8Array([0, 1, 2])], "clip.mp4"))
    expect(meta).toEqual({ durationSeconds: null, frameRate: null })
  }, 15_000)
})
