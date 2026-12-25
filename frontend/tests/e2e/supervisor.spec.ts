import { test, expect } from "@playwright/test"
import { mockApi, navigate } from "./fixtures"

// The supervisor's screen, and the one thing it must not allow: a closure with no action.
// Both are browser-level promises - the server refuses them too, but a form that submits an
// empty sentence and shows a toast is still a broken screen.

test("the supervisor screen shows what is open, what is late and what is waiting", async ({
  page,
}, info) => {
  await mockApi(page)
  await page.goto("/")
  await navigate(page, "قائمة المشرف")
  await expect(page.getByRole("heading", { name: "قائمة المشرف", exact: true })).toBeVisible()
  await expect(page.getByRole("heading", { name: "متأخرة عن موعدها" })).toBeVisible()
  await expect(page.getByRole("heading", { name: "بانتظارك" })).toBeVisible()
  await expect(page.getByRole("heading", { name: "كل ما هو مفتوح" })).toBeVisible()
  // The fixture's third event is the overdue one; the count beside it is the server's.
  await expect(page.getByText("متأخرة 35 دقيقة").first()).toBeVisible()
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({
    path: `test-results/screenshots/supervisor-${info.project.name}.png`,
    fullPage: true,
  })
})

test("closing from the supervisor screen needs the action before it will submit", async ({
  page,
}, info) => {
  await mockApi(page)
  await page.goto("/")
  await navigate(page, "قائمة المشرف")
  await page.getByRole("button", { name: "إغلاق", exact: true }).first().click()
  const submit = page.getByRole("button", { name: "إغلاق الحدث" })
  await expect(submit).toBeDisabled()
  await page.getByLabel("ما الذي تم عمله؟ (مطلوب)").fill("أُوقف العامل وأُحضرت خوذة بديلة")
  await expect(submit).toBeEnabled()
  await page.screenshot({
    path: `test-results/screenshots/supervisor-close-${info.project.name}.png`,
    fullPage: true,
  })
  await submit.click()
  await expect(page.getByRole("status")).toContainText("تم إغلاق الحدث")
})

test("the violations table carries the owner and the due time, not only a colour", async ({
  page,
}, info) => {
  await mockApi(page)
  await page.goto("/")
  await navigate(page, "التنبيهات وسجل الأحداث")
  await expect(page.getByRole("columnheader", { name: "المسؤول" })).toBeVisible()
  await expect(page.getByText("متأخرة 35 دقيقة").first()).toBeVisible()
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({
    path: `test-results/screenshots/violations-lifecycle-${info.project.name}.png`,
    fullPage: true,
  })
})
