import type { Page } from '@playwright/test'
import { addSecondFigure, expect, test, waitForFigureEdit } from './fixtures'

/**
 * 一键排版格子版面板。求解组件是闭源的、CI 里没有，这里只把它那几个接口（和授权状态）打桩；
 * 图、画布、预览出图与撤销都是真的。
 */
type Body = { panels: { key: string; box: number[]; patches: unknown[] }[]; options: { group_adjacent: boolean } }

const CANDIDATES = [
  { id: 'g1', name_code: 'columns', columns: 2, rows: 1, recommended: true, renumber: false },
  { id: 'g2', name_code: 'rows', columns: 1, rows: 2, recommended: false, renumber: false },
]

function solve(body: Body, columns: number) {
  const W = columns === 1 ? 90 : 150
  const cell = (W - 3 * (columns - 1)) / columns
  let y = 2
  let rowHeight = 0
  const panels = body.panels.map((p, i) => {
    const h = (cell * p.box[3]) / p.box[2]
    if (i && i % columns === 0) {
      y += rowHeight + 3
      rowHeight = 0
    }
    rowHeight = Math.max(rowHeight, h)
    return { key: p.key, box: [(i % columns) * (cell + 3), y, cell, h], patches: p.patches }
  })
  return { ok: true, panels, labels: [], notes: [], spec_changes: [], page: { w: W, h: y + rowHeight + 2 }, grid: null, replay_required: false }
}

async function stubComponent(page: Page, lists: Body[]) {
  await page.route((u) => u.pathname === '/api/license/status', (r) =>
    r.fulfill({ json: { enabled: true, licensed: true, features: ['quick-layout'], state: 'active', exp: null, email_hint: '', needs_refresh: false } }))
  await page.route((u) => u.pathname === '/api/pro/quick-layout/grid/available', (r) => r.fulfill({ json: { available: true } }))
  await page.route((u) => u.pathname === '/api/pro/quick-layout/grid', (r) => {
    const body = r.request().postDataJSON() as Body
    lists.push(body)
    const candidates = CANDIDATES.map((c) => ({ ...c, page: solve(body, c.columns).page }))
    return r.fulfill({ json: { ok: true, job: `j${lists.length}`, candidates, ignored_options: ['same_size', 'inner_reorder'], reason: null } })
  })
  await page.route((u) => u.pathname.startsWith('/api/pro/quick-layout/grid/'), (r) => {
    if (r.request().method() === 'DELETE') return r.fulfill({ json: { ok: true } })
    if (r.request().method() === 'GET') return r.fallback()
    const id = new URL(r.request().url()).pathname.split('/').pop()
    const candidate = CANDIDATES.find((c) => c.id === id)!
    const result = solve(lists.at(-1)!, candidate.columns)
    return r.fulfill({ json: { ok: true, candidate: { ...candidate, page: result.page }, result } })
  })
}

test('一键排版面板：换选项后重新列候选，应用另一种排法，撤销一次还原', {
  tag: '@feature:canvas.quick-layout-grid',
}, async ({ app, page }) => {
  const a = await app()
  const lists: Body[] = []
  await stubComponent(page, lists)
  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  await page.keyboard.press('Escape')
  await addSecondFigure(page)

  const panels = page.locator('[data-object-id]')
  const boxes = () => panels.evaluateAll((els) => els.map((e) => {
    const r = e.getBoundingClientRect()
    return [r.x, r.y, r.width, r.height].map(Math.round)
  }))
  const dialog = page.locator('[data-dialog="quick-layout"]')
  const apply = dialog.locator('[data-layout-apply]')

  await page.locator('[data-quick-layout-run]').click()
  await expect(dialog.locator('[data-layout-candidate] img')).toHaveCount(2, { timeout: 60_000 })
  await expect(dialog.locator('[data-layout-candidate] img').first()).toBeInViewport({ ratio: 1 })
  // 打开面板只看不改；基线在这之后取
  const before = await boxes()

  await dialog.locator('[data-layout-check="group_adjacent"]').click()
  await expect.poll(() => lists.length).toBe(2)
  expect(lists[1].options.group_adjacent).toBe(false)
  await expect(apply).toBeEnabled({ timeout: 60_000 })

  await dialog.locator('[data-layout-candidate="g2"]').click()
  await apply.click()
  await expect(dialog).toHaveCount(0)
  await expect.poll(boxes).not.toEqual(before)

  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(boxes).toEqual(before)
})
