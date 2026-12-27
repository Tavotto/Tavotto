import { expect, test } from './fixtures'
import { responseAfterNavigation } from './responseAfterNavigation'

/**
 * `reopenSavedFigure` 靠它认「重开后的页面」读归档图的那一次。这里不起后端，把竞态固定下来：
 * 旧页面在导航开始之前就发一次同路径的请求，拿到它的话读到的是 `old`。
 */
test('只认导航之后新文档发出的请求，不认旧页面抢先发的那次', async ({ page }) => {
  await page.route('http://reopen.test/**', async (route) => {
    const request = route.request()
    if (request.method() === 'POST') return route.fulfill({ body: `reply to ${request.postData()}` })
    // 第一次打开的页面不发请求；重载出来的那份自己发一次
    return route.fulfill({
      contentType: 'text/html',
      body: `<script>if (performance.getEntriesByType('navigation')[0].type === 'reload') fetch('/preview', { method: 'POST', body: 'new' })</script>`,
    })
  })
  await page.goto('http://reopen.test/')
  const response = await responseAfterNavigation(page, r => r.method() === 'POST', async () => {
    await page.evaluate(() => fetch('/preview', { method: 'POST', body: 'old' }).then(r => r.text()))
    await page.reload()
  })
  expect(await response.text()).toBe('reply to new')
})
