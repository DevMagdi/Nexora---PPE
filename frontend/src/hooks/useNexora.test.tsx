// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest"
import { render } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { useCameras } from "@/hooks/useNexora"
import { retryDelayMs, shouldRetry } from "@/lib/readFailure"

const getCameras = vi.fn()
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
  return { ...actual, getCameras: () => getCameras() }
})

/** The shape axios hands the console when the API cannot read the table. */
function unreadableTable() {
  return Object.assign(new Error("503"), {
    isAxiosError: true,
    response: {
      status: 503,
      headers: { "retry-after": "5" },
      data: { cameras: "unavailable", reason: "permission_denied", detail: "no SELECT" },
    },
  })
}

function Harness() {
  useCameras()
  return null
}

afterEach(() => {
  vi.useRealTimers()
  getCameras.mockReset()
})

/**
 * The read's own options, through the hook the screen actually uses.
 *
 * The engine test proves the retry works when it is configured; this proves the cameras read is
 * configured that way. A `retry: false` on the hook - which is exactly what shipped once - fails
 * here, because the second call never happens.
 */
describe("the cameras read retries once, on the API's number", () => {
  it("calls the API once, once more at five seconds, then stops", async () => {
    vi.useFakeTimers()
    getCameras.mockImplementation(async () => {
      throw unreadableTable()
    })
    const client = new QueryClient({
      defaultOptions: { queries: { retry: shouldRetry, retryDelay: retryDelayMs } },
    })
    render(
      <QueryClientProvider client={client}>
        <Harness />
      </QueryClientProvider>,
    )
    await vi.advanceTimersByTimeAsync(100)
    expect(getCameras).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(5_200)
    expect(getCameras).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(30_000)
    expect(getCameras).toHaveBeenCalledTimes(2)
  })
})
