import { expect, test } from "@playwright/test"

test.use({ deviceScaleFactor: 2 })
import { mockApi } from "./fixtures"
import { ROLE_CAPABILITIES } from "../../src/lib/capabilities"

/**
 * What an HSE officer and a contractor actually get from the running app.
 *
 * The capability map is proven by unit tests; only this proves the screen. Both accounts are
 * confined to site 1, and the mock's site list carries a second plant so a leak would show.
 */
const HSE = {
  id: 2,
  username: "hse.officer",
  role: "hse",
  must_change_password: false,
  site_id: 1,
  // The server's own table for the role, not a hand-kept subset: this fixture used to leave out
  // view_live, which hid the cameras item the spec then tried to click.
  capabilities: ROLE_CAPABILITIES.hse_officer,
}

const CONTRACTOR = {
  id: 3,
  username: "contractor.alpha",
  role: "contractor",
  must_change_password: false,
  site_id: 1,
  capabilities: ROLE_CAPABILITIES.contractor_user,
}

async function signInAs(page, user: typeof HSE) {
  await mockApi(page)
  await page.route("**/api/v1/auth/me", async (route) => {
    await route.fulfill({ json: user })
  })
  await page.goto("/")
  await page.waitForTimeout(500)
}

test("an HSE officer gets the record and the reports, and no camera controls", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await signInAs(page, HSE)

  await expect(page.getByRole("button", { name: "تقارير الورديات" })).toBeVisible()
  await expect(page.getByRole("button", { name: "أصوات التنبيهات" })).toHaveCount(0)
  await expect(page.getByRole("button", { name: "المستخدمون والأدوار" })).toHaveCount(0)

  // A nav item is a promise: no "إدارة" for an account that cannot manage, and no management
  // pages it cannot use.
  await expect(page.getByRole("button", { name: "إدارة الكاميرات" })).toHaveCount(0)
  await expect(page.getByRole("button", { name: "المصانع والمواقع" })).toHaveCount(0)
  await page.getByRole("button", { name: "الكاميرات", exact: true }).first().click()
  await page.waitForTimeout(500)
  // The page is titled for what this account can do with it.
  await expect(page.getByRole("heading", { name: "الكاميرات", exact: true })).toBeVisible()
  // No adding, editing or starting a camera: that is the supervisor's job, not the record's.
  await expect(page.getByRole("button", { name: "إضافة كاميرا", exact: true })).toHaveCount(0)
  await expect(page.getByRole("button", { name: /إضافة مصدر كاميرا/ })).toHaveCount(0)
  await page.screenshot({ path: "/tmp/vis/role-hse.png", fullPage: false })
})

test("a contractor sees the events of its own site and nothing else", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await signInAs(page, CONTRACTOR)

  await expect(page.getByRole("button", { name: "التنبيهات وسجل الأحداث" })).toBeVisible()
  await expect(page.getByRole("button", { name: "تقارير الورديات" })).toHaveCount(0)
  await expect(page.getByRole("button", { name: "أصوات التنبيهات" })).toHaveCount(0)
  await expect(page.getByRole("button", { name: "المستخدمون والأدوار" })).toHaveCount(0)
  await expect(page.getByRole("button", { name: "إدارة الكاميرات" })).toHaveCount(0)
  await expect(page.getByRole("button", { name: "المصانع والمواقع" })).toHaveCount(0)
  // The camera address on the card is a host, never a credential.
  await expect(page.getByText(/@/)).toHaveCount(0)
  // A confined account is not offered "all sites": it cannot see them.
  await expect(page.getByText("جميع المواقع")).toHaveCount(0)
  await expect(page.getByText(/موقعك:/)).toBeVisible()
  await page.screenshot({ path: "/tmp/vis/role-contractor.png", fullPage: false })
})
