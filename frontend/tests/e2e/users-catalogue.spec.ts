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

  await page.goto("/#users")
  // A site role on an account with no site is refused by the server, and rightly: it would read
  // every plant. The seed leaves this account without a site, so the spec gives it one first -
  // which is the order the screen itself imposes.
  if (!account?.site_id) {
    const scope = page.getByLabel("نطاق line.supervisor")
    const sites = await scope
      .locator("option")
      .evaluateAll((options) =>
        options
          .map((option) => (option as HTMLOptionElement).value)
          .filter((value) => value && value !== ""),
      )
    expect(sites.length).toBeGreaterThan(0)
    await scope.selectOption(sites[0])
    const scopeDialog = page.getByRole("dialog")
    await expect(scopeDialog).toBeVisible()
    await scopeDialog.getByRole("button", { name: "تأكيد تغيير النطاق" }).click()
    await expect(page.getByRole("status")).toContainText("تم تحديث نطاق")
  }

  await page.getByLabel("دور line.supervisor").selectOption(target?.key as string)
  const dialog = page.getByRole("dialog")
  await expect(dialog).toContainText(target?.label_ar as string)
  await dialog.getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  await expect(page.getByRole("status")).toContainText(target?.label_ar as string)

  const after = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    username: string
    role: string
  }[]
  expect(after.find((user) => user.username === "line.supervisor")?.role).toBe(target?.key)

  // Back to the role the other tests expect, through the API, with the token every write needs.
  await page.request.patch(`/api/v1/auth/users/${account?.id}`, {
    data: { role: account?.role },
    headers: await csrfHeaders(page.request),
  })
  // And back to no site, which is how the seed leaves it and what another spec expects.
  await page.request.patch(`/api/v1/auth/users/${account?.id}`, {
    data: { site_id: null },
    headers: await csrfHeaders(page.request),
  })
})
