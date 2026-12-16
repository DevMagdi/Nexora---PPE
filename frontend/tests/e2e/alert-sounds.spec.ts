import { test, expect } from "@playwright/test"
import AxeBuilder from "@axe-core/playwright"
import { mockApi, navigate } from "./fixtures"

async function openAlerts(page: import("@playwright/test").Page) {
  await page.goto("/")
  await navigate(page, "أصوات التنبيهات")
  await expect(soundButton(page, "بدون خوذة أمان")).toBeVisible()
}

function soundButton(page: import("@playwright/test").Page, alertLabel: string) {
  return page.getByRole("button", { name: `صوت ${alertLabel}`, exact: true })
}

async function pick(page: import("@playwright/test").Page, alertLabel: string, sound: string) {
  await soundButton(page, alertLabel).click()
  const dialog = page.getByRole("dialog")
  await expect(dialog).toBeVisible()
  await dialog.getByRole("button", { name: sound, exact: true }).click()
  await expect(dialog).toBeHidden()
}

function row(page: import("@playwright/test").Page, alertKey: string) {
  return page.getByRole("row").filter({ hasText: alertKey })
}

test("each alert type has its own sound, and a site or camera override changes one type only", async ({
  page,
}, info) => {
  await mockApi(page)
  await openAlerts(page)

  // 1. Out of the box every alert type has its own sound, nothing is editable
  //    until it is customized, and the inherited source is written out.
  await expect(soundButton(page, "بدون خوذة أمان")).toContainText("إنذار صاعد")
  await expect(soundButton(page, "بدون سترة عاكسة")).toContainText("نغمة صاعدة")
  await expect(soundButton(page, "بدون خوذة أمان")).toBeDisabled()
  await expect(row(page, "NO-Hardhat")).toContainText("الافتراضي المدمج")
  await expect(row(page, "NO-Hardhat")).toContainText("لم يُخصَّص بعد")

  // 1b. A rule the shipped checkpoint cannot raise is visible but not editable.
  const gloves = row(page, "NO-Gloves")
  await expect(gloves).toContainText("غير مدعوم")
  await expect(soundButton(page, "بدون قفازات عمل")).toBeDisabled()
  await expect(gloves).toContainText("الوزن الحالي لا يصدّر هذه الفئة")
  await expect(gloves.getByRole("button", { name: "تخصيص هنا" })).toHaveCount(0)

  // 2. Tenant default: the helmet gets a new sound, the vest keeps its own.
  await row(page, "NO-Hardhat").getByRole("button", { name: "تخصيص هنا" }).click()
  await expect(soundButton(page, "بدون خوذة أمان")).toBeEnabled()
  await pick(page, "بدون خوذة أمان", "صفير ثلاثي")
  await expect(soundButton(page, "بدون خوذة أمان")).toContainText("صفير ثلاثي")
  await expect(row(page, "NO-Hardhat")).toContainText("مخصّص هنا")
  await expect(soundButton(page, "بدون سترة عاكسة")).toContainText("نغمة صاعدة")

  // 3. Site override: inherited from the tenant default until this site chooses.
  await page.getByRole("button", { name: "موقع", exact: true }).click()
  await expect(soundButton(page, "بدون خوذة أمان")).toContainText("صفير ثلاثي")
  await expect(row(page, "NO-Hardhat")).toContainText("موروث من افتراضي المنصة")
  await row(page, "NO-Hardhat").getByRole("button", { name: "تخصيص هنا" }).click()
  await pick(page, "بدون خوذة أمان", "نبض منخفض")
  await expect(soundButton(page, "بدون خوذة أمان")).toContainText("نبض منخفض")
  await expect(row(page, "NO-Hardhat")).toContainText("مخصّص هنا")
  await expect(soundButton(page, "بدون سترة عاكسة")).toContainText("نغمة صاعدة")

  // 4. Camera override: the deepest scope wins and can silence one camera.
  await page.getByRole("button", { name: "كاميرا", exact: true }).click()
  await expect(soundButton(page, "بدون خوذة أمان")).toContainText("نبض منخفض")
  await expect(row(page, "NO-Hardhat")).toContainText("موروث من تخصيص الموقع")
  await expect(row(page, "NO-Hardhat")).toContainText("مصنع المنطقة الصناعية")
  await row(page, "NO-Hardhat").getByRole("button", { name: "تخصيص هنا" }).click()
  await pick(page, "بدون خوذة أمان", "إنذار متناوب")
  await expect(row(page, "NO-Hardhat")).toContainText("مخصّص هنا")
  await row(page, "NO-Hardhat").getByRole("button", { name: "كتم", exact: true }).click()
  await expect(row(page, "NO-Hardhat")).toContainText("مكتوم")
  await expect(soundButton(page, "بدون سترة عاكسة")).toContainText("نغمة صاعدة")
  await expect(soundButton(page, "بدون سترة عاكسة")).toBeDisabled()

  // The confirmation toast would sit on top of the last row in the capture.
  await page.getByRole("button", { name: "إغلاق الإشعار" }).click()
  await expect(page.getByRole("status")).toHaveCount(0)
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

test("the sound picker lists every sound with a description and a preview", async ({
  page,
}, info) => {
  await mockApi(page)
  await openAlerts(page)
  await row(page, "NO-Hardhat").getByRole("button", { name: "تخصيص هنا" }).click()
  await soundButton(page, "بدون خوذة أمان").click()
  const dialog = page.getByRole("dialog")
  await expect(dialog).toBeVisible()
  for (const sound of ["نغمة صاعدة", "صفير ثلاثي", "إنذار صاعد", "نبض منخفض", "إنذار متناوب"])
    await expect(dialog.getByRole("button", { name: sound, exact: true })).toBeVisible()
  await expect(dialog).toContainText("ثلاث صفرات قصيرة متساوية")
  await expect(dialog.getByRole("button", { name: "معاينة إنذار صاعد" })).toBeVisible()
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({
    path: `test-results/screenshots/alert-sound-picker-${info.project.name}.png`,
  })
  await page.keyboard.press("Escape")
  await expect(dialog).toBeHidden()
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
