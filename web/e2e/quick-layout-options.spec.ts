import { addSecondFigure, expect, test, waitForFigureEdit } from './fixtures'

test('多图排版可以单独关掉字号协调，重新打开规范修正仍保留选择', {
  tag: '@feature:canvas.quick-layout-axis-text',
}, async ({ app, page }) => {
  const a = await app()
  // 与工具条单测用同一份显示状态。只测本地菜单，不激活、不向组件发排版请求。
  await page.route(url => url.pathname === '/api/license/status', route => route.fulfill({
    json: {
      enabled: true, licensed: true, features: ['quick-layout'], state: 'active',
      exp: null, email_hint: '', needs_refresh: false,
    },
  }))
  let plans = 0
  await page.route(url => url.pathname === '/api/pro/quick-layout/plan', route => {
    plans++
    return route.abort()
  })
  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  await page.keyboard.press('Escape')
  await addSecondFigure(page)

  const menu = page.locator('[data-canvas-toolbar] [data-quick-layout-options]')
  const spec = page.locator('[data-quick-layout-fix-spec]')
  const axis = page.locator('[data-quick-layout-match-axis-text]')
  await expect(menu).toBeEnabled()
  await menu.click()
  await expect(axis).toHaveAttribute('aria-checked', 'true')
  // 字号项在菜单末端，较矮的窗口也要能滚到并点中整项。
  await axis.scrollIntoViewIfNeeded()
  await expect(axis).toBeInViewport({ ratio: 0.99 })
  await axis.click()
  await expect(axis).toHaveAttribute('aria-checked', 'false')
  await expect(spec).toHaveAttribute('aria-checked', 'true')
  await spec.click()
  await expect(axis).toHaveCount(0)
  await spec.click()
  await expect(axis).toHaveAttribute('aria-checked', 'false')
  await page.keyboard.press('Escape')
  await expect(axis).toHaveCount(0)
  await menu.click()
  await expect(axis).toHaveAttribute('aria-checked', 'false')
  const choice = () => page.evaluate(() => JSON.parse(localStorage.getItem('tavotto.quickLayout') ?? 'null'))
  expect(await choice()).toMatchObject({ fixSpec: true, matchAxisText: false })

  // 关着的选择跟着本机走：新建（换到另一张）画布、整页重新打开之后仍是关的。
  await page.keyboard.press('Escape')
  const tabs = page.locator('[data-canvas-tab]')
  await expect(tabs).toHaveCount(1)
  const original = await tabs.getAttribute('data-canvas-tab')
  await page.locator('[data-new-canvas-tab]').click()
  await expect(tabs).toHaveCount(2)
  await page.locator(`[data-canvas-tab="${original}"]`).click()
  // 切画布的那一下工具条在重画，刚点开的菜单可能又被收起；点到菜单真的开着为止。
  await expect(async () => {
    if (!(await axis.isVisible())) await menu.click()
    await expect(axis).toHaveAttribute('aria-checked', 'false', { timeout: 1_000 })
  }).toPass()
  await page.keyboard.press('Escape')
  await page.reload()
  await expect(menu).toBeEnabled({ timeout: 30_000 })
  await menu.click()
  await expect(axis).toHaveAttribute('aria-checked', 'false')
  await axis.click()
  await expect(axis).toHaveAttribute('aria-checked', 'true')
  expect(await choice()).toMatchObject({ fixSpec: true, matchAxisText: true })
  expect(plans).toBe(0)
})
