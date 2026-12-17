import { expect, test } from "@playwright/test"

test.use({ deviceScaleFactor: 2 })
import { mockApi } from "./fixtures"

const FAILURES = {
  can_deliver: true,
  configured_channels: ["telegram"],
  delivery_message: null,
  delivery_summary: "التنبيهات تصل عبر قناة واحدة: تلجرام.",
  unattributed_count: 0,
  last_7_days: 3,
  previous_7_days: 1,
  recent: [
    {
      id: 91,
      handler_type: "whatsapp",
      channel: "واتساب",
      code: "no_template_for_language",
      detail: "24 hours passed and no approved template in this language",
      sent_at: "2026-12-17T06:12:00",
      violation_id: 1043,
      camera: "كاميرا 4: ساحة التحميل",
    },
    {
      id: 90,
      handler_type: "telegram",
      channel: "تلجرام",
      code: "chat_not_found",
      detail: "chat not found",
      sent_at: "2026-12-17T05:40:00",
      violation_id: 1042,
      camera: "كاميرا 2: بوابة خط التعبئة",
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
  await expect(page.getByText("يُعرض تنبيهان من 3 في هذه القائمة؛ الأحدث أولًا.")).toBeVisible()
  // The channel row is a name a supervisor reads, not the lowercase key behind it.
  await expect(page.getByText("واتساب", { exact: true })).toBeVisible()
  await expect(page.getByText("whatsapp", { exact: true })).toHaveCount(0)
  // Two Latin numerals joined by a slash reverse inside RTL and read as an impossible fraction,
  // so the running-of-total card joins them with a word instead.
  await expect(page.getByText(/\d+ \/ \d+/)).toHaveCount(0)
  await expect(page.getByText(/من 1/)).toBeVisible()
  await expect(page.getByText("كاميرا 4: ساحة التحميل")).toBeVisible()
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

test("two missed alerts and twelve are counted the way Arabic counts them", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await mockApi(page)
  // Two takes the dual with a dual verb. The old panel wrote "2 تنبيهات لم تُرسل".
  await page.route("**/api/v1/alerts/failures", async (route) => {
    await route.fulfill({ json: { ...FAILURES, last_7_days: 2, previous_7_days: 0 } })
  })
  await page.goto("/")
  await expect(page.getByText("تنبيهان لم يُرسلا في آخر 7 أيام")).toBeVisible()
  await expect(page.getByText(/2 تنبيهات لم تُرسل/)).toHaveCount(0)

  // Twelve takes the singular accusative, and the sentence about the week before carries its
  // noun instead of ending on a bare number.
  await page.unroute("**/api/v1/alerts/failures")
  await page.route("**/api/v1/alerts/failures", async (route) => {
    await route.fulfill({ json: { ...FAILURES, last_7_days: 12, previous_7_days: 3 } })
  })
  await page.reload()
  await expect(page.getByText("12 تنبيهًا لم يُرسل في آخر 7 أيام")).toBeVisible()
  await expect(page.getByText(/كانت 3 تنبيهات في الأسبوع السابق/)).toBeVisible()
  await expect(page.getByText(/12 تنبيهات لم تُرسل/)).toHaveCount(0)
  await page.waitForTimeout(300)
  await page.screenshot({ path: "/tmp/vis/alert-failures-12.png", fullPage: false })
})

test("a confined account is told why a row with no site is in its list", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await mockApi(page)
  await page.route("**/api/v1/alerts/failures", async (route) => {
    await route.fulfill({
      json: {
        ...FAILURES,
        recent: [
          {
            id: 92,
            handler_type: "queue",
            channel: "طابور التنبيهات",
            code: "alert_queue_full",
            detail: "Alert queue full; dispatch dropped",
            sent_at: "2026-12-17T06:30:00",
            violation_id: null,
            camera: null,
          },
          ...FAILURES.recent,
        ],
        unattributed_count: 1,
      },
    })
  })
  await page.goto("/")
  await expect(page.getByText(/لا تحمل موقعًا، فتُعرض لكل حساب/)).toBeVisible()
  // The row is a handler that can actually produce an unattributed failure, and its name comes
  // from the backend: "queue" or "db" rendered raw is the defect this asserts against.
  await expect(page.getByText("طابور التنبيهات", { exact: true })).toBeVisible()
  await expect(page.getByText("queue", { exact: true })).toHaveCount(0)
  await page.waitForTimeout(300)
  await page.screenshot({ path: "/tmp/vis/alert-failures-unattributed.png", fullPage: false })
})

test("an account that may not read failures never asks for them", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  const asked: string[] = []
  await mockApi(page, { role: "viewer" })
  page.on("request", (request) => {
    if (request.url().includes("/alerts/failures")) asked.push(request.url())
  })
  await page.goto("/")
  await page.waitForTimeout(1200)
  // A 403 on load and every sixty seconds is noise a viewer cannot act on.
  expect(asked).toEqual([])
})
