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
    const method = route.request().method()
    if (method === "POST") {
      const body = route.request().postDataJSON() as Record<string, unknown>
      const created = {
        id: users.length + 1,
        is_active: true,
        must_change_password: true,
        created_at: stamp,
        site_id: null,
        ...body,
      }
      // The fixture the screen reads is this array, so a created account is visible to it.
      users = [...users, created]
      return route.fulfill({
        status: 201,
        json: { ...created, initial_password: "Temp!2026-Site" },
      })
    }
    if (method !== "GET") return route.fallback()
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

// This stubs a catalogue the backend has not shipped yet: it is the contract test for the
// day /auth/roles exists. The case that runs today is the 404 fallback, tested below.
test("a catalogue the API sends is explained, and a role change is confirmed by name", async ({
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
  await expect(role).toHaveValue(USERS[1].role)
  await role.selectOption(CATALOGUE[3].key)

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
  await expect(role).toHaveValue(USERS[1].role)

  await role.selectOption(CATALOGUE[3].key)
  await page.getByRole("dialog").getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  await expect(page.getByRole("status")).toContainText("تم تغيير دور «shift.supervisor»")
  await expect(role).toHaveValue(CATALOGUE[3].key)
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
  await role.selectOption(CATALOGUE[2].key)
  await page.getByRole("dialog").getByRole("button", { name: "تأكيد تغيير الدور" }).click()

  const dialog = page.getByRole("dialog")
  await expect(dialog.getByRole("alert")).toContainText("مدير نشط")
  // The row is not left showing a role the server refused.
  await expect(role).toHaveValue(USERS[1].role)
  await page.screenshot({ path: "test-results/screenshots/users-failure.png", fullPage: true })
  await dialog.getByRole("button", { name: "إلغاء" }).click()
  await expect(role).toHaveValue(USERS[1].role)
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

test("no cell in the table clips its own content", async ({ page }, info) => {
  if (info.project.name !== "desktop") test.skip()
  await page.setViewportSize({ width: 1440, height: 1000 })
  await openUsers(page)
  const measure = () =>
    page.evaluate(() => {
      const table = document.querySelector(".event-table") as HTMLTableElement
      const panel = table.parentElement as HTMLElement
      const bounds = panel.getBoundingClientRect()
      const outside: string[] = []
      // Measure the painted text, not the cell: a nowrap sentence spills past its cell and is
      // then cut by the panel's own edge, which is exactly how the self-row line was lost.
      for (const cell of table.querySelectorAll("td, th")) {
        const range = document.createRange()
        range.selectNodeContents(cell)
        for (const rect of range.getClientRects()) {
          if (rect.width === 0) continue
          if (rect.left < bounds.left - 1 || rect.right > bounds.right + 1)
            outside.push(`${cell.tagName}: ${(cell.textContent ?? "").trim().slice(0, 40)}`)
        }
      }
      return {
        outside: [...new Set(outside)],
        tableWidth: table.scrollWidth,
        panelWidth: panel.clientWidth,
      }
    })
  const overflow = await measure()
  expect(overflow.outside).toEqual([])
  expect(overflow.tableWidth).toBeLessThanOrEqual(overflow.panelWidth)

  // The sentence that explains the self row is the one that used to be cut, so it must be
  // allowed to wrap rather than run past the column.
  const noteWraps = await page.evaluate(() => {
    const note = [...document.querySelectorAll(".event-table td p")].find((element) =>
      (element.textContent ?? "").includes("لا يمكن تعديل"),
    )
    if (!note) return null
    const style = getComputedStyle(note)
    return { whiteSpace: style.whiteSpace, width: note.getBoundingClientRect().width }
  })
  expect(noteWraps?.whiteSpace).toBe("normal")
  expect(noteWraps?.width ?? 0).toBeGreaterThan(0)
})

test("a role the catalogue does not list is still shown as that role", async ({ page }) => {
  await openUsers(page, {
    catalogue: null,
    users: [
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
        username: "records.auditor",
        role: "auditor",
        site_id: null,
        is_active: true,
        must_change_password: false,
        created_at: stamp,
      },
    ],
  })
  const role = page.getByLabel("دور records.auditor")
  await expect(role).toHaveValue(CATALOGUE[3].key)
  await expect(role).toContainText(CATALOGUE[3].key)
})

test("a change in flight cannot be dismissed by the backdrop or Escape", async ({ page }) => {
  await openUsers(page)
  await page.route("**/api/v1/auth/users/*", async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback()
    await new Promise((resolve) => setTimeout(resolve, 2500))
    return route.fulfill({ json: { ...USERS[1], role: "viewer" } })
  })
  await page.getByLabel("دور shift.supervisor").selectOption("viewer")
  const dialog = page.getByRole("dialog")
  await dialog.getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  await expect(dialog.getByRole("button", { name: "تأكيد تغيير الدور" })).toBeDisabled()

  await page.keyboard.press("Escape")
  await page.mouse.click(8, 8)
  await expect(dialog).toBeVisible()

  await expect(page.getByRole("status")).toContainText("تم تغيير دور «shift.supervisor»")
  await expect(dialog).toBeHidden()
})

test("resizing across the table/card breakpoint keeps an open form and what was typed", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await openUsers(page)
  await page.getByRole("button", { name: "إضافة مستخدم" }).click()
  await page.getByLabel("اسم المستخدم", { exact: true }).fill("shift.viewer")
  await page.setViewportSize({ width: 600, height: 900 })
  await expect(page.getByRole("dialog")).toBeVisible()
  await expect(page.getByLabel("اسم المستخدم", { exact: true })).toHaveValue("shift.viewer")
  await page.setViewportSize({ width: 1440, height: 1000 })
  await expect(page.getByLabel("اسم المستخدم", { exact: true })).toHaveValue("shift.viewer")
})

test("the create form does not choose a role for you", async ({ page }) => {
  await openUsers(page)
  await page.getByRole("button", { name: "إضافة مستخدم" }).click()
  const dialog = page.getByRole("dialog")
  const role = dialog.getByLabel("الدور", { exact: true })
  // The list is ordered by the server's level, and the least senior role on the installation is
  // a service account: a default taken from the top of it creates a machine identity for whoever
  // presses the button without reading.
  await expect(role).toHaveValue("")
  await expect(dialog.getByRole("option", { name: "اختر الدور" })).toHaveCount(1)
  const submit = page.getByRole("button", { name: "إصدار الحساب" })
  await expect(submit).toBeDisabled()
  await page.getByLabel("اسم المستخدم", { exact: true }).fill("shift.viewer")
  await expect(submit).toBeDisabled()
  await role.selectOption(CATALOGUE[2].key)
  await expect(submit).toBeEnabled()
})

test("one confirmation sends exactly one request even if it is clicked twice", async ({ page }) => {
  await openUsers(page)
  let patches = 0
  page.on("request", (request) => {
    if (request.method() === "PATCH") patches += 1
  })
  await page.route("**/api/v1/auth/users/*", async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback()
    await new Promise((resolve) => setTimeout(resolve, 1500))
    const patch = route.request().postDataJSON() as Record<string, unknown>
    return route.fulfill({ json: { ...USERS[1], ...patch } })
  })
  await page.getByLabel("دور shift.supervisor").selectOption("viewer")
  const confirm = page.getByRole("dialog").getByRole("button", { name: "تأكيد تغيير الدور" })
  await confirm.click()
  await expect(confirm).toBeDisabled()
  await confirm.click({ force: true }).catch(() => undefined)
  await expect(page.getByRole("status")).toContainText("تم تغيير دور")
  expect(patches).toBe(1)
})

test("the username limits hold on both sides without reaching the server", async ({ page }) => {
  await openUsers(page)
  let posts = 0
  page.on("request", (request) => {
    if (request.method() === "POST") posts += 1
  })
  await page.getByRole("button", { name: "إضافة مستخدم" }).click()
  // A role, because the form no longer picks one: the limits under test are the username's.
  await page.getByRole("dialog").getByLabel("الدور", { exact: true }).selectOption("viewer")
  const field = page.getByLabel("اسم المستخدم", { exact: true })
  const submit = page.getByRole("button", { name: "إصدار الحساب" })

  await field.fill("ab")
  await submit.click()
  await expect(page.getByRole("dialog")).toBeVisible()
  expect(posts).toBe(0)

  await field.fill("bad name")
  await submit.click()
  expect(posts).toBe(0)

  await field.fill("a".repeat(101))
  await expect(field).toHaveValue("a".repeat(100))
  await submit.click()
  await expect(page.getByRole("heading", { name: "بيانات الدخول المؤقتة" })).toBeVisible()
  expect(posts).toBe(1)
})

test("a role revoked mid-flow is reported in Arabic and changes nothing", async ({ page }) => {
  await openUsers(page)
  await page.route("**/api/v1/auth/users/*", async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback()
    return route.fulfill({ status: 403, json: { detail: "Forbidden" } })
  })
  const role = page.getByLabel("دور shift.supervisor")
  await role.selectOption(CATALOGUE[2].key)
  await page.getByRole("dialog").getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  const dialog = page.getByRole("dialog")
  await expect(dialog.getByRole("alert")).toContainText("مدير نظام")
  await expect(dialog).toBeVisible()
  await expect(role).toHaveValue(USERS[1].role)
  await expect(page.getByRole("status")).toHaveCount(0)
})

test("an expired session mid-action never looks like a successful change", async ({ page }) => {
  await openUsers(page)
  await page.route("**/api/v1/auth/users/*", async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback()
    return route.fulfill({ status: 401, json: { detail: "Not authenticated" } })
  })
  await page.getByLabel("دور shift.supervisor").selectOption("viewer")
  await page.getByRole("dialog").getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  const dialog = page.getByRole("dialog")
  await expect(dialog.getByRole("alert")).toContainText("انتهت الجلسة")
  await expect(page.getByRole("status")).toHaveCount(0)
  await expect(dialog).toBeVisible()
})

test("a refused request can be retried and succeeds the second time", async ({ page }) => {
  await openUsers(page)
  let attempts = 0
  await page.route("**/api/v1/auth/users/*", async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback()
    attempts += 1
    if (attempts === 1) return route.fulfill({ status: 500, json: { detail: "boom" } })
    const patch = route.request().postDataJSON() as Record<string, unknown>
    return route.fulfill({ json: { ...USERS[1], ...patch } })
  })
  const role = page.getByLabel("دور shift.supervisor")
  await role.selectOption(CATALOGUE[2].key)
  const dialog = page.getByRole("dialog")
  await dialog.getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  await expect(dialog.getByRole("alert")).toContainText("تعذّر الاتصال بالخادم")
  await dialog.getByRole("button", { name: "تأكيد تغيير الدور" }).click()
  await expect(page.getByRole("status")).toContainText("تم تغيير دور")
  await expect(dialog).toBeHidden()
  expect(attempts).toBe(2)
})

test("a body that is not a list is reported as a broken answer, not as no accounts", async ({
  page,
}) => {
  await openUsers(page)
  await page.route("**/api/v1/auth/users", async (route) => {
    if (route.request().method() !== "GET") return route.fallback()
    return route.fulfill({ json: { detail: "truncated" } })
  })
  await page.getByRole("button", { name: "تحديث البيانات" }).click()
  await expect(page.getByRole("alert")).toContainText("الرد ليس قائمة حسابات")
  await expect(page.getByRole("heading", { name: "لا توجد حسابات بعد" })).toHaveCount(0)
})

test("a created account is a row the table reads back, with the role and scope submitted", async ({
  page,
}) => {
  await openUsers(page)
  await page.getByRole("button", { name: "إضافة مستخدم" }).click()
  await page.getByLabel("اسم المستخدم", { exact: true }).fill("shift.viewer")
  await page.getByLabel("الدور", { exact: true }).selectOption("viewer")
  await page.getByLabel("نطاق الحساب").selectOption("1")
  await page.getByRole("button", { name: "إصدار الحساب" }).click()
  await expect(page.getByRole("heading", { name: "بيانات الدخول المؤقتة" })).toBeVisible()
  await expect(page.getByRole("dialog")).toContainText("مشاهد")
  await page.getByRole("button", { name: "تم تسليم البيانات بأمان" }).click()

  await page.reload()
  await expect(page.getByText("shift.viewer", { exact: true })).toBeVisible()
  await expect(page.getByLabel("دور shift.viewer")).toHaveValue("viewer")
  await expect(page.getByLabel("نطاق shift.viewer")).toHaveValue("1")
})

test("a catalogue that answers with something other than a list is reported, not rendered", async ({
  page,
}) => {
  await openUsers(page, { catalogue: "<html>oops</html>" })
  // The screen says the answer was unreadable and offers no roles, rather than quietly serving
  // a remembered list under a name the server does not use.
  await expect(page.getByText("تعذّر تحميل قائمة الأدوار")).toBeVisible()
  const legend = page.getByRole("region", { name: "الأدوار وما يسمح به كل دور" })
  await expect(legend.getByText("مدير النظام", { exact: true })).toHaveCount(0)
  // The row keeps the role it already had, and the select offers nothing to change it to.
  await expect(page.getByLabel("دور shift.supervisor")).toHaveValue("supervisor")
  await expect(page.getByLabel("دور shift.supervisor")).toBeDisabled()
  // The stale name is nowhere on the screen: the server's name is the only one.
  await expect(page.getByText("مشرف السلامة")).toHaveCount(0)
})

test("a confined account still reads as confined when the site list is unavailable", async ({
  page,
}) => {
  await mockApi(page)
  // A fresh install has no sites yet; the account is still confined to one that exists.
  await page.route("**/api/v1/sites", (route) => route.fulfill({ json: [] }))
  await page.route("**/api/v1/auth/users", async (route) => {
    if (route.request().method() !== "GET") return route.fallback()
    return route.fulfill({
      json: [
        ...USERS,
        {
          id: 9,
          username: "site.scoped",
          role: "viewer",
          site_id: 2,
          is_active: true,
          must_change_password: false,
          created_at: stamp,
        },
      ],
    })
  })
  await page.goto("/")
  await navigate(page, "المستخدمون والأدوار")

  const scope = page.getByLabel("نطاق site.scoped")
  await expect(scope).toHaveValue("2")
  await expect(scope.locator("option:checked")).toHaveText("موقع رقم 2")
  await expect(scope.locator("option:checked")).not.toHaveText("كل المواقع")
})

test("the top bar asks for the catalogue once, not once per screen", async ({ page }) => {
  // The top bar renders above the content, not inside a router outlet, so it mounts once for
  // the session. This pins that: three navigations, one request, shared with the users screen
  // by the query cache. If the bar ever moves inside an outlet this fails instead of quietly
  // costing a round trip on every click.
  const asked: string[] = []
  await mockApi(page)
  page.on("request", (request) => {
    if (request.url().includes("/auth/roles")) asked.push(request.url())
  })
  await page.goto("/")
  await navigate(page, "المصانع والمواقع")
  await navigate(page, "المستخدمون والأدوار")
  await navigate(page, "نظرة عامة")
  await page.waitForTimeout(500)
  expect(asked).toHaveLength(1)
})
