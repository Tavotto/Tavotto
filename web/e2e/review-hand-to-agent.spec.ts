import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { APIRequestContext, Page } from '@playwright/test'
import { fakeCodexDir } from './fakeCodex'
import { expect, test, waitForFigureEdit } from './fixtures'

/**
 * 审阅意见「交给 Agent 修改」的端到端（ADR 0206；排版那一半是 2026-12-04 修订）：真浏览器 + 真后端 + 真渲染，
 * **假模型 + 回环假审阅服务**（`tests/support/e2e_change_plan_app.py` 的 `review` 模式）——绝不真调模型、绝不连线上审阅服务。
 *
 * 假审阅服务在分享一建好时放两条意见：整体意见 `c_all`、落在（第一张图的）图例上的 `c_leg`。假模型对每条意见各改一处线宽（→ 4）。
 *
 *   1. 单图：图内编辑里「分享审阅」→ 审阅页签里两条意见 →「交给 Agent 修改」→ 一张方案卡 → 应用 → 这张图的 overrides 真的有线宽 4
 *      （自动保存的请求体为证）、两条意见都标成已处理（后端的审阅记录为证）；
 *   2. 排版三张图：分享整页 →「交给 Agent 修改」→ 助手里一组：只有一张合并的审阅意见、三张卡叠成一摞（后面两张错开露边）、
 *      卡下「上一张 / 下一张」翻得动 → 都出好后「全部应用」→ 三张图的 overrides 都有线宽 4、两条意见都标成已处理。
 *
 * 只在源码形态下列出（`playwright.config.ts` 的 `SOURCE_ONLY`：打包产物没有假模型入口）。定位一律走 `data-*`，两个 locale 都跑。
 */

const SCRIPT = (stem: string) =>
  [
    'import matplotlib',
    'matplotlib.use("Agg")',
    'import matplotlib.pyplot as plt',
    'import numpy as np',
    '',
    '',
    'def main():',
    '    t = np.linspace(0, 10, 100)',
    '    fig, ax = plt.subplots(figsize=(8 / 2.54, 6 / 2.54))',
    '    ax.plot(t, np.sin(t), label="sin", linewidth=1)',
    '    ax.plot(t, np.cos(t), label="cos", linewidth=1)',
    '    ax.legend(loc="upper right")',
    `    fig.savefig("${stem}.pdf")`,
    '',
  ].join('\n')

/** 一个装着 n 张脚本图（已跑出 PDF、带登记）的项目目录 */
function library(stems: string[]): string {
  const dir = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-review-')), 'figures')
  mkdirSync(dir)
  const scripts: Record<string, unknown> = {}
  for (const stem of stems) {
    writeFileSync(path.join(dir, `${stem.toLowerCase()}.py`), SCRIPT(stem), 'utf-8')
    scripts[`${stem.toLowerCase()}.py`] = { entry: 'main', cost: 'light', stems: [stem] }
  }
  writeFileSync(path.join(dir, 'tavotto_registry.json'), JSON.stringify({ scripts }), 'utf-8')
  const py = process.env.TAVOTTO_WORKER_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
  for (const stem of stems) execFileSync(py, ['-c', `import ${stem.toLowerCase()} as m; m.main()`], { cwd: dir, timeout: 120_000 })
  return dir
}

type Patch = { gid: string; prop: string; value: unknown }

/** 每一次自动保存请求体里每块面板的 overrides（真请求为证，不读内部 store） */
function trackAutosave(page: Page) {
  let last: Patch[][] | null = null
  page.on('request', (r) => {
    if (r.method() !== 'PUT' || !/\/api\/autosave\//.test(r.url())) return
    try {
      const body = r.postDataJSON() as { canvases?: { objects?: { type?: string; overrides?: Patch[] }[] }[] }
      last = (body.canvases ?? []).flatMap((c) => (c.objects ?? []).filter((o) => o.type === 'panel').map((o) => o.overrides ?? []))
    } catch {
      /* 不是 JSON：忽略 */
    }
  })
  return { panels: () => last }
}

const widened = (ps: Patch[]) => ps.some((p) => p.prop === 'linewidth' && p.value === 4)

/** 后端审阅记录里已标处理的意见 id（排好序） */
async function resolvedIds(request: APIRequestContext, base: string): Promise<string[]> {
  const list = (await (await request.get(`${base}/api/review/shares`)).json()) as { shares?: { share_id: string }[] }
  const id = list.shares?.[0]?.share_id
  if (!id) return []
  const d = (await (await request.get(`${base}/api/review/shares/${id}`)).json()) as { comments?: { id: string; resolved: boolean }[] }
  return (d.comments ?? []).filter((c) => c.resolved).map((c) => c.id).sort()
}

/** 顶栏「分享审阅」→ 生成链接 → 关掉 → 审阅页签里等假审阅服务放的两条意见到 */
async function shareAndWaitComments(page: Page) {
  await page.locator('[data-review-button]').click()
  await page.locator('[data-review-create]').click()
  await expect(page.locator('[data-review-link]')).toBeVisible({ timeout: 60_000 })
  // 关对话框：第一下 Esc 可能被焦点所在按钮的气泡接走（L-083），按「链接框还在不在」重试
  await expect(async () => {
    await page.keyboard.press('Escape')
    await expect(page.locator('[data-review-link]')).toBeHidden({ timeout: 2_000 })
  }).toPass({ timeout: 15_000 })
  await page.locator('[data-inspector-tab="review"]').click()
  await expect(page.locator('[data-review-comment]')).toHaveCount(2, { timeout: 60_000 })
}

async function addCard(page: Page, card: string, count: number) {
  const rail = page.locator('[data-rail="assets"]')
  if ((await rail.getAttribute('aria-expanded')) !== 'true') await rail.click()
  await expect(rail).toHaveAttribute('aria-expanded', 'true')
  const cardEl = page.locator(`[data-card="${card}"]`)
  await expect(cardEl).toBeVisible({ timeout: 30_000 })
  await cardEl.focus()
  await page.keyboard.press('Shift+Enter')
  await expect(page.locator('[data-object-id]')).toHaveCount(count, { timeout: 30_000 })
  await page.waitForTimeout(1200)
}

const env = () => ({ PATH: `${fakeCodexDir()}${path.delimiter}${process.env.PATH ?? ''}`, TAVOTTO_EXPERIMENTAL_SIWC: '0' })

test('单图审阅交给 Agent：两条意见 → 一张方案卡 → 应用（overrides 真变了）→ 两条意见都标已处理', { tag: '@feature:review.figure-hand-to-agent' }, async ({ app, page }) => {
  const a = await app({ planModel: 'review', figures: library(['Fig_rv_one']), env: env() })
  const doc = trackAutosave(page)
  await page.setViewportSize({ width: 1600, height: 1000 })
  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig_rv_one.pdf').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  await shareAndWaitComments(page)

  await page.locator('[data-change-plan-pill="run"]').click()
  const card = page.locator('[data-change-plan-card]')
  await expect(card).toHaveAttribute('data-change-plan-card', 'ready', { timeout: 120_000 })
  await expect(page.locator('[data-change-plan-batch-group]')).toHaveCount(0) // 单图不成组
  await page.locator('[data-change-plan-apply]').click()
  await expect(card).toHaveAttribute('data-change-plan-card', 'applied')
  await expect.poll(() => (doc.panels() ?? []).some(widened), { timeout: 30_000 }).toBe(true)
  await expect.poll(() => resolvedIds(page.request, a.baseURL), { timeout: 30_000 }).toEqual(['c_all', 'c_leg'])
})

test('排版审阅交给 Agent：三张图一组叠放、上一张 / 下一张翻得动、全部应用后三张图都改了、整页意见标已处理', { tag: '@feature:review.layout-hand-to-agent' }, async ({ app, page }) => {
  const stems = ['Fig_rv_a', 'Fig_rv_b', 'Fig_rv_c']
  const a = await app({ planModel: 'review', figures: library(stems), env: env() })
  const doc = trackAutosave(page)
  await page.setViewportSize({ width: 1600, height: 1000 })
  await page.goto(a.baseURL)
  for (const [i, s] of stems.entries()) await addCard(page, `${s}.pdf`, i + 1)
  await page.keyboard.press('Escape') // 不选图：整页排版的审阅
  await shareAndWaitComments(page)

  await page.locator('[data-change-plan-pill="run"]').click()
  // 一组：一张合并的审阅意见、三张卡叠成一摞（后面两张露边），只露当前那张
  const group = page.locator('[data-change-plan-batch-group]')
  await expect(group).toHaveCount(1, { timeout: 30_000 })
  await expect(group.locator('[data-change-plan-note-card]')).toHaveCount(1)
  await expect(group.locator('[data-change-plan-stack-behind]')).toHaveCount(2)
  await expect(group.locator('[data-change-plan-batch-card]')).toHaveCount(1)
  await expect(group.locator('[data-change-plan-batch-at]')).toHaveText('1 / 3')
  await expect(group.locator('[data-change-plan-batch-prev]')).toBeDisabled()

  // 全部出好之前「全部应用」灰着；出好后可点
  const applyAll = group.locator('[data-change-plan-batch-apply]')
  await expect(applyAll).toBeEnabled({ timeout: 180_000 })

  // 下一张：露出来的换成另一张图的卡，卡在视口里
  const first = await group.locator('[data-change-plan-batch-card]').getAttribute('data-change-plan-batch-card')
  await group.locator('[data-change-plan-batch-next]').click()
  await expect(group.locator('[data-change-plan-batch-at]')).toHaveText('2 / 3')
  const second = group.locator('[data-change-plan-batch-card]')
  await expect(second).not.toHaveAttribute('data-change-plan-batch-card', first!)
  await expect(second).toBeInViewport()
  await group.locator('[data-change-plan-batch-prev]').click()
  await expect(group.locator('[data-change-plan-batch-at]')).toHaveText('1 / 3')

  // 全部应用：三张图的 overrides 都有线宽 4；整页意见与图例那条都标已处理
  await applyAll.click()
  await expect.poll(() => (doc.panels() ?? []).filter(widened).length, { timeout: 30_000 }).toBe(3)
  await expect.poll(() => resolvedIds(page.request, a.baseURL), { timeout: 30_000 }).toEqual(['c_all', 'c_leg'])
})
