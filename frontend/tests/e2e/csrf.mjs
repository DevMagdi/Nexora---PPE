/**
 * The double-submit header every write needs.
 *
 * The API refuses an unsafe method whose X-CSRF-Token does not equal its csrf_token cookie, in
 * every environment (app/core/csrf.py). A Playwright request context shares the browser's
 * cookies but sends no custom header, so a raw `page.request.patch` without this is refused 403
 * before it reaches the route: a spec written that way proves the token check, not the rule it
 * names. That is how one of these specs "passed" a 403 for years of policy it never reached.
 */

/** @param {import("@playwright/test").APIRequestContext} request */
export async function csrfHeaders(request) {
  const state = await request.storageState()
  const token = state.cookies.find((cookie) => cookie.name === "csrf_token")?.value
  if (!token) throw new Error("no csrf_token cookie in this context; sign in before writing")
  return { "X-CSRF-Token": token }
}
