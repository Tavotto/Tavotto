import path from 'node:path'
import type { Locator, Page } from '@playwright/test'
import { expect, test } from './fixtures'

/**
 * 删除画布之前先存一个「删除画布前」节点（ADR 0101 修订）。
 *
 * 自动节点的停顿注入成 10 分钟：这条用例里唯一可能含有这张画布的节点就是「删除画布前」那一个，
 * 所以「找得回来」只能是它的功劳。
 */

const SHOTS = process.env.TAVOTTO_E2E_SHOTS

async function only(loc: Locator, timeout?: number): Promise<Locator> {
  await expect(loc).toHaveCount(1, timeout ? { timeout } : undefined)
  return loc
}

const canvasText = (page: Page, text: string) =>
  page.locator('[data-canvas-stage]').getByText(text, { exact: true })

async function addText(page: Page, text: string) {
  await (await only(page.locator('[data-tool="text"]'))).click()
  await (await only(page.locator('[data-canvas-stage]'))).click({ position: { x: 420, y: 240 } })
  await page.keyboard.type(text)
  await page.keyboard.press('Escape')
  await expect(canvasText(page, text)).toBeVisible()
}

test('删除刚建的画布：删除前存进时间线，从「删除画布前」恢复后画布和内容都回来', { tag: '@feature:canvas.delete-recoverable' }, async ({
  app,
  page,
}) => {
  test.setTimeout(180_000)
  await page.addInitScript(() => {
    ;(window as unknown as Record<string, unknown>).__TAVOTTO_TIMELINE_TIMING__ = { debounceMs: 600_000, minGapMs: 600_000 }
  })
  const a = await app()
  await page.goto(a.baseURL)
  await (await only(page.locator('[data-card="Fig1_kinetics.pdf"]'), 30_000)).dblclick()
  await (await only(page.locator('[data-context-back]'))).click()

  const rail = await only(page.locator('[data-rail="outline"]'))
  if ((await rail.getAttribute('aria-expanded')) !== 'true') await rail.click()
  const rows = page.locator('[data-canvas-row]')
  await expect(rows).not.toHaveCount(0)
  const ids = () => rows.evaluateAll((els) => els.map((el) => el.getAttribute('data-canvas-row')!))
  const kept = await ids()

  // 新建一张画布，写一行字，随即删除
  await (await only(page.locator('[data-canvas-new]'))).click()
  await expect(rows).toHaveCount(kept.length + 1)
  const doomedId = (await ids()).find((id) => !kept.includes(id))!
  await addText(page, '临时画布标注')
  const doomed = await only(page.locator(`[data-canvas-row="${doomedId}"]`))
  await doomed.click({ button: 'right' })
  const items = page.locator('[role="menu"] [role="menuitem"]')
  await expect(items.last()).toBeVisible()
  await items.last().click() // 删除是菜单最后一项
  await (await only(page.locator('[data-confirm-ok]'))).click()

  // 只有一次确认（节点存下了，不再问第二次），画布没了
  await expect(doomed).toHaveCount(0, { timeout: 15_000 })
  expect(await ids()).toEqual(kept)
  await expect(page.locator('[data-confirm-ok]')).toHaveCount(0)
  await expect(canvasText(page, '临时画布标注')).toHaveCount(0)

  // 时间线里有「删除画布前」，用它恢复
  await (await only(page.locator('[data-inspector-tab="timeline"]'))).click()
  const drawer = await only(page.locator('[data-timeline-panel]'))
  const node = drawer.locator('[data-timeline-node]', {
    has: page.locator('[data-timeline-moment="before_delete_canvas"]'),
  })
  await expect(node).toHaveCount(1, { timeout: 15_000 })
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'canvas-delete-node.png') })
  await (await only(node.locator('[data-timeline-row]'))).click()
  await (await only(page.locator('[data-timeline-card-enlarge]'))).click()
  const preview = await only(page.locator('[data-dialog="timeline-preview"]'))
  await expect(preview.getByText('临时画布标注', { exact: true })).toBeVisible()
  await (await only(preview.locator('[data-timeline-preview-restore]'))).click()
  await (await only(page.locator('[data-confirm-ok]'))).click() // 节点存的是整份项目：恢复前产品会再确认一次
  await expect(preview).toHaveCount(0)

  await expect(rows).toHaveCount(kept.length + 1)
  await (await only(doomed)).click()
  await expect(canvasText(page, '临时画布标注')).toBeVisible()
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'canvas-delete-restored.png') })
})
