import { readFileSync } from "node:fs"
import { describe, expect, test } from "vitest"

/**
 * Guards on the pipeline itself.
 *
 * This file also lives in the path `npm test` used to skip: it is under frontend/tests/, not
 * frontend/src/, so its presence here is the check that the unit-test path list is wide
 * enough (scripts/ci.sh reads back what vitest collects).
 */
const config = readFileSync(new URL("../../playwright.config.ts", import.meta.url), "utf8")

describe("browser test server", () => {
  test("serves the build, not the dev server", () => {
    expect(config).toContain("npm run preview")
    expect(config).not.toContain("npm run dev")
  })

  test("never adopts a server that is already running", () => {
    expect(config).toContain("reuseExistingServer: false")
    expect(config).not.toContain("reuseExistingServer: !")
  })

  test("fails instead of moving to another port", () => {
    expect(config).toContain("--strictPort")
  })
})
