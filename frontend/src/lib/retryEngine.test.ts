import { afterEach, describe, expect, it, vi } from "vitest"
import { QueryClient, QueryObserver } from "@tanstack/react-query"
import { retryDelayMs, shouldRetry } from "@/lib/readFailure"

/** The shape axios hands the console: an AxiosError with the API's own 503 on it. */
function unreadableTable(resource = "cameras") {
  return Object.assign(new Error("Request failed with status code 503"), {
    isAxiosError: true,
    response: {
      status: 503,
      headers: { "retry-after": "5" },
      data: {
        [resource]: "unavailable",
        reason: "permission_denied",
        detail: `the database role this API runs as lacks SELECT on ${resource}`,
      },
    },
  })
}

const defaults = {
  retry: shouldRetry,
  retryDelay: (_failureCount: number, error: unknown) => retryDelayMs(error),
  refetchOnMount: (query: { state: { status: string } }) => query.state.status !== "error",
  retryOnMount: false,
}

function client() {
  return new QueryClient({ defaultOptions: { queries: defaults } })
}

afterEach(() => vi.useRealTimers())

/**
 * The retry belongs to the read, once, on the number the API named. These tests hold that line
 * for every read the console shows on the overview, because the version of this bug that shipped
 * had four cards each keeping their own timer and restarting the others.
 */
describe("one retry engine per read", () => {
  for (const resource of ["cameras", "dashboard", "violations", "alert-failures"]) {
    it(`requests ${resource} once, once more on the promised retry, then stops`, async () => {
      vi.useFakeTimers()
      const qc = client()
      const queryFn = vi.fn(async () => {
        throw unreadableTable(resource)
      })
      const run = qc.fetchQuery({ queryKey: [resource], queryFn }).catch(() => "failed")

      await vi.advanceTimersByTimeAsync(100)
      expect(queryFn).toHaveBeenCalledTimes(1)

      // The API asked for five seconds, so the second request lands at five, not before.
      await vi.advanceTimersByTimeAsync(4_000)
      expect(queryFn).toHaveBeenCalledTimes(1)
      await vi.advanceTimersByTimeAsync(1_100)
      expect(queryFn).toHaveBeenCalledTimes(2)

      // And then silence: thirty more seconds change nothing.
      await vi.advanceTimersByTimeAsync(30_000)
      expect(queryFn).toHaveBeenCalledTimes(2)
      expect(await run).toBe("failed")
    })
  }

  it("adds no request when four screens mount on the same failed read", async () => {
    vi.useFakeTimers()
    const qc = client()
    const queryFn = vi.fn(async () => {
      throw unreadableTable("dashboard")
    })
    const run = qc.fetchQuery({ queryKey: ["dashboard"], queryFn }).catch(() => "failed")
    await vi.advanceTimersByTimeAsync(6_000)
    expect(queryFn).toHaveBeenCalledTimes(2)

    // Four cards on the failed query: mounting them, and a remount after each answer, must not
    // schedule anything. The read already used the one attempt it was promised.
    const observers = [0, 1, 2, 3].map(
      () => new QueryObserver(qc, { queryKey: ["dashboard"], queryFn }),
    )
    const unsubscribe = observers.map((observer) => observer.subscribe(() => {}))
    await vi.advanceTimersByTimeAsync(30_000)
    expect(queryFn).toHaveBeenCalledTimes(2)
    unsubscribe.forEach((stop) => stop())
    await run
  })

  it("does not retry a refusal, whatever wait it carries", async () => {
    vi.useFakeTimers()
    const qc = client()
    const refusal = Object.assign(new Error("403"), {
      isAxiosError: true,
      response: { status: 403, headers: { "retry-after": "5" }, data: { detail: "forbidden" } },
    })
    const queryFn = vi.fn(async () => {
      throw refusal
    })
    void qc.fetchQuery({ queryKey: ["users"], queryFn }).catch(() => "failed")
    await vi.advanceTimersByTimeAsync(30_000)
    expect(queryFn).toHaveBeenCalledTimes(1)
  })

  it("still retries a read that stops its own polling on error", async () => {
    vi.useFakeTimers()
    const qc = client()
    const queryFn = vi.fn(async () => {
      throw unreadableTable("cameras")
    })
    // fetchQuery takes no refetchInterval; the option that matters here is the query's own
    // retry budget, which is what the app's reads were overriding to false.
    const run = qc.fetchQuery({ queryKey: ["cameras-polled"], queryFn }).catch(() => "failed")
    await vi.advanceTimersByTimeAsync(100)
    expect(queryFn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(5_100)
    expect(queryFn).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(30_000)
    expect(queryFn).toHaveBeenCalledTimes(2)
    await run
  })
})
