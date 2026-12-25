import { expect, test } from "@playwright/test"

import { csrfHeaders } from "./csrf.mjs"
import { totpCode } from "./totp.mjs"

/**
 * The enrolment path, against the real server: a new supervisor cannot hold a session with a
 * password alone, is given a seed, and gets a session the moment a code from that seed is
 * confirmed. Skipped unless REAL_API=1, like the other real-API specs.
 */
test.describe("second factor enrolment", () => {
  test.skip(process.env.REAL_API !== "1", "real-API specs run in the serving stage")

  test("a supervisor enrols an authenticator and then signs in with it", async ({ page }) => {
    const username = `enrol.${Date.now().toString(36)}`
    const password = "EnrolPath!2026-Strong"

    // Issued by the signed-in admin, the way a site administrator creates an account.
    // `site_supervisor` is a site role, so it needs a real site: the server refuses a site role
    // on an account with no site, and `supervisor` is not a name the API serves any more.
    const sites = (await (await page.request.get("/api/v1/sites")).json()) as { id: number }[]
    expect(sites.length).toBeGreaterThan(0)
    const issued = await page.request.post("/api/v1/auth/users", {
      data: { username, role: "site_supervisor", site_id: sites[0].id },
      headers: await csrfHeaders(page.request),
    })
    const issuedBody = await issued.text()
    expect(issued.status(), issuedBody).toBe(201)
    const account = JSON.parse(issuedBody) as { id: number; initial_password?: string }
    expect(account.initial_password ?? "").toBeTruthy()

    // A password alone is not enough, and no session is issued.
    const first = await page.request.post("/api/v1/auth/login", {
      form: { username, password: account.initial_password as string },
    })
    expect(first.status()).toBe(200)
    const setup = (await first.json()) as {
      authenticated: boolean
      totp_setup_required: boolean
      totp_secret: string | null
    }
    expect(setup.authenticated).toBe(false)
    expect(setup.totp_setup_required).toBe(true)
    expect(setup.totp_secret).toBeTruthy()

    // Confirming a code from that seed opens the session.
    // The login above replaced the session and its token; read the new one.
    const enrolled = await page.request.post("/api/v1/auth/totp/enrol", {
      data: { code: totpCode(setup.totp_secret as string) },
      headers: await csrfHeaders(page.request),
    })
    expect(enrolled.ok()).toBeTruthy()
    expect(((await enrolled.json()) as { authenticated: boolean }).authenticated).toBe(true)
    expect((await page.request.get("/api/v1/auth/me")).status()).toBe(200)

    // And a later login needs the code: without it the server refuses.
    const fresh = await page.request.newContext()
    const withoutCode = await fresh.post("/api/v1/auth/login", {
      form: { username, password: account.initial_password as string },
    })
    expect(withoutCode.status()).toBe(401)
    await fresh.dispose()
    expect(password).toBeTruthy()
  })
})
