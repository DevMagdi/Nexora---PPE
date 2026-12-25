import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import HeadStatePanel from "./HeadStatePanel"
import type { HeadStates } from "@/types"

/** A dashboard block as the API sends it; only the fields this panel reads matter here. */
function heads(overrides: Partial<HeadStates> = {}): HeadStates {
  return {
    helmet: 8,
    no_helmet: 2,
    uncertain: 5,
    total: 15,
    counted: 10,
    rate: 0.8,
    states: ["helmet", "no_helmet", "uncertain"],
    samples: 3,
    ...overrides,
  }
}

describe("the head-state block", () => {
  it("shows the three counts separately", () => {
    const markup = renderToStaticMarkup(<HeadStatePanel heads={heads()} />)
    expect(markup).toContain(">8<")
    expect(markup).toContain(">2<")
    expect(markup).toContain(">5<")
    expect(markup).toContain("خوذة مؤكدة")
    expect(markup).toContain("بدون خوذة")
    expect(markup).toContain("غير محسوم")
  })

  it("takes the rate from counted heads only, and says so", () => {
    const markup = renderToStaticMarkup(<HeadStatePanel heads={heads()} />)
    expect(markup).toContain("80%")
    expect(markup).toContain("من 10 رأسًا أمكن الحكم عليها")
    // Five unreadable heads are reported, not folded into the rate.
    expect(markup).toContain("النسبة أعلاه لا تحتسبها")
  })

  it("shows no figure when nothing could be judged", () => {
    const markup = renderToStaticMarkup(
      <HeadStatePanel
        heads={heads({ helmet: 0, no_helmet: 0, uncertain: 5, counted: 0, rate: null })}
      />,
    )
    expect(markup).toContain("—")
    expect(markup).toContain("لا تُحسب")
    expect(markup).not.toContain("100%")
    expect(markup).not.toContain("0%")
  })

  it("stays quiet when every head was judged", () => {
    const markup = renderToStaticMarkup(
      <HeadStatePanel
        heads={heads({ helmet: 6, no_helmet: 0, uncertain: 0, counted: 6, rate: 1 })}
      />,
    )
    expect(markup).toContain("100%")
    expect(markup).not.toContain("النسبة أعلاه لا تحتسبها")
  })
})
