import { expect, test } from "@playwright/test"

/**
 * The catalogue path, against a backend that actually serves GET /auth/roles.
 * Skipped unless REAL_API=1, because CI has no backend.
 */
test.skip(!process.env.REAL_API, "needs a real API on 127.0.0.1:8000")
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
  const keys = roles.map((role) => role.key)
  expect(keys).toContain("hse")
  expect(keys).toContain("site_manager")
  expect(keys).toContain("contractor")
  // Provisioning an administrator is the CLI's job, so it is never offered here.
  expect(roles.filter((role) => role.assignable).map((role) => role.key)).not.toContain("admin")

  await page.goto("/#users")
  const legend = page.getByRole("region", { name: "الأدوار وما يسمح به كل دور" })
  for (const role of roles)
    await expect(legend.getByText(role.label_ar, { exact: true })).toBeVisible()

  // The screen reads the server's label instead of its own: the fallback says
  // «مشرف السلامة», the server says «مشرف الموقع», and the server wins.
  const supervisor = roles.find((role) => role.key === "supervisor")
  expect(supervisor?.label_ar).toBe("مشرف الموقع")
  const row = page.getByLabel("دور line.supervisor")
  await expect(row).toHaveValue("supervisor")
  await expect(row.locator("option:checked")).toHaveText("مشرف الموقع")
  await expect(legend.getByText("مشرف السلامة")).toHaveCount(0)
})

test("a role that only the catalogue knows can be assigned through the screen", async ({
  page,
}) => {
  await page.goto("/#users")
  const row = page.getByLabel("دور line.supervisor")
  await row.selectOption("hse")
  const dialog = page.getByRole("dialog")
  await expect(dialog).toContainText("مسؤول السلامة (HSE)")
  await dialog.getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  await expect(page.getByRole("status")).toContainText("مسؤول السلامة (HSE)")

  const users = (await (await page.request.get("/api/v1/auth/users")).json()) as {
    username: string
    role: string
  }[]
  expect(users.find((user) => user.username === "line.supervisor")?.role).toBe("hse")

  // Back to the role the other tests expect, through the API.
  await page.request.patch("/api/v1/auth/users/2", { data: { role: "supervisor" } })
})
