import { copyFileSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test } from './fixtures'
import { card } from './prepCard'

/**
 * 首次打开的欢迎状态与批量生成（体验报告 v3.1 第 1 条，ADR 0124 修订「批量认领」）——真后端、真 worker、真浏览器。
 *
 * 夹具：9 个绘图脚本，3 个旁边已有输出（PDF），5 个没有输出、1 个会出错（`fig8_broken`）。
 * 判据的主语是页面上的稳定 `data-*`（欢迎状态标题 / 主按钮 / 画布对象）与状态行的句子，不是 toast 的样式：
 *   1. 打开文件夹：空画布中央是「此文件夹包含 9 张图」，右下角「准备」卡不自动弹出；
 *   2. 点一次「全部添加到画布」：已有的 3 张立即出现，其余在后台逐张出现在**同一张画布**（只有一张画布标签、没有进入图内编辑、
 *      不弹卡）；出错的那个不挡别的，状态行说「已添加 8 张图，1 张未能生成」，「查看」打开它的卡片；
 *   3. 撤销一次：本批加入的图一次回到点击之前；
 *   4. 只有 1 张图的文件夹：主按钮是「打开」，点它直接进单图编辑。
 */

const FIG = path.resolve(process.cwd(), '../examples/figures/Fig1_kinetics.pdf')

const plot = (name: string, broken = false): string =>
  [
    'import matplotlib',
    'matplotlib.use("Agg")',
    'import matplotlib.pyplot as plt',
    ...(broken ? ['values = {"a": 1}["missing_column"]'] : []),
    'fig, ax = plt.subplots(figsize=(3, 2))',
    'ax.plot([1, 2, 3], [1, 4, 9])',
    `fig.savefig("${name}.pdf")`,
    '',
  ].join('\n')

function nineProject(): string {
  const project = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-welcome-')), 'proj')
  mkdirSync(project, { recursive: true })
  const names = ['fig1_growth', 'fig2_dose', 'fig3_time', 'fig4_umap', 'fig5_heat', 'fig6_violin', 'fig7_roc', 'fig8_broken', 'fig9_bar']
  for (const [i, n] of names.entries()) {
    writeFileSync(path.join(project, `${n}.py`), plot(n, n === 'fig8_broken'), 'utf-8')
    if (i < 3) copyFileSync(FIG, path.join(project, `${n}.pdf`))
  }
  return project
}

const objects = (page: import('@playwright/test').Page) => page.locator('[data-canvas-stage] [data-object-id]')

test(
  '首次打开：欢迎状态列出 9 张图、不弹准备卡；全部添加后已有的立即出现、其余逐张出现在同一张画布，出错的不挡别人；撤销一次回到点击之前',
  { tag: '@feature:canvas.welcome-batch' },
  async ({ app, page }) => {
    const a = await app({ figures: nineProject() })
    await page.setViewportSize({ width: 1600, height: 1000 })
    const requests: string[] = []
    page.on('request', (r) => {
      if (r.method() === 'POST') requests.push(new URL(r.url()).pathname)
    })
    await page.goto(a.baseURL)

    // 1. 欢迎状态：计数 9，待生成 6 个，列出的项数与「以及另外 N 张」之和恒等于 9
    const title = page.locator('[data-welcome-title]')
    await expect(title).toBeVisible({ timeout: 60_000 })
    const root = page.locator('[data-empty-pick]')
    await expect(root).toHaveAttribute('data-welcome-count', '9')
    const shown = await page.locator('[data-pick-slot]').count()
    const moreEl = page.locator('[data-welcome-more]')
    const more = (await moreEl.count()) > 0 ? Number(await moreEl.getAttribute('data-welcome-more')) : 0
    expect(shown + more).toBe(9)
    await expect(card(page)).toHaveCount(0)
    // 打开项目零执行：欢迎状态出现之前没有任何准备会话请求
    expect(requests.filter((p) => p.includes('/preparation-sessions'))).toEqual([])

    // 2. 点一次：已有的 3 张立即在画布上，之后其余 5 张逐张出现，出错的 1 张不挡别人
    await page.locator('[data-welcome-primary="add-all"]').click()
    await expect(objects(page)).toHaveCount(3, { timeout: 30_000 })
    await expect(page.locator('[data-welcome-title]')).toHaveCount(0)
    await expect(objects(page)).toHaveCount(8, { timeout: 240_000 })
    await expect(page.locator('[data-canvas-tab]')).toHaveCount(1)
    await expect(card(page)).toHaveCount(0)
    await expect(page.getByText('已添加 8 张图，1 张未能生成').first()).toBeVisible({ timeout: 60_000 })

    // 按格放：8 张图两两不相交、都在页面（data-page-sheet）之内；落地后不选中任何图，也没有「双击进入图内编辑」提示
    const boxes = await objects(page).evaluateAll((els) =>
      els.map((e) => {
        const r = e.getBoundingClientRect()
        return { x: r.left, y: r.top, w: r.width, h: r.height }
      }),
    )
    expect(boxes).toHaveLength(8)
    const sheet = await page.locator('[data-page-sheet]').first().boundingBox()
    expect(sheet).not.toBeNull()
    for (const b of boxes) {
      expect(b.x).toBeGreaterThanOrEqual(sheet!.x - 1)
      expect(b.y).toBeGreaterThanOrEqual(sheet!.y - 1)
      expect(b.x + b.w).toBeLessThanOrEqual(sheet!.x + sheet!.width + 1)
      expect(b.y + b.h).toBeLessThanOrEqual(sheet!.y + sheet!.height + 1)
    }
    for (let i = 0; i < boxes.length; i++)
      for (let j = i + 1; j < boxes.length; j++) {
        const p = boxes[i]
        const q = boxes[j]
        const overlap = p.x < q.x + q.w - 0.5 && p.x + p.w > q.x + 0.5 && p.y < q.y + q.h - 0.5 && p.y + p.h > q.y + 0.5
        expect(overlap, `第 ${i} 张与第 ${j} 张重叠`).toBe(false)
      }
    await expect(page.locator('[data-canvas-stage] [data-handle]')).toHaveCount(0)
    await expect(page.getByText('双击进入图内编辑。')).toHaveCount(0)

    // 「查看」打开出错脚本的卡片
    await page.getByRole('button', { name: '查看' }).click()
    await expect(card(page)).toBeVisible()
    await expect(card(page)).toHaveAttribute('aria-label', /fig8_broken\.py/)

    // 3. ⌘Z / Ctrl+Z 一次：本批加入的图一次回到点击之前
    await page.locator('[data-canvas-stage]').click({ position: { x: 5, y: 5 } }).catch(() => undefined)
    await page.keyboard.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z')
    await expect(objects(page)).toHaveCount(0)
  },
)

test(
  '只有 1 张图的文件夹：主按钮是「打开」，点它直接进单图编辑（不先放进画布）',
  { tag: '@feature:canvas.welcome-batch' },
  async ({ app, page }) => {
    const project = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-welcome1-')), 'proj')
    mkdirSync(project, { recursive: true })
    writeFileSync(path.join(project, 'fig1_growth.py'), plot('fig1_growth'), 'utf-8')
    copyFileSync(FIG, path.join(project, 'fig1_growth.pdf'))
    const a = await app({ figures: project })
    await page.setViewportSize({ width: 1400, height: 900 })
    await page.goto(a.baseURL)
    await expect(page.locator('[data-empty-pick]')).toHaveAttribute('data-welcome-count', '1', { timeout: 60_000 })
    await expect(page.locator('[data-welcome-choose]')).toHaveCount(0)
    await expect(card(page)).toHaveCount(0)
    await page.locator('[data-welcome-primary="open"]').click()
    await expect(page.locator('[data-element-svg] svg').first()).toBeVisible({ timeout: 120_000 })
    // 单图编辑：没有画布标签栏里的多余标签，欢迎状态已收
    await expect(page.locator('[data-welcome-title]')).toHaveCount(0)
    await expect(objects(page)).toHaveCount(1)
  },
)
