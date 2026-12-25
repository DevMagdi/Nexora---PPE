import { expect, test } from "@playwright/test"

import { csrfHeaders } from "./csrf.mjs"

/**
 * The catalogue path, against a backend that actually serves GET /auth/roles.
 * Skipped unless REAL_API=1, because CI has no backend.
 */
test.skip(!process.env.REAL_API, "needs a real API (REAL_API=1)")
test.use({ storageState: process.env.REAL_STATE ?? "/tmp/nexora-real/state.json" })
test.describe.configure({ mode: "serial" })

type Role = { key: string; label_ar: string; assignable?: boolean }

test("the server serves the catalogue, and the screen shows the names it serves", async ({
  page,
}) => {
  const response = await page.request.get("/api/v1/auth/roles")
  expect(response.status()).toBe(200)
  // The route answers {roles: [...]}: the wrapper is the contract, not an accident.
  const roles = ((await response.json()) as { roles: Role[] }).roles
  expect(roles.length).toBeGreaterThan(0)

  // The shape, not a remembered list of names. A list this test kept by hand failed on the day
  // the catalogue legitimately changed and passed on the day the screen stopped reading it;
  // what has to be true is that the two agree.
  for (const role of roles) {
    expect(role.key).toMatch(/^[a-z][a-z_]*$/)
    expect(role.label_ar.trim()).not.toBe("")
  }
  const keys = roles.map((role) => role.key)
  expect(new Set(keys).size).toBe(keys.length)

  await page.goto("/#users")
  const legend = page.getByRole("region", { name: "الأدوار وما يسمح به كل دور" })
  for (const role of roles)
    await expect(legend.getByText(role.label_ar, { exact: true })).toBeVisible()

  // The row's options come from the server too, and the account's stored role is one of them:
  // the screen reads the server's label instead of keeping a second opinion of its own.
  const row = page.getByLabel("دور line.supervisor")
  const offered = await row
    .locator("option")
    .evaluateAll((options) =>
      options.map((option) => (option as HTMLOptionElement).value).filter(Boolean),
    )
  expect(offered.length).toBeGreaterThan(0)
  for (const key of offered) expect(keys).toContain(key)

  // The stored role is one of them, and the row shows it: the screen's value is the server's.
  const listed = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    username: string
    role: string
  }[]
  const stored = listed.find((user) => user.username === "line.supervisor")
  expect(keys).toContain(stored?.role)
  await expect(row).toHaveValue(stored?.role ?? "")
})

test("a role the catalogue serves can be assigned through the screen", async ({ page }) => {
  const roles = ((await (await page.request.get("/api/v1/auth/roles")).json()) as { roles: Role[] })
    .roles

  // This spec brings its own account: a seeded one is shared with every other spec, and the API
  // cannot give back a site once one is set (the role needs it), so a spec that scopes a seeded
  // account changes the fixture for the rest of the run.
  const stamp = Date.now().toString().slice(-6)
  const headers = await csrfHeaders(page.request)
  const sites = (await (await page.request.get("/api/v1/sites")).json()) as { id: number }[]
  const cameras = (await (await page.request.get("/api/v1/cameras")).json()) as {
    id: number
    site_id: number
  }[]
  // The site the signed-in administrator is confined to, when it is confined to one: the server
  // refuses a foreign site, and that refusal would be the spec's fault, not the screen's.
  const me = (await (await page.request.get("/api/v1/auth/me")).json()) as {
    site_id: number | null
  }
  const site = sites.find((entry) => entry.id === me.site_id) ?? sites[0]
  expect(site).toBeTruthy()

  // A plain alphanumeric name: the API's pattern allows dots, but a fixture name made only of
  // letters and digits cannot be the reason a row goes missing.
  const wanted = `catalogueRole${stamp}`
  const madeAccount = await page.request.post("/api/v1/auth/users", {
    data: { username: wanted, role: "viewer", site_id: site.id },
    headers,
  })
  expect(madeAccount.status()).toBe(201)
  const listed = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    id: number
    username: string
    role: string
  }[]
  // The server lowercases usernames, so the lookup compares without case: the account is real,
  // and a case-sensitive comparison is a spec looking for a name that was never stored.
  const created = listed.find((user) => user.username.toLowerCase() === wanted.toLowerCase())
  // The message carries the list, so a creation that did not take is named here instead of
  // showing up as a control that never appears.
  expect(
    created,
    `the account ${wanted} is not in the users list: ${listed.map((user) => user.username).join(", ")}`,
  ).toBeTruthy()
  const username = created?.username ?? wanted
  // Whatever the catalogue says is assignable, as long as it is a change: the spec does not need
  // to know which roles those are. The scope is read from the permission table the server also
  // serves, and a role scoped to a site is preferred: the account already has one, whereas a
  // zone role needs a zone the seed may not have drawn and a portfolio role needs a portfolio.
  const table = (await (await page.request.get("/api/v1/meta/permissions")).json()) as {
    roles?: { role: string; scope?: string }[]
  }
  const scopeOf = (key: string) => table.roles?.find((entry) => entry.role === key)?.scope
  const candidates = roles.filter((role) => role.assignable && role.key !== created?.role)
  const target = candidates.find((role) => scopeOf(role.key) === "site") ?? candidates[0]
  expect(target).toBeTruthy()

  // A role that needs a zone is refused on an account without one, which is a real rule, so the
  // account is given a zone the site's own cameras draw before the screen is asked for the role.
  const camera = cameras.find((entry) => entry.site_id === site.id)
  if (camera) {
    const drawn = (await (await page.request.get(`/api/v1/cameras/${camera.id}/zones`)).json()) as {
      name: string
    }[]
    if (drawn[0]?.name) {
      const zoned = await page.request.patch(`/api/v1/auth/users/${created?.id}`, {
        data: { zone: drawn[0].name },
        headers,
      })
      expect(zoned.status()).toBe(200)
    }
  }

  await page.goto("/#users")
  const roleControl = page.getByLabel(`دور ${username}`)
  await expect(roleControl, `the users table offers no role control for ${username}`).toBeVisible({
    timeout: 15000,
  })
  await roleControl.selectOption(target?.key as string)
  const dialog = page.getByRole("dialog")
  await expect(dialog).toContainText(target?.label_ar as string)
  await dialog.getByRole("button", { name: "تأكيد تغيير الدور" }).click()

  // The write first, the announcement second: if the server refused, this names the step that
  // failed instead of leaving a missing status region to be guessed at.
  await expect
    .poll(
      async () => {
        const after = (await (await page.request.get("/api/v1/auth/users")).json()) as {
          username: string
          role: string
        }[]
        return after.find((user) => user.username === username)?.role
      },
      { message: "the screen's role change never reached the server" },
    )
    .toBe(target?.key)
  await expect(page.getByRole("status")).toContainText(target?.label_ar as string)
})
