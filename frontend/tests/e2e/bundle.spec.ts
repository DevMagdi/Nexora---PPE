import { expect, test } from "@playwright/test"

/**
 * The suite must exercise the build, not a dev server.
 *
 * `vite` serves index.html with a module script pointing at /src/main.tsx and strips types
 * without checking them, so a tree that `tsc -b` rejects could still pass every spec. The
 * preview server serves the built index.html with a hashed bundle instead. This spec asserts
 * which of the two is answering, so pointing the suite back at the dev server fails here
 * rather than passing quietly.
 */
test("the suite is served the built bundle, not the dev server", async ({ request }) => {
  const response = await request.get("/")
  expect(response.status()).toBe(200)

  const html = await response.text()
  expect(html).not.toContain("/src/main.tsx")

  const entry = html.match(/<script[^>]+src="([^"]+\.js)"/)
  expect(entry, "index.html carries a module script").not.toBeNull()

  const bundle = entry![1]
  expect(bundle).toMatch(/^\/assets\//)

  // The asset the page names has to be there, served as JavaScript: a build that produced an
  // index.html pointing at nothing would otherwise still pass this spec.
  const asset = await request.get(bundle)
  expect(asset.status()).toBe(200)
  expect(asset.headers()["content-type"]).toContain("javascript")
  expect((await asset.text()).length).toBeGreaterThan(1000)
})
