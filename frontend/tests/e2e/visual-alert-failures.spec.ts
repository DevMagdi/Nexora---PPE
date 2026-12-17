import { expect, test } from "@playwright/test"

test.use({ deviceScaleFactor: 2 })
import { mockApi } from "./fixtures"

const FAILURES = {
  can_deliver: true,
  configured_channels: ["telegram"],
  delivery_message: null,
  delivery_summary: "التنبيهات تصل عبر قناة واحدة: تلجرام.",
  last_7_days: 3,
  previous_7_days: 1,
  recent: [
    {
      id: 91,
      handler_type: "whatsapp",
      code: "no_template_for_language",
      detail: "24 hours passed and no approved template in this language",
      sent_at: "2026-12-17T06:12:00",
      violation_id: 1043,
      camera: "ساحة التحميل",
    },
    {
      id: 90,
      handler_type: "telegram",
      code: "chat_not_found",
      detail: "chat not found",
      sent_at: "2026-12-17T05:40:00",
      violation_id: 1042,
      camera: "بوابة خط التعبئة",
    },
  ],
  by_handler: { whatsapp: 2, telegram: 1 },
}

test("a failed alert is visible on the page a supervisor opens", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await mockApi(page)
  await page.route("**/api/v1/alerts/failures", async (route) => {
    await route.fulfill({ json: FAILURES })
  })
  await page.goto("/")
  await expect(page.getByText("3 تنبيهات لم تُرسل في آخر 7 أيام")).toBeVisible()
  // The reason in Arabic, not the channel's English and not a raw key.
  await expect(page.getByText(/لا توجد رسالة معتمدة بهذه اللغة/)).toBeVisible()
  await expect(page.getByText(/24 hours passed/)).toHaveCount(0)
  // The list is shorter than the count, and says so.
  await expect(page.getByText("يُعرض 2 من 3")).toBeVisible()
  // Two Latin numerals joined by a slash reverse inside RTL and read as an impossible fraction,
  // so the running-of-total card joins them with a word instead.
  await expect(page.getByText(/\d+ \/ \d+/)).toHaveCount(0)
  await expect(page.getByText(/من 1/)).toBeVisible()
  await expect(page.getByText("ساحة التحميل")).toBeVisible()
  // The one configured channel is counted in Arabic and named, so a failure on the second
  // channel is not mistaken for a site where nothing reaches anyone.
  await expect(page.getByText("التنبيهات تصل عبر قناة واحدة: تلجرام.")).toBeVisible()
  await page.waitForTimeout(400)
  await page.screenshot({ path: "/tmp/vis/alert-failures.png", fullPage: false })
})

test("an installation that cannot alert anybody says so instead of looking calm", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await mockApi(page)
  await page.route("**/api/v1/alerts/failures", async (route) => {
    await route.fulfill({
      json: {
        can_deliver: false,
        configured_channels: [],
        delivery_message:
          "لا توجد قناة تنبيه مهيّأة: التنبيهات لن تصل إلى أي شخص. اضبط بوت تلجرام (TELEGRAM_BOT_TOKEN وTELEGRAM_CHAT_ID) أو قناة أخرى قبل التشغيل.",
        last_7_days: 0,
        previous_7_days: 0,
        recent: [],
        by_handler: {},
      },
    })
  })
  await page.goto("/")
  await expect(page.getByText("التنبيهات لا تصل إلى أي شخص")).toBeVisible()
  await expect(page.getByText(/لا توجد قناة تنبيه مهيّأة/)).toBeVisible()
  await page.screenshot({ path: "/tmp/vis/no-channel.png", fullPage: false })
})
