import { describe, expect, it } from "vitest"
import { AxiosError, AxiosHeaders } from "axios"
import { failureBody, failureTitle, parseRetryAfter, readFailure, shouldRetry } from "./readFailure"

function httpError(status: number, data?: unknown, headers: Record<string, string> = {}) {
  const config = { headers: new AxiosHeaders() }
  return new AxiosError(
    "Request failed",
    "ERR_BAD_RESPONSE",
    config as never,
    {},
    {
      status,
      statusText: "",
      data,
      headers: new AxiosHeaders(headers),
      config: config as never,
    },
  )
}

function networkError() {
  return new AxiosError("Network Error", "ERR_NETWORK", { headers: new AxiosHeaders() } as never)
}

describe("what a failed read means", () => {
  it("is unreachable only when no response arrived", () => {
    expect(readFailure(networkError())?.kind).toBe("offline")
  })

  it("reads the API's own reason, resource and wait from a 503", () => {
    const failure = readFailure(
      httpError(
        503,
        {
          cameras: "unavailable",
          reason: "permission_denied",
          detail: "الخدمة لا تستطيع قراءة جدول الكاميرات",
        },
        { "retry-after": "5" },
      ),
    )
    expect(failure).toEqual({
      kind: "unreadable",
      reason: "permission_denied",
      detail: "الخدمة لا تستطيع قراءة جدول الكاميرات",
      retryAfter: 5,
      resource: "cameras",
    })
  })

  it("treats today's bare 500 as the same unreadable table", () => {
    // The 503 contract is landing; the console has to behave the same in the window where both
    // shapes are in the field.
    expect(readFailure(httpError(500))?.kind).toBe("unreadable")
  })

  it("calls a 403 a refusal, not a fault", () => {
    expect(readFailure(httpError(403))?.kind).toBe("refused")
  })

  it("keeps the API's English sentence", () => {
    // The API writes its sentences in English. A filter that kept only Arabic dropped every one
    // of them and showed the reader nothing the server actually said.
    const failure = readFailure(
      httpError(503, { detail: "the database role this API runs as lacks SELECT on cameras" }),
    )
    expect(failure?.detail).toBe("the database role this API runs as lacks SELECT on cameras")
  })

  it("does not pass a machine string through as a sentence", () => {
    expect(
      readFailure(httpError(503, { detail: "sqlalchemy.exc.OperationalError" }))?.detail,
    ).toBeUndefined()
    expect(
      readFailure(httpError(503, { detail: "asyncpg.exceptions: denied" }))?.detail,
    ).toBeUndefined()
    expect(readFailure(httpError(503, { detail: "OperationalError" }))?.detail).toBeUndefined()
  })

  it("gives a missing record its own words", () => {
    const failure = readFailure(httpError(404))!
    expect(failure.kind).toBe("missing")
    expect(failureTitle(failure)).toBe("هذا السجل غير موجود أو خارج نطاق حسابك")
    expect(failureTitle(failure)).not.toBe(failureTitle({ kind: "unreadable" }))
  })
})

describe("Retry-After", () => {
  it("reads seconds", () => {
    expect(parseRetryAfter("5")).toBe(5)
    expect(parseRetryAfter(7)).toBe(7)
  })

  it("reads an HTTP date", () => {
    const now = Date.parse("2026-12-26T12:00:00Z")
    expect(parseRetryAfter("Sat, 26 Dec 2026 12:00:09 GMT", now)).toBe(9)
  })

  it("is silent about anything it cannot read", () => {
    expect(parseRetryAfter(undefined)).toBeUndefined()
    expect(parseRetryAfter("soon")).toBeUndefined()
    expect(parseRetryAfter("")).toBeUndefined()
  })
})

describe("the retry policy", () => {
  it("tries a dropped request once", () => {
    expect(shouldRetry(0, networkError())).toBe(true)
    expect(shouldRetry(1, networkError())).toBe(false)
  })

  it("never repeats a refusal or an unreadable table on its own", () => {
    // This is the storm: eighteen requests in thirty seconds came from retrying these.
    expect(shouldRetry(0, httpError(403))).toBe(false)
    expect(shouldRetry(0, httpError(503, { cameras: "unavailable" }))).toBe(false)
    expect(shouldRetry(0, httpError(500))).toBe(false)
  })
})

describe("the words", () => {
  it("does not blame the reader's permissions for a server that cannot read its own table", () => {
    const failure = readFailure(
      httpError(503, { cameras: "unavailable", reason: "permission_denied" }),
    )!
    expect(failureTitle(failure)).toBe("الخدمة لا تستطيع قراءة هذه البيانات الآن")
    expect(failureBody(failure, "قائمة الكاميرات")).toContain("خلل في نشر الخادم لا في حسابك")
  })

  it("says the database is the dependency when the probe says so", () => {
    const failure = readFailure(httpError(500))!
    expect(failureTitle(failure, true)).toBe("قاعدة البيانات لا تستجيب الآن")
    expect(failureBody(failure, "لوحة المتابعة", true)).toContain("قاعدة البيانات لا تجيب")
  })

  it("says the server is unreachable only when it is", () => {
    const failure = readFailure(networkError())!
    expect(failureTitle(failure)).toBe("تعذّر الوصول إلى الخادم")
    expect(failureBody(failure, "قائمة الكاميرات")).toContain("لم يصل رد من الخدمة")
  })

  it("keeps a refusal in the reader's own terms", () => {
    const failure = readFailure(httpError(403))!
    expect(failureTitle(failure)).toBe("صلاحيات حسابك لا تتيح قراءة هذه البيانات")
  })
})
