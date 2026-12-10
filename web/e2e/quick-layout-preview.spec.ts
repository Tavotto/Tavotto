import path from 'node:path'
import { addSecondFigure, expect, test, waitForFigureEdit } from './fixtures'

/**
 * 没解锁的「一键排版」（ADR 0199 修订「示意预览」）：点工具条上的钮 = 原位弹出预览浮层，**不跳设置**；
 * 示意用画布上自己的图，模板按图数给（两张图：左右并排 / 上下排列）；整个过程不发出任何 `/api/pro/*` 请求，也不改文档；
 * 「了解 Pro」才打开 Pro 页（左轨「Pro」那一页，不是设置）。`QL_PREVIEW_SHOTS=<目录>` 给了就顺手存浅 / 深色截图（审界面用，不是断言）。
 */
const SHOTS = process.env.QL_PREVIEW_SHOTS
const THEME = process.env.QL_PREVIEW_THEME ?? 'light'

test('免费用户：点「一键排版」弹出示意预览，不跳设置、不请求 /api/pro、不改文档', async ({ app, page }) => {
  const a = await app()
  await page.addInitScript((theme) => {
    try {
      window.localStorage.setItem('tavotto.ui', JSON.stringify({ theme }))
    } catch {
      /* about:blank */
    }
  }, THEME)
  const proCalls: string[] = []
  page.on('request', (r) => {
    if (/^\/api\/pro(\/|$)/.test(new URL(r.url()).pathname)) proCalls.push(r.url())
  })
  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  await page.keyboard.press('Escape')
  await addSecondFigure(page)

  const lock = page.locator('[data-canvas-toolbar] [data-premium-lock="quick-layout"]')
  await expect(lock).toHaveCount(1, { timeout: 30_000 })
  const objectBoxes = () => page.locator('[data-object-id]').evaluateAll((els) => els.map((e) => JSON.stringify(e.getBoundingClientRect())))
  const before = await objectBoxes()

  // 锁是 aria-disabled 的按钮角色：Playwright 的可操作性检查把它当「不可用」，真用户的点击是能落到它上面的
  await lock.click({ force: true })
  const preview = page.locator('[data-quick-layout-preview]')
  await expect(preview).toBeVisible()
  await expect(page.locator('[data-settings-shell]')).toHaveCount(0)
  // 两张图：示意里就是这两张
  await expect(preview.locator('[data-sketch-item]')).toHaveCount(2)
  await expect(preview.locator('[data-quick-layout-sketch="side"] [data-sketch-axes]')).toHaveCount(2)
  await expect(preview).toContainText(/Pro/)
  // 本期没有「免费试用一次」，只有「了解 Pro」
  await expect(preview.locator('button')).toHaveCount(3) // 两个模板 + 了解 Pro
  await expect(preview.locator('[data-quick-layout-learn]')).toBeVisible()
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `quick-layout-preview-side-${THEME}.png`) })

  await preview.locator('[role="radio"]').nth(1).click()
  await expect(preview.locator('[data-quick-layout-sketch="stack"]')).toBeVisible()
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `quick-layout-preview-stack-${THEME}.png`) })

  expect(await objectBoxes()).toEqual(before)
  expect(proCalls, '示意预览不许请求 /api/pro').toEqual([])

  // 「了解 Pro」才打开 Pro 页，不是设置
  await preview.locator('[data-quick-layout-learn]').click()
  await expect(page.locator('[data-pro-page]')).toBeVisible()
  await expect(page.locator('[data-settings-shell]')).toHaveCount(0)
  expect(proCalls).toEqual([])
})
