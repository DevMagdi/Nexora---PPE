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

  const users = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    username: string
    role: string
  }[]
  const stored = users.find((user) => user.username === "line.supervisor")?.role
  expect(keys).toContain(stored)
  await expect(row).toHaveValue(stored ?? "")
})

test("a role the catalogue serves can be assigned through the screen", async ({ page }) => {
  const roles = ((await (await page.request.get("/api/v1/auth/roles")).json()) as { roles: Role[] })
    .roles
  const users = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    id: number
    username: string
    role: string
    site_id: number | null
  }[]
  const account = users.find((user) => user.username === "line.supervisor")
  expect(account).toBeTruthy()
  // Whatever the catalogue says is assignable, as long as it is a change: the spec does not
  // need to know which roles those are.
  const target = roles.find((role) => role.assignable && role.key !== account?.role)
  expect(target).toBeTruthy()

  // The account has to be able to hold the role before the screen can be asked to give it one:
  // the server refuses a site role on an account with no site, and a zone role on an account with
  // no zone. Both are real rules, so the spec satisfies them through the API - a real zone read
  // from the site's own cameras - and then tests the screen's role change on its own.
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
  const camera = cameras.find((entry) => entry.site_id === site.id)
  let zone: string | null = null
  if (camera) {
    const drawn = (await (await page.request.get(`/api/v1/cameras/${camera.id}/zones`)).json()) as {
      name: string
    }[]
    zone = drawn[0]?.name ?? null
  }
  const headers = await csrfHeaders(page.request)
  const scoped = await page.request.patch(`/api/v1/auth/users/${account?.id}`, {
    data: { site_id: site.id, ...(zone ? { zone } : {}) },
    headers,
  })
  expect(scoped.status()).toBe(200)

  await page.goto("/#users")
  await page.getByLabel("دور line.supervisor").selectOption(target?.key as string)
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
        return after.find((user) => user.username === "line.supervisor")?.role
      },
      { message: "the screen's role change never reached the server" },
    )
    .toBe(target?.key)
  await expect(page.getByRole("status")).toContainText(target?.label_ar as string)

  // And back to no site and no zone, which is how the seed leaves it and what other specs expect.
  await page.request.patch(`/api/v1/auth/users/${account?.id}`, {
    data: { site_id: null, zone: null },
    headers: await csrfHeaders(page.request),
  })
})
