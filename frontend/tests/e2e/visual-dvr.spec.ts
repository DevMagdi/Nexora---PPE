import { test } from "@playwright/test"

// Render at 2x so a screenshot can be read and cropped without guessing at 10px digits.
test.use({ deviceScaleFactor: 2 })
import { mockApi } from "./fixtures"

const stamp = "2026-12-17T00:10:00Z"

const CAMERA = {
  id: 1,
  name: "بوابة خط التعبئة",
  source_type: "dvr",
  source_uri: "rtsp://192.168.10.40:554/…",
  site_id: 1,
  enabled_classes: ["helmet", "vest"],
  is_active: true,
  is_running: true,
  connection_status: "running",
  last_error: null,
  device_index: null,
  port: 554,
  auth_mode: "basic",
  onvif_device_uri: null,
  dvr_vendor: "hikvision",
  dvr_channel: 2,
  dvr_stream: "main",
  zones_stale: true,
  health: {
    state: "degraded",
    reasons: [
      "تغيّرت زاوية التصوير: المناطق المرسومة تحتاج تأكيدًا قبل احتساب المخالفات.",
      "دقة الفيديو 640×360 أقل من المطلوب؛ استخدم البث الرئيسي.",
      "ساعة الجهاز متأخرة عن ساعة الخادم بـ 3 دقائق و12 ثانية؛ اضبط ساعة الـDVR.",
    ],
    frame_age_seconds: 0.4,
    last_frame_at: stamp,
    resolution: { width: 640, height: 360 },
    view_changed: true,
    clock_drift_seconds: -192,
  },
  created_at: stamp,
}

test("the camera card states its health", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await mockApi(page)
  await page.route("**/api/v1/cameras", async (route) => {
    if (route.request().method() !== "GET") return route.fallback()
    await route.fulfill({ json: [CAMERA] })
  })
  await page.goto("/")
  await page.getByText("إدارة الكاميرات").first().click()
  await page.waitForTimeout(600)
  await page.screenshot({ path: "/tmp/vis/cameras-health.png", fullPage: true })
})

test("the DVR form shows the URL it will open", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await mockApi(page)
  await page.goto("/")
  await page.getByText("إدارة الكاميرات").first().click()
  await page.waitForTimeout(500)
  await page.getByRole("button", { name: /إضافة كاميرا/ }).first().click()
  await page.waitForTimeout(400)
  await page.locator("#camera-uri").fill("192.168.10.40")
  await page.locator("#camera-dvr-channel").fill("2")
  await page.waitForTimeout(400)
  await page.screenshot({ path: "/tmp/vis/dvr-form.png", fullPage: true })
})
