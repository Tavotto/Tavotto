import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test } from './fixtures'

test.use({ actionTimeout: 20_000 })

// 真实 matplotlib 导出（文字转轮廓、刻度数字在注释里）与它的原始数据
const CORPUS = path.join(import.meta.dirname, '..', '..', 'tests', 'support', 'svg_corpus')

test('用数据重算这张图：坐标轴从原图读出，贴数据、选线预览后应用，画布换成重算的精确图', {
  tag: '@feature:canvas.recompute-chart-from-data',
}, async ({ app, page }) => {
  test.setTimeout(180_000)
  const dir = mkdtempSync(path.join(os.tmpdir(), 'tavotto-chart-recompute-'))
  let a: Awaited<ReturnType<typeof app>> | undefined
  try {
    writeFileSync(path.join(dir, 'chart.svg'), readFileSync(path.join(CORPUS, 'line_two_series.svg')))
    const csv = readFileSync(path.join(CORPUS, 'line_two_series.data.csv'), 'utf8').replace(/\r\n/g, '\n')
    a = await app({ figures: dir })
    await page.goto(a.baseURL)
    // 冷启动的 Windows 执行器上素材卡出来可能超过 20 s 的动作超时：先显式等它出现
    await expect(page.locator('[data-card="chart.svg"]')).toBeVisible({ timeout: 60_000 })
    await page.locator('[data-card="chart.svg"]').click()
    await page.locator('[data-asset-add]').click()
    const panel = page.locator('[data-canvas-stage] [data-object-id]').filter({ has: page.locator('img, svg') }).first()
    await expect(panel).toBeVisible()
    await expect(panel.locator('[data-display="exact"]')).toHaveCount(0)

    await panel.click({ button: 'right' })
    await page.locator('[data-quick-item="bind-chart"]').click()
    const dialog = page.locator('[data-chart-bind-dialog]')
    await expect(dialog).toBeVisible()
    // 第 3 步不用手填：两轴两端的刻度已从原图读出并预填
    await expect(dialog.locator('[data-chart-axes-read="all"]')).toBeVisible({ timeout: 30_000 })
    await expect(dialog.locator('[data-chart-axis="x"] [data-chart-axis-field="p2_value"]')).toHaveValue('10')
    await expect(dialog.locator('[data-chart-axis="y"] [data-chart-axis-field="p2_value"]')).toHaveValue('100')

    await dialog.locator('[data-chart-data]').fill(csv)
    const series = dialog.locator('[data-chart-series="0"]')
    const pick = async (field: 'node' | 'x' | 'y', value: string) => {
      await series.locator(`[data-chart-series-field="${field}"] [data-select-trigger]`).click()
      await page.locator(`[data-select-option="${value}"]`).click()
    }
    await pick('node', 'line2d_13')
    await pick('x', 'x')
    await pick('y', 'growth')

    const bound = page.waitForResponse(r => new URL(r.url()).pathname === '/api/svg/chart/bind')
    await page.locator('[data-chart-bind-action="preview"]').click()
    const bind = await bound
    expect(bind.ok(), await bind.text()).toBe(true)
    // 读出的刻度换算成的范围就是原图的范围（matplotlib 默认两端各留 5% 边距）
    const axes = (await bind.json()).model.axes[0]
    expect(axes.xlim[0]).toBeCloseTo(-0.5, 1)
    expect(axes.xlim[1]).toBeCloseTo(10.5, 1)
    expect(axes.xscale).toBe('linear')
    await expect(dialog.locator('[data-chart-comparison]')).toBeVisible({ timeout: 60_000 })

    const confirm = page.locator('[data-chart-bind-action="confirm"]')
    await expect(confirm).toBeEnabled({ timeout: 60_000 })
    await confirm.click()
    await expect(dialog).toHaveCount(0)
    // 画布上这一格换成了按模型重算出的精确图
    await expect(panel.locator('[data-display="exact"]')).toHaveCount(1, { timeout: 60_000 })
  } finally {
    // 先等应用真正退出再删目录：Windows 上后端还握着 chart.svg 时 rmSync 会 EBUSY（windows-exe-smoke 实测）；
    // 清理报错不许盖住主失败
    await a?.stop().catch(() => undefined)
    try {
      rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
    } catch (err) {
      console.warn(`cleanup failed: ${String(err)}`)
    }
  }
})
