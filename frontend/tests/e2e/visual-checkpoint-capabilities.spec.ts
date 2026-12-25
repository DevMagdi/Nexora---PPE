import { expect, test } from "@playwright/test"

test.use({ deviceScaleFactor: 2 })

import { mockApi, navigate } from "./fixtures"

/**
 * The checkpoint's limits have to be visible, not merely computed.
 *
 * The server answers which rules the loaded weights cannot raise; these shots are the proof
 * that a person sees it in the four places it matters: the rule picker before saving, the
 * toast after saving, the camera card, and the live counters that would otherwise show a
 * zero a supervisor reads as "no violations".
 */
test("a rule the weights cannot raise is visible where the operator saved it", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 1100 })
  // The rules these weights cannot raise, named once: the count below is this list's length.
  const unreachable = ["gloves", "boots", "goggles"]
  await mockApi(page, { checkpointRules: unreachable })
  await page.goto("/")
  await page.evaluate(() => document.fonts.ready)

  await navigate(page, "إدارة الكاميرات")
  await page.getByRole("button", { name: "إضافة كاميرا", exact: true }).click()
  await page.getByLabel("اسم الكاميرا", { exact: true }).fill("بوابة الساحة الشمالية")
  await page.getByLabel("المصنع أو الموقع", { exact: true }).selectOption("1")
  await page.getByLabel("نوع المصدر").selectOption("rtsp")
  await page.getByLabel("رابط RTSP").fill("rtsp://192.168.10.31/live")
  // Enable a rule these weights cannot raise, alongside two they can.
  const dialog = page.getByRole("dialog")
  await dialog.getByRole("checkbox", { name: /قفازات عمل/ }).check()
  await dialog.getByRole("checkbox", { name: /حذاء أمان/ }).check()

  // Before saving: the picker itself marks the rule as display-only.
  await expect(dialog.getByText("عرض فقط").first()).toBeVisible()
  await page.screenshot({
    path: `test-results/screenshots/checkpoint-form-${info.project.name}.png`,
    fullPage: true,
  })

  await dialog.getByRole("button", { name: "إضافة الكاميرا", exact: true }).click()

  // After saving: the toast names the rules these weights cannot raise.
  const toast = page.getByText(/لا يمكن للوزن المُحمّل إطلاق تنبيه لها/)
  await expect(toast).toBeVisible()
  await page.screenshot({
    path: `test-results/screenshots/checkpoint-save-toast-${info.project.name}.png`,
    fullPage: true,
  })

  // And the card keeps saying it after the toast is gone, so the shot shows the card
  // rather than a second picture of the toast.
  await expect(toast).toBeHidden({ timeout: 20000 })
  await expect(page.getByText(/لا تنبيه من الوزن المُحمّل لهذه القواعد/).first()).toBeVisible()
  await page.screenshot({
    path: `test-results/screenshots/checkpoint-camera-card-${info.project.name}.png`,
    fullPage: true,
  })

  // The live counters: a rule that cannot fire says so instead of showing a zero.
  await navigate(page, "المراقبة المباشرة")
  const markers = page.locator(".stat-row").getByText("لا يعمل مع هذا الوزن")
  await expect(markers).toHaveCount(unreachable.length)
  await page.screenshot({
    path: `test-results/screenshots/checkpoint-live-counters-${info.project.name}.png`,
    fullPage: true,
  })
})
