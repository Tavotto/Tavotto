import { expect, test, waitForDocumentReady } from './fixtures'

/**
 * 样式刷（ADR 0250）的入口与权限在真浏览器里走得通：未激活时点「吸取」打开 Pro 页、不写入任何东西；
 * 已激活时进入「样式刷」这一档，没有选中图就提示先选图。套用规则由 WASM 内核的证明与单测看护，
 * 逐图渲染比对见 ADR 0250 的验证记录。
 */
const status = (licensed: boolean) => ({
  enabled: true, licensed, state: licensed ? 'active' : 'none', features: licensed ? ['style-brush'] : [],
  exp: licensed ? Math.floor(Date.now() / 1000) + 200 * 86_400 : null, email_hint: '', needs_refresh: false,
})

async function openBrush({ app, page }: Pick<Parameters<Parameters<typeof test>[2]>[0], 'app' | 'page'>, licensed: boolean) {
  const a = await app()
  const seen = { writes: 0 }
  await page.route(/\/api\/license\/status/, (route) => route.fulfill({ json: status(licensed) }))
  page.on('request', (r) => { if (r.method() !== 'GET' && r.url().includes('/api/profiles/brush')) seen.writes += 1 })
  await page.goto(a.baseURL)
  await waitForDocumentReady(page)
  await page.locator('[data-rail="style"]').click()
  const brush = page.locator('[data-style-scope-switch]').getByRole('radio', { name: '样式刷', exact: true })
  await expect(brush).toHaveCount(1)
  await brush.click()
  const pick = page.locator('[data-brush-pick]')
  await expect(pick).toHaveCount(1)
  await expect(pick).toContainText('请先选中一张图')
  return seen
}

test('未激活：点「吸取」打开 Pro 页，不保存任何东西', { tag: ['@feature:style.brush'] }, async ({ app, page }) => {
  const seen = await openBrush({ app, page }, false)
  const lock = page.locator('[data-premium-lock="style-brush"]')
  await expect(lock).toHaveCount(1)
  // 锁带 aria-disabled，Playwright 不肯点；用键盘打开，同时量到键盘可达
  await lock.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('dialog')).toContainText('样式刷')
  expect(seen.writes).toBe(0)
})

test('已激活：样式刷没有锁，先提示选图', { tag: ['@feature:style.brush'] }, async ({ app, page }) => {
  const seen = await openBrush({ app, page }, true)
  await expect(page.locator('[data-premium-lock="style-brush"]')).toHaveCount(0)
  expect(seen.writes).toBe(0)
})
