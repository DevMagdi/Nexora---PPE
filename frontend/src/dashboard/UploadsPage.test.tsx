import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import UploadsPage from "./UploadsPage"
import type { DetectionGate } from "@/lib/detection"

function render(detection: DetectionGate) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <UploadsPage
        sites={[]}
        refresh={async () => {}}
        onLive={() => {}}
        detection={detection}
        onRetryDetection={() => {}}
      />
    </QueryClientProvider>,
  )
}

describe("the analysis screen when this deployment cannot detect", () => {
  it("offers no upload it cannot honour, and says why in place", () => {
    const markup = render({ state: "off", reason: "no runtime" })
    // The reason stands next to the control, in Arabic, and is not hidden or a tooltip.
    expect(markup).toContain("الرصد غير مُفعَّل")
    expect(markup).toContain("محرك الرصد")
    expect(markup).toContain("عند تثبيت المحرك")
    // The file control is visibly off rather than a live label that opens a dialog.
    expect(markup).toContain('aria-disabled="true"')
    expect(markup).toContain("التحليل غير متاح")
  })

  it("keeps the control on when the deployment can detect", () => {
    const markup = render({ state: "on" })
    expect(markup).not.toContain("الرصد غير مُفعَّل")
    expect(markup).not.toContain('aria-disabled="true"')
    expect(markup).toContain("تحليل الصورة")
  })

  it("says it is checking rather than claiming either answer", () => {
    const markup = render({ state: "checking" })
    expect(markup).toContain("جارٍ التحقق من محرك الرصد…")
    expect(markup).toContain('aria-disabled="true"')
  })

  it("states an unreadable answer as unreadable, with a retry", () => {
    const markup = render({ state: "unknown" })
    expect(markup).toContain("تعذّر التحقق من محرك الرصد")
    expect(markup).toContain("إعادة المحاولة")
  })
})
