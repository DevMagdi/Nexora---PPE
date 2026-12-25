/**
 * Opening the create form and choosing a role, in one place.
 *
 * The form has no default role - the least senior role on the installation is a service account,
 * so a default would create a machine identity for whoever presses the button - which means every
 * spec that creates an account has to say which role it wants. Keeping that in one helper is the
 * difference between the next form change being one edit and being five.
 */
export async function openCreate(page, username) {
  await page.getByRole("button", { name: "إضافة مستخدم" }).click()
  await page.getByLabel("اسم المستخدم", { exact: true }).fill(username)
}

export async function chooseCreateRole(page, role) {
  await page.getByRole("dialog").getByLabel("الدور", { exact: true }).selectOption(role)
}
