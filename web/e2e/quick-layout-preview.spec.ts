import path from 'node:path'
import { addSecondFigure, expect, test, waitForFigureEdit } from './fixtures'

/**
 * 没解锁的「一键排版」（ADR 0199 修订「示意预览」）：点工具条上的钮 = 原位弹出预览浮层，**不跳设置**；
 * 示意是一个场景的 stage view 动画（四张预渲染示例图：乱放 → 一键排版 → 排好），与画布上有几张图无关；整个过程不发出任何 `/api/pro/*` 请求，也不改文档；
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
    // 示意预览不请求 /api/pro，1.0 也没有试用：任何带 trial 的请求都不该出现
    if (/^\/api\/pro(\/|$)/.test(new URL(r.url()).pathname) || /trial/i.test(new URL(r.url()).pathname)) proCalls.push(r.url())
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
  // 示意与画布上的图无关：默认 2 × 2，四张示例图；动画从乱放演到排好（乱放时绘图框下边不齐，排好后同行下边对齐）
  await expect(preview.locator('[data-quick-layout-sketch] [data-ql-item]')).toHaveCount(4, { timeout: 30_000 })
  const imgBoxes = () =>
    preview.locator('[data-ql-item]').evaluateAll((els) => els.map((e) => {
      const r = e.getBoundingClientRect()
      return { l: Math.round(r.left * 10) / 10, b: Math.round(r.bottom * 10) / 10 }
    }))
  const messy = await imgBoxes()
  // 乱放时同行两张图的下边不齐；点过「一键排版」后同行下边、同列左边对齐，真图片都已加载
  expect(Math.abs(messy[0].b - messy[1].b)).toBeGreaterThan(1)
  await expect(preview.locator('[data-ql-scene]')).toHaveAttribute('data-state', 'tidy', { timeout: 20_000 })
  await expect.poll(async () => {
    const b = await imgBoxes()
    return Math.abs(b[0].b - b[1].b) < 0.6 && Math.abs(b[2].b - b[3].b) < 0.6 && Math.abs(b[0].l - b[2].l) < 0.6 && Math.abs(b[1].l - b[3].l) < 0.6
  }, { timeout: 5_000 }).toBe(true)
  expect(await preview.locator('img.ql-img').evaluateAll((els) => els.every((e) => (e as HTMLImageElement).complete && (e as HTMLImageElement).naturalWidth > 0))).toBe(true)
  await expect(preview).toContainText(/Pro/)
  // 本期没有「免费试用一次」，只有「了解 Pro」；没有模板胶囊
  await expect(preview.locator('button')).toHaveCount(1)
  await expect(preview.locator('[data-quick-layout-learn]')).toBeVisible()
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `quick-layout-preview-${THEME}.png`) })

  expect(await objectBoxes()).toEqual(before)
  expect(proCalls, '示意预览不许请求 /api/pro').toEqual([])

  // 「了解 Pro」才打开 Pro 页，不是设置
  await preview.locator('[data-quick-layout-learn]').click()
  await expect(page.locator('[data-pro-page]')).toBeVisible()
  await expect(page.locator('[data-settings-shell]')).toHaveCount(0)
  expect(proCalls).toEqual([])
})
