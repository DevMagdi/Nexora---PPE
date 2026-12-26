// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import UploadsPage from "./UploadsPage"

/** The console does not run vitest with globals, so Testing Library cannot clean up by itself. */
afterEach(cleanup)

function renderScreen() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <UploadsPage
        sites={[]}
        refresh={async () => {}}
        onLive={() => {}}
        detection={{ state: "on" }}
        onRetryDetection={() => {}}
      />
    </QueryClientProvider>,
  )
}

describe("an uploaded clip and the zones it is counted in", () => {
  it("says on the upload screen that the clip is counted across the whole frame", () => {
    // A camera added in the form is stored silent until a work zone is drawn; a clip is stored
    // whole-frame. Both are deliberate, and the difference was invisible here, so an operator
    // uploaded a clip, got violations from the first frame, and had no way to know that "no
    // work zone" means the opposite thing on the two screens.
    renderScreen()
    expect(document.body.textContent).not.toContain("المقطع يُحسب على")
    fireEvent.click(screen.getByRole("button", { name: /فيديو/ }))
    const text = document.body.textContent ?? ""
    expect(text).toContain("المقطع يُحسب على")
    expect(text).toContain("الإطار كله")
    // The rule it does not follow, named, so the difference is a statement and not a surprise.
    expect(text).toContain("صامتة حتى تُرسم منطقة")
  })
})
