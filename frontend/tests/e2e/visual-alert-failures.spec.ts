import { expect, test } from "@playwright/test"

test.use({ deviceScaleFactor: 2 })
import { mockApi } from "./fixtures"

const FAILURES = {
  last_7_days: 3,
  previous_7_days: 1,
  recent: [
    {
      id: 91,
      handler_type: "whatsapp",
      reason: "24 hours passed and no approved template in this language",
      sent_at: "2026-12-17T06:12:00",
      violation_id: 1043,
      camera: "ساحة التحميل",
    },
    {
      id: 90,
      handler_type: "telegram",
      reason: "chat not found",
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
  // The reason the handler gave, not "see the logs".
  await expect(
    page.getByText("24 hours passed and no approved template in this language"),
  ).toBeVisible()
  await expect(page.getByText("ساحة التحميل")).toBeVisible()
  await page.waitForTimeout(400)
  await page.screenshot({ path: "/tmp/vis/alert-failures.png", fullPage: false })
})
