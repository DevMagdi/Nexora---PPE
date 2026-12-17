import { expect, test } from "@playwright/test"

// Rendered at 2x so the Arabic table and the numbers can be read and checked in the image.
test.use({ deviceScaleFactor: 2 })
import { mockApi } from "./fixtures"

const REPORT = {
  site: "مصنع المنطقة الصناعية",
  site_id: 1,
  shift: "الوردية الصباحية",
  shift_key: "morning",
  day: "2026-12-17",
  day_label: "17 ديسمبر 2026",
  window: "من 17 ديسمبر 2026 — 8:00 ص إلى 17 ديسمبر 2026 — 4:00 م",
  generated_at: "17 ديسمبر 2026 — 9:12 ص",
  total: 3,
  lines: [
    {
      time: "17 ديسمبر 2026 — 8:34 ص",
      camera: "كاميرا 2: بوابة خط التعبئة",
      zone: "خط التعبئة",
      rule: "بدون خوذة سلامة",
      confidence: "91%",
      evidence: "#1041",
    },
    {
      time: "17 ديسمبر 2026 — 9:02 ص",
      camera: "كاميرا 2: بوابة خط التعبئة",
      zone: "خط التعبئة",
      rule: "بدون سترة عاكسة",
      confidence: "88%",
      evidence: "#1042",
    },
    {
      time: "17 ديسمبر 2026 — 9:41 ص",
      camera: "كاميرا 4: ساحة التحميل",
      zone: "بلا منطقة",
      rule: "بدون خوذة سلامة",
      confidence: "73%",
      evidence: "#1043 (بلا صورة)",
    },
  ],
  by_rule: [
    { label: "بدون خوذة سلامة", count: 2 },
    { label: "بدون سترة عاكسة", count: 1 },
  ],
  by_zone: [
    { label: "خط التعبئة", count: 2 },
    { label: "بلا منطقة", count: 1 },
  ],
  coverage: [
    { camera: "كاميرا 2: بوابة خط التعبئة", violations: 2, notes: [] },
    {
      camera: "كاميرا 4: ساحة التحميل",
      violations: 1,
      notes: ["17 ديسمبر 2026 — 9:20 ص — لا يصل فيديو من الكاميرا منذ 3 دقائق."],
    },
  ],
  notes: [
    "النظام لا يتعرّف على هوية الأشخاص: يُسجَّل الحدث بالمكان والوقت وصورة الدليل، ولا يُنسب إلى اسم.",
    "1 من المخالفات بلا منطقة مسجّلة؛ راجع صورها قبل اعتمادها في التقرير.",
    "كاميرات سجّلت أحداثًا صحية في هذه الوردية (انقطاع بث أو تغيّر زاوية أو فرق ساعة): كاميرا 4: ساحة التحميل. الفترات التي لم تكن ترى فيها لا تُعدّ فترات سليمة.",
  ],
  text: "تقرير وردية — مصنع المنطقة الصناعية",
}

test("the shift report renders for an inspector", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1200 })
  await mockApi(page)
  await page.route("**/api/v1/reports/shifts", async (route) => {
    await route.fulfill({
      json: [
        { key: "morning", label: "الوردية الصباحية" },
        { key: "evening", label: "الوردية المسائية" },
        { key: "night", label: "الوردية الليلية" },
      ],
    })
  })
  await page.route("**/api/v1/reports/shift?*", async (route) => {
    await route.fulfill({ json: REPORT })
  })
  await page.goto("/")
  await page.getByText("تقارير الورديات").first().click()
  await page.waitForTimeout(400)
  await page.getByRole("button", { name: /عرض التقرير/ }).click()
  // The header names the site the picker is on, so the printed sheet cannot be about
  // a different plant from the one the person selected.
  await expect(page.getByText("تقرير وردية — مصنع المنطقة الصناعية")).toBeVisible()
  await expect(page.getByText(/مصنع العاشر من رمضان/)).toHaveCount(0)
  await expect(page.getByText("#1041")).toBeVisible()
  // The window is a sentence with both ends, because the evening shift ends on the next day.
  await expect(page.getByText(/من .* إلى .*/)).toBeVisible()
  await page.waitForTimeout(400)
  await page.screenshot({ path: "/tmp/vis/shift-report.png", fullPage: true })
})
