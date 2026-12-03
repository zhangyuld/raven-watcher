/** Sign in only synthetic smoke-test profiles through the real desktop enrollment screen. */
async function ensureAccount(page) {
  await page.locator('.account-login, .application').first().waitFor({ timeout: 60000 })
  if (!await page.locator('.account-login').count()) return
  await page.getByRole('textbox', { name: '用户名', exact: true }).waitFor()
  await page.locator('input[aria-label="账户密码"]').fill('123456')
  if (await page.locator('input[aria-label="确认密码"]').count()) await page.locator('input[aria-label="确认密码"]').fill('123456')
  await page.locator('.account-login button[type="submit"]').click()
  await page.locator('.application').waitFor({ timeout: 60000 })
}
module.exports = { ensureAccount }
