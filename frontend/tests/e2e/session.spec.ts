import { test, expect } from '@playwright/test'

for (const stale of [false, true]) {
  test('login reuses session, stale CSRF = ' + stale, async ({ page, context }) => {
    let reads = 0
    let logins = 0
    page.on('request', (request) => {
      if (request.url().endsWith('/api/v1/session')) reads++
      if (request.url().endsWith('/api/v1/login')) logins++
    })
    await page.goto('/')
    await page.getByLabel('用户名', { exact: true }).fill('admin')
    await page.getByLabel('密码', { exact: true }).fill('ui-test-only-password')
    expect(reads).toBe(1)
    if (stale) await context.clearCookies()
    await page.getByRole('button', { name: '进入工作空间' }).click()
    await expect(page.getByRole('heading', { name: '一切，尽在掌握。' })).toBeVisible()
    expect(reads).toBe(stale ? 2 : 1)
    expect(logins).toBe(stale ? 2 : 1)
  })
}
