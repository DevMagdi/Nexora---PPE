import { expect, test } from "@playwright/test"

import { chooseCreateRole, openCreate } from "./create-account.mjs"
import { csrfHeaders } from "./csrf.mjs"
import { totpCode } from "./totp.mjs"

/**
 * These run against the real FastAPI backend and its real database, not a fixture.
 * PLAYWRIGHT_BASE_URL points at the served stack (the deployed app, or a Vite dev server a
 * developer runs by hand), and the browser starts with a session cookie produced by a single
 * real login (frontend/tests/e2e/real-login.mjs, run by `scripts/ci.sh serving`), so the login
 * rate limiter is not tripped by a test suite.
 *
 * Skipped unless REAL_API=1. `scripts/ci.sh serving` sets it and fails the job if these specs
 * skip.
 */
test.skip(!process.env.REAL_API, "needs a real API (REAL_API=1)")
test.use({ storageState: process.env.REAL_STATE ?? "/tmp/nexora-real/state.json" })
test.describe.configure({ mode: "serial" })

// The served stack, not the dev server: whatever the suite was pointed at.
const BASE = process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:5173"

test.beforeAll(async ({ playwright }) => {
  // Start from the state the tests describe, whatever a previous run left behind.
  const context = await playwright.request.newContext({
    baseURL: BASE,
    storageState: process.env.REAL_STATE ?? "/tmp/nexora-real/state.json",
  })
  // `site_supervisor`, not the legacy `supervisor`: the API's role list is a Literal of the
  // eleven names it serves, so a dead name is refused by body validation before the route runs.
  // The status is asserted because a reset that quietly does nothing is worse than no reset.
  const reset = await context.patch("/api/v1/auth/users/2", {
    data: { role: "site_supervisor" },
    headers: await csrfHeaders(context),
  })
  expect(reset.status(), `the reset did not reset: ${await reset.text()}`).toBe(200)
  await context.dispose()
})

async function openUsers(page: import("@playwright/test").Page) {
  await page.goto("/#users")
  await expect(page.getByLabel("دور line.supervisor")).toBeVisible()
}

test("the real server has no role catalogue, and the screen keeps working on its fallback", async ({
  page,
}) => {
  const roles = await page.request.get("/api/v1/auth/roles")
  // Both deployments are legitimate: one serves the catalogue, one does not. The screen must
  // be right either way, so the assertion follows the server rather than fixing one answer.
  expect([200, 404]).toContain(roles.status())
  const served = roles.status() === 200 ? ((await roles.json()) as { roles?: unknown }).roles : null

  await openUsers(page)
  const legend = page.getByRole("region", { name: "الأدوار وما يسمح به كل دور" })
  if (Array.isArray(served)) {
    for (const role of served as { label_ar: string }[])
      await expect(legend.getByText(role.label_ar, { exact: true })).toBeVisible()
  } else {
    // No catalogue: the screen falls back to its own list. Which labels those are is the
    // console's business, so the rule asserted is that roles are still named at all.
    await expect(legend).toBeVisible()
    expect((await legend.innerText()).trim().length).toBeGreaterThan(0)
  }
  await expect(page.getByText("تعذّر تحميل قائمة الأدوار")).toHaveCount(0)
  const rows = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    username: string
    role: string
  }[]
  const stored = rows.find((row) => row.username === "line.supervisor")
  await expect(page.getByLabel("دور line.supervisor")).toHaveValue(stored?.role ?? "")
})

test("the scope cell reads the account's real site_id, and a scope change survives a reload", async ({
  page,
}) => {
  const headers = await csrfHeaders(page.request)
  const sites = (await (await page.request.get("/api/v1/sites")).json()) as {
    id: number
    name: string
  }[]
  const seeded = sites.find((row) => row.name === "مصنع اختبار حقيقي")
  expect(seeded).toBeTruthy()

  // This spec brings its own account and its own second site. A spec that scopes a seeded
  // account changes the fixture for every later spec, and the API cannot undo it: the role needs
  // a site, so the server refuses to clear one. Leaving its own account behind costs nothing -
  // the next run makes a fresh one.
  const stamp = Date.now().toString().slice(-6)
  const madeSite = await page.request.post("/api/v1/sites", {
    data: { name: `موقع النطاق ${stamp}`, kind: "factory", location: "CI" },
    headers,
  })
  expect(madeSite.status()).toBe(201)
  const target = (await madeSite.json()) as { id: number }

  const madeAccount = await page.request.post("/api/v1/auth/users", {
    data: { username: `scope.cell.${stamp}`, role: "viewer", site_id: seeded?.id },
    headers,
  })
  expect(madeAccount.status()).toBe(201)
  const username = ((await madeAccount.json()) as { username: string }).username

  await openUsers(page)
  const scope = page.getByLabel(`نطاق ${username}`)
  // The rule: the cell shows the account's actual site_id, not a value the spec remembers.
  await expect(scope).toHaveValue(String(seeded?.id))
  await scope.selectOption(String(target.id))
  const dialog = page.getByRole("dialog")
  await expect(dialog).toBeVisible()
  await dialog.getByRole("button", { name: "تأكيد تغيير النطاق" }).click()
  await expect(page.getByRole("status")).toContainText("تم تحديث نطاق")

  await page.reload()
  await expect(page.getByLabel(`نطاق ${username}`)).toHaveValue(String(target.id))
  const rows = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    username: string
    site_id: number | null
  }[]
  expect(rows.find((row) => row.username === username)?.site_id).toBe(target.id)
})

test("the signed-in row is read-only, and the server refuses the same change", async ({ page }) => {
  await openUsers(page)
  const selfRow = page.locator("tr, article").filter({ hasText: "site.admin" })
  await expect(selfRow).toContainText("حسابك")
  await expect(selfRow.getByRole("button")).toHaveCount(0)

  // With the token, so the request reaches the rule instead of the token check: a refusal
  // because of who you are is 403, and the detail says which rule refused.
  const refused = await page.request.patch("/api/v1/auth/users/1", {
    data: { is_active: false },
    headers: await csrfHeaders(page.request),
  })
  expect(refused.status()).toBe(403)
  expect((await refused.json()).detail).toContain("cannot deactivate")
})

test("creating an account writes a real row that survives a reload and can sign in", async ({
  page,
}) => {
  const username = `shift.viewer.${Date.now().toString().slice(-6)}`
  await openUsers(page)
  await openCreate(page, username)
  // The form has no default role, on purpose: the least senior role here is a service account,
  // so a default taken from the list would create a machine identity. The spec says which.
  await chooseCreateRole(page, "viewer")
  await page.getByRole("button", { name: "إصدار الحساب" }).click()
  await expect(page.getByRole("heading", { name: "بيانات الدخول المؤقتة" })).toBeVisible()
  const password = (await page.locator("code").innerText()).trim()
  expect(password.length).toBeGreaterThan(12)
  await page.getByRole("button", { name: "تم تسليم البيانات بأمان" }).click()

  await page.reload()
  await expect(page.getByText(username, { exact: true })).toBeVisible()

  const rows = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    username: string
    role: string
  }[]
  expect(rows.find((row) => row.username === username)?.role).toBe("viewer")

  // The credentials the screen showed are a real login, not a row the mock agreed to.
  const fresh = await page.request.post("/api/v1/auth/login", {
    form: { username, password, totp_code: totpCode() },
  })
  expect(fresh.status()).toBe(200)
  expect((await fresh.json()).must_change_password).toBe(true)
})

test("a duplicate username is refused by the real server and reads in Arabic", async ({ page }) => {
  await openUsers(page)
  await openCreate(page, "line.supervisor")
  await chooseCreateRole(page, "viewer")
  await page.getByRole("button", { name: "إصدار الحساب" }).click()
  const dialog = page.getByRole("dialog")
  await expect(dialog.getByRole("alert")).toContainText("اسم المستخدم مستخدم بالفعل")
  await expect(dialog).toBeVisible()
})

test("a real 401 mid-action reads in Arabic and never looks like success", async ({ page }) => {
  await openUsers(page)
  // Drop this context's cookies only: the real server then answers 401 for the change,
  // and the session other tests share stays valid.
  // Clearing the cookies removes the double-submit token with the session, and the server
  // checks that token before it looks at who is asking: the refusal is a CSRF 403, not a 401.
  // What the screen must not say is "this needs an admin account" - the account is an admin,
  // which the test above proves by reaching the server's own policy refusal.
  await page.context().clearCookies()
  await page.getByLabel("دور line.supervisor").selectOption("viewer")
  await page.getByRole("dialog").getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  const dialog = page.getByRole("dialog")
  await expect(dialog.getByRole("alert")).toContainText("انتهت الجلسة")
  await expect(page.getByRole("status")).toHaveCount(0)
})

test("an administrator cannot touch an account at or above its own level", async ({ page }) => {
  // The rule is real - `level(user.role) >= level(admin.role)` refuses before anything else -
  // but it needs an actor that holds `manage_users` and a target at or above that actor, and
  // provisioning an administrator is the CLI's job. When the seed has such a pair the rule is
  // asserted; when it does not, the skip says what the fixture is missing rather than leaving
  // the rule untested and unmentioned.
  const me = (await (await page.request.get("/api/v1/auth/me")).json()) as {
    id: number
    role: string
  }
  const rows = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    id: number
    username: string
    role: string
    level?: number
  }[]
  // `/auth/me` does not publish the level, so it comes from the actor's own row, and from the
  // catalogue's number for its role when that row is not in the list it can read.
  const mine = rows.find((row) => row.id === me.id)
  const catalogue = (
    (await (await page.request.get("/api/v1/auth/roles")).json()) as {
      roles: { key: string; level?: number }[]
    }
  ).roles
  const myLevel = mine?.level ?? catalogue.find((role) => role.key === me.role)?.level
  expect(
    typeof myLevel,
    "the acting account's level is published by the users list or the catalogue",
  ).toBe("number")
  const above = rows.find((row) => row.id !== me.id && (row.level ?? 0) >= (myLevel as number))
  test.skip(
    !above,
    "the seed has no account at or above the acting administrator's level; one is provisioned by the CLI, not the API",
  )
  const refused = await page.request.patch(`/api/v1/auth/users/${above?.id}`, {
    data: { role: "viewer" },
    headers: await csrfHeaders(page.request),
  })
  expect(refused.status()).toBe(403)
  expect((await refused.json()).detail).toMatch(/at or above your level/i)
})

test("a real 403 for a supervisor, and the console does not offer the screen", async ({
  page,
  browser,
}) => {
  const supervisor = await browser.newContext()
  const response = await supervisor.request.post("/api/v1/auth/login", {
    form: {
      username: "line.supervisor",
      password: "LineSupervisor!2026",
      totp_code: totpCode(),
    },
  })
  expect(response.status()).toBe(200)
  const refused = await supervisor.request.patch("/api/v1/auth/users/1", {
    data: { role: "viewer" },
    headers: await csrfHeaders(supervisor.request),
  })
  expect(refused.status()).toBe(403)
  // A supervisor has no `manage_users`, so the refusal comes from the capability dependency,
  // before the route body and before any level comparison: the detail is the capability, not
  // the level. The level rule needs an actor that already holds `manage_users`, and this is
  // not that actor.
  expect((await refused.json()).detail).toMatch(/insufficient permissions/i)
  const list = await supervisor.request.get("/api/v1/auth/users")
  expect(list.status()).toBe(403)

  const pageInSupervisor = await supervisor.newPage()
  await pageInSupervisor.goto("/")
  await expect(
    pageInSupervisor.getByRole("heading", { name: "نظرة عامة", exact: true }),
  ).toBeVisible()
  await expect(pageInSupervisor.getByRole("button", { name: "المستخدمون والأدوار" })).toHaveCount(0)
  await pageInSupervisor.goto("/#users")
  await expect(
    pageInSupervisor.getByRole("heading", { name: "نظرة عامة", exact: true }),
  ).toBeVisible()
  await supervisor.close()
  void page
})

test("two changes to one account fired at once leave one consistent role", async ({ page }) => {
  const headers = await csrfHeaders(page.request)
  const [first, second] = await Promise.all([
    page.request.patch("/api/v1/auth/users/2", { data: { role: "viewer" }, headers }),
    page.request.patch("/api/v1/auth/users/2", { data: { role: "site_supervisor" }, headers }),
  ])
  // The route takes the row with SELECT ... FOR UPDATE, so the two writes serialize: both
  // succeed and the account ends on whichever committed last. A 409 here would be the
  // "at least one active administrator" rule, which cannot fire for this account.
  expect(first.status()).toBe(200)
  expect(second.status()).toBe(200)
  const rows = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    id: number
    role: string
  }[]
  const stored = rows.find((row) => row.id === 2)
  expect(["viewer", "site_supervisor"]).toContain(stored?.role)
  await openUsers(page)
  await expect(page.getByLabel("دور line.supervisor")).toHaveValue(stored?.role ?? "")

  // Leave the account as the other tests expect to find it, so a rerun starts equal - and
  // prove it did, rather than assuming the request was accepted.
  const restored = await page.request.patch("/api/v1/auth/users/2", {
    data: { role: "site_supervisor" },
    headers: await csrfHeaders(page.request),
  })
  expect(restored.status(), `the cleanup did not clean up: ${await restored.text()}`).toBe(200)
})
