/**
 * Produce the Playwright storage state the real-API specs sign in with.
 *
 * The specs used to expect a session file at a fixed /tmp path produced by a script that is
 * not in this repository, so they could only run on one machine. This script is that step, and
 * it runs inside the job: one real sign-in against the served stack, whose cookies become the
 * storage state. One sign-in on purpose - the login rate limiter counts attempts per address,
 * and a suite that logs in for every test would trip it.
 *
 * PLAYWRIGHT_BASE_URL  the served stack (the specs' baseURL)
 * REAL_USERNAME        the account to sign in as
 * REAL_PASSWORD        its password, from the installation environment
 * REAL_STATE           where to write the storage state
 */
import { request } from "@playwright/test"

import { totpCode } from "./totp.mjs"

const baseURL = process.env.PLAYWRIGHT_BASE_URL
const username = process.env.REAL_USERNAME ?? "site.admin"
const password = process.env.REAL_PASSWORD
const statePath = process.env.REAL_STATE

for (const [name, value] of Object.entries({ baseURL, password, statePath })) {
  if (!value) {
    console.error(`real-login: ${name} is not set`)
    process.exit(1)
  }
}

const context = await request.newContext({ baseURL, ignoreHTTPSErrors: true })
// The bootstrap account is an admin, so the password alone is not enough: the second factor
// is the code for the seed the serving stage gave that account.
const response = await context.post("/api/v1/auth/login", {
  form: { username, password, totp_code: totpCode() },
})
if (!response.ok()) {
  console.error(`real-login: ${username} could not sign in (HTTP ${response.status()})`)
  console.error((await response.text()).slice(0, 500))
  await context.dispose()
  process.exit(1)
}
const session = await response.json()
if (session.must_change_password) {
  console.error(`real-login: ${username} is still on a temporary password`)
  await context.dispose()
  process.exit(1)
}
await context.storageState({ path: statePath })
await context.dispose()
console.log(`real-login: ${username} signed in, session state written to ${statePath}`)
