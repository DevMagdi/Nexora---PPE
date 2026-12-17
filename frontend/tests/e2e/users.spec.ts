import { test, expect } from "@playwright/test"
import AxeBuilder from "@axe-core/playwright"
import { mockApi, navigate } from "./fixtures"

// Render at 2x so the Arabic inside a control can be read in the screenshot.
test.use({ deviceScaleFactor: 2 })

const stamp = "2026-12-17T09:00:00Z"

/** The catalogue the API owns. `auditor` does not exist in the console's own code. */
const CATALOGUE = [
  {
    key: "admin",
    label_ar: "مدير النظام",
    label_en: "Administrator",
    description_ar: "يدير الحسابات والمواقع والكاميرات، ويرى كل المواقع.",
  },
  {
    key: "supervisor",
    label_ar: "مشرف السلامة",
    label_en: "Safety supervisor",
    description_ar: "يشغّل المصادر ويعالج التنبيهات داخل المواقع المسموحة له.",
  },
  {
    key: "viewer",
    label_ar: "مشاهد",
    label_en: "Viewer",
    description_ar: "يقرأ الأحداث والتقارير دون أي تغيير.",
  },
  {
    key: "auditor",
    label_ar: "مراجع سجلات",
    label_en: "Records auditor",
    description_ar: "يقرأ سجل الأحداث والأدلة دون تغيير أي إعداد.",
  },
]

const USERS = [
  {
    id: 1,
    username: "site.admin",
    role: "admin",
    site_id: null,
    is_active: true,
    must_change_password: false,
    created_at: stamp,
  },
  {
    id: 2,
    username: "shift.supervisor",
    role: "supervisor",
    site_id: 1,
    is_active: true,
    must_change_password: false,
    created_at: stamp,
  },
  {
    id: 3,
    username: "line.viewer",
    role: "viewer",
    site_id: null,
    is_active: false,
    must_change_password: true,
    created_at: stamp,
  },
]

async function openUsers(
  page: import("@playwright/test").Page,
  options: { users?: unknown[]; catalogue?: unknown[] | null; failLoad?: boolean } = {},
) {
  await mockApi(page)
  await page.route("**/api/v1/auth/roles", async (route) => {
    if (options.catalogue === null)
      return route.fulfill({ status: 404, json: { detail: "Not Found" } })
    return route.fulfill({ json: options.catalogue ?? CATALOGUE })
  })
  // The server state this spec owns, so a successful change is read back like a real one.
  let users = [...(options.users ?? USERS)] as Array<Record<string, unknown>>
  await page.route("**/api/v1/auth/users", async (route) => {
    if (route.request().method() !== "GET") return route.fallback()
    if (options.failLoad) return route.fulfill({ status: 500, json: { detail: "boom" } })
    return route.fulfill({ json: users })
  })
  await page.route("**/api/v1/auth/users/*", async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback()
    const id = Number(new URL(route.request().url()).pathname.split("/").pop())
    const patch = route.request().postDataJSON() as Record<string, unknown>
    users = users.map((user) => (user.id === id ? { ...user, ...patch } : user))
    return route.fulfill({ json: users.find((user) => user.id === id) })
  })
  await page.goto("/")
  await navigate(page, "المستخدمون والأدوار")
}

test("every role the API lists is explained, and a role change is confirmed by name", async ({
  page,
}, info) => {
  if (info.project.name === "desktop") await page.setViewportSize({ width: 1440, height: 1000 })
  await openUsers(page)

  // The catalogue comes from the API: a role the console has never heard of is shown.
  const legend = page.getByRole("region", { name: "الأدوار وما يسمح به كل دور" })
  await expect(legend.getByText("مراجع سجلات")).toBeVisible()
  await expect(legend.getByText("Records auditor")).toBeVisible()
  await expect(
    legend.getByText("يشغّل المصادر ويعالج التنبيهات داخل المواقع المسموحة له."),
  ).toBeVisible()

  await page.screenshot({
    path: `test-results/screenshots/users-${info.project.name}.png`,
    fullPage: true,
  })

  const role = page.getByLabel("دور shift.supervisor")
  await expect(role).toHaveValue("supervisor")
  await role.selectOption("auditor")

  const dialog = page.getByRole("dialog")
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText("shift.supervisor")
  await expect(dialog).toContainText("مشرف السلامة")
  await expect(dialog).toContainText("مراجع سجلات")
  await expect(dialog).toContainText("جلساته الحالية")

  await page.screenshot({
    path: `test-results/screenshots/users-confirm-${info.project.name}.png`,
    fullPage: true,
  })

  // Cancelling leaves the account exactly as the server described it.
  await dialog.getByRole("button", { name: "إلغاء" }).click()
  await expect(dialog).toBeHidden()
  await expect(role).toHaveValue("supervisor")

  await role.selectOption("auditor")
  await page.getByRole("dialog").getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  await expect(page.getByRole("status")).toContainText("تم تغيير دور «shift.supervisor»")
  await expect(role).toHaveValue("auditor")
})

test("a refused change says why in Arabic and leaves the role untouched", async ({ page }) => {
  await openUsers(page)
  await page.route("**/api/v1/auth/users/*", async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback()
    return route.fulfill({
      status: 409,
      json: { detail: "At least one active administrator must remain" },
    })
  })
  const role = page.getByLabel("دور shift.supervisor")
  await role.selectOption("viewer")
  await page.getByRole("dialog").getByRole("button", { name: "تأكيد تغيير الدور" }).click()

  const dialog = page.getByRole("dialog")
  await expect(dialog.getByRole("alert")).toContainText("مدير نشط")
  await page.screenshot({ path: "test-results/screenshots/users-failure.png", fullPage: true })
  await dialog.getByRole("button", { name: "إلغاء" }).click()
  await expect(role).toHaveValue("supervisor")
})

test("an account cannot be changed from the row that owns it", async ({ page }) => {
  await openUsers(page)
  const selfRow = page.locator("tr, article").filter({ hasText: "site.admin" })
  await expect(selfRow).toContainText("حسابك")
  await expect(selfRow.getByRole("button")).toHaveCount(0)
  await expect(selfRow).toContainText("لا يمكن تعديل حسابك من هنا")
})

test("an empty list explains itself instead of showing a blank table", async ({ page }) => {
  await openUsers(page, { users: [] })
  await expect(page.getByRole("heading", { name: "لا توجد حسابات بعد" })).toBeVisible()
  await expect(page.getByRole("button", { name: "إضافة مستخدم" })).toBeVisible()
})

test("a failed load offers a retry rather than an empty table", async ({ page }) => {
  await openUsers(page, { failLoad: true })
  await expect(page.getByRole("alert")).toContainText("تعذّر تحميل البيانات")
  await expect(page.getByRole("button", { name: "إعادة المحاولة" })).toBeVisible()
})

test("the screen has no serious accessibility violations and fits a laptop", async ({
  page,
}, info) => {
  if (info.project.name === "desktop") await page.setViewportSize({ width: 1440, height: 1000 })
  await openUsers(page)
  await expect(page.getByLabel("دور shift.supervisor")).toBeVisible()
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
  ).toBeTruthy()
  const results = await new AxeBuilder({ page }).analyze()
  const serious = results.violations.filter((violation) =>
    ["serious", "critical"].includes(violation.impact ?? ""),
  )
  expect(serious.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
  if (info.project.name === "desktop")
    await page.screenshot({ path: "test-results/screenshots/users-a11y.png", fullPage: true })
})
