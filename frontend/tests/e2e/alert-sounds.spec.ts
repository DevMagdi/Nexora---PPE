import { test, expect } from "@playwright/test"
import AxeBuilder from "@axe-core/playwright"
import { mockApi, navigate } from "./fixtures"

async function openAlerts(page: import("@playwright/test").Page) {
  await page.goto("/")
  await navigate(page, "أصوات التنبيهات")
  await expect(
    page.getByRole("combobox", { name: "صوت بدون خوذة أمان", exact: true }),
  ).toBeVisible()
}

function helmet(page: import("@playwright/test").Page) {
  return page.getByRole("combobox", { name: "صوت بدون خوذة أمان", exact: true })
}
function vest(page: import("@playwright/test").Page) {
  return page.getByRole("combobox", { name: "صوت بدون سترة عاكسة", exact: true })
}
function helmetRow(page: import("@playwright/test").Page) {
  return page.getByRole("row").filter({ hasText: "NO-Hardhat" })
}

test("each alert type has its own sound, and a site or camera override changes one type only", async ({
  page,
}, info) => {
  await mockApi(page)
  await openAlerts(page)

  // 1. Out of the box every alert type has its own sound, and nothing is
  //    editable until it is explicitly customized at the current scope.
  await expect(helmet(page)).toHaveValue("siren")
  await expect(vest(page)).toHaveValue("chime")
  await expect(helmet(page)).toBeDisabled()
  await expect(helmetRow(page)).toContainText("الافتراضي المدمج")

  // 1b. A rule the shipped checkpoint cannot raise is visible but not editable:
  //     nobody configures a sound for an alert that can never fire.
  const glovesRow = page.getByRole("row").filter({ hasText: "NO-Gloves" })
  await expect(glovesRow).toContainText("غير مدعوم")
  await expect(
    glovesRow.getByRole("combobox", { name: "صوت بدون قفازات عمل", exact: true }),
  ).toBeDisabled()
  await expect(glovesRow).toContainText("الوزن الحالي لا يصدّر هذه الفئة")
  await expect(glovesRow.getByRole("button", { name: "تخصيص هنا" })).toHaveCount(0)

  // 2. Tenant default: the helmet gets a new sound, the vest keeps its own.
  await helmetRow(page).getByRole("button", { name: "تخصيص هنا" }).click()
  await expect(helmet(page)).toBeEnabled()
  await helmet(page).selectOption("beep")
  await expect(helmet(page)).toHaveValue("beep")
  await expect(helmetRow(page)).toContainText("افتراضي المنصة")
  await expect(vest(page)).toHaveValue("chime")

  // 3. Site override: inherited from the tenant default until this site
  //    chooses its own sound.
  await page.getByRole("button", { name: "موقع", exact: true }).click()
  await expect(helmet(page)).toHaveValue("beep")
  await expect(helmetRow(page)).toContainText("افتراضي المنصة")
  await helmetRow(page).getByRole("button", { name: "تخصيص هنا" }).click()
  await helmet(page).selectOption("pulse")
  await expect(helmet(page)).toHaveValue("pulse")
  await expect(helmetRow(page)).toContainText("تخصيص الموقع")
  await expect(vest(page)).toHaveValue("chime")

  // 4. Camera override: the deepest scope wins, and it can silence this one
  //    camera without touching the site or the other alert types.
  await page.getByRole("button", { name: "كاميرا", exact: true }).click()
  await expect(helmet(page)).toHaveValue("pulse")
  await expect(helmetRow(page)).toContainText("تخصيص الموقع")
  await helmetRow(page).getByRole("button", { name: "تخصيص هنا" }).click()
  await helmet(page).selectOption("alarm")
  await expect(helmetRow(page)).toContainText("تخصيص الكاميرا")
  await helmetRow(page).getByRole("button", { name: "كتم", exact: true }).click()
  await expect(helmetRow(page)).toContainText("مكتوم")
  await expect(vest(page)).toHaveValue("chime")
  await expect(vest(page)).toBeDisabled()

  // The confirmation toast would sit on top of the last row in the capture.
  await page.getByRole("button", { name: "إغلاق الإشعار" }).click()
  await expect(page.getByRole("status")).toHaveCount(0)
  // Interactions scroll the wide table to the acted-on column; the capture
  // should show the table from its start.
  await page.evaluate(() => {
    document
      .querySelectorAll<HTMLElement>(".overflow-x-auto")
      .forEach((element) => element.scrollTo({ left: 0 }))
  })
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({
    path: `test-results/screenshots/alert-sounds-${info.project.name}.png`,
    fullPage: true,
  })
})

test("the sound gate is explicit, remembered and accessible", async ({ page }) => {
  await mockApi(page)
  await openAlerts(page)

  await expect(page.getByRole("heading", { name: "تنبيهات الصوت مكتومة" })).toBeVisible()
  await page.getByRole("button", { name: "تشغيل الإنذارات" }).click()
  await expect(
    page.getByRole("heading", { name: "تنبيهات الصوت مفعّلة في هذا المتصفح" }),
  ).toBeVisible()
  await expect(page.getByRole("button", { name: "تنبيهات الصوت مفعّلة، اضغط للكتم" })).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem("mantik.alert-sounds.audio"))).toBe("on")

  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
})
