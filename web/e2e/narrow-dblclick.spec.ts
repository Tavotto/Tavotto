/**
 * 1024–1279（左右栏互斥）下双击图内文字（issue #3588）：第一次点击让属性栏换掉左栏、画布变宽、
 * 图按「适应」挪走，第二次点击仍停在原处——要打开的是第一次点中的那个文字的快捷编辑卡。
 */
import { expect, liveElementBox, test, waitForFigureEdit } from './fixtures'
import type { Page } from '@playwright/test'

/** 两次按下之间的间隔：人手双击的常见节奏。`mouse.dblclick` 零间隔，左右栏还没来得及换。 */
const GAP_MS = 120

/** 真实的两连击：指针不动，第二下 `detail = 2`，浏览器照常派发 dblclick。 */
async function doubleClick(page: Page, x: number, y: number) {
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.up()
  await page.waitForTimeout(GAP_MS)
  await page.mouse.down({ clickCount: 2 })
  await page.mouse.up({ clickCount: 2 })
}

/** 取景落定（补间走完、图的屏幕矩形连续两次一样）之后的目标矩形 */
async function settledBox(page: Page, gid: string) {
  let last = ''
  let box = { x: 0, y: 0, width: 0, height: 0 }
  await expect
    .poll(async () => {
      box = await liveElementBox(page, gid)
      const same = JSON.stringify(box) === last
      last = JSON.stringify(box)
      return same
    }, { intervals: [300] })
    .toBe(true)
  return box
}

async function openFigure(app: () => Promise<{ baseURL: string }>, page: Page) {
  const a = await app()
  await page.setViewportSize({ width: 1024, height: 688 })
  await page.goto(a.baseURL)
  await page.locator('[data-card="Fig1_kinetics.pdf"]').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
}

// 两处按下去的后果不同：图例项换栏后落在盖上来的属性栏底下，Y 轴标题那一点仍在画布上、但图已经挪开
const CASES = [
  { name: '图例项', gid: 'axes_0.legend.texts_0', text: 'Catalyst' },
  { name: 'Y 轴标题', gid: 'axes_0.ylabel', text: 'Conversion' },
]

for (const { name, gid, text } of CASES) {
  test(`素材开着时双击${name}，打开它的快捷编辑卡`, async ({ app, page }) => {
    await openFigure(app, page)
    // 指针离开素材抽屉后它会让位给属性栏；再从侧栏轨道把素材打开，回到「素材开着、属性栏收着、图在适应位置」
    await page.mouse.move(600, 640)
    await expect(page.locator('[data-left-drawer]')).toHaveCount(0)
    await page.locator('[data-rail="assets"]').click()
    await expect(page.locator('[data-left-drawer]')).toBeVisible()
    await expect(page.locator('[data-inspector-panel]')).toHaveCount(0)
    const before = await settledBox(page, gid)

    await doubleClick(page, before.x + before.width / 2, before.y + before.height / 2)

    const card = page.locator('[data-quick-popover]')
    await expect(card).toBeVisible()
    // 认的是「哪一个元素」，不只是「开了一张卡」
    await expect(card.locator('[data-rich-mode]')).toContainText(text)
    await expect(page.locator('[data-inspector-panel]')).toBeVisible()
    await expect(page.locator('[data-left-drawer]')).toHaveCount(0)
    // 前提没落空：第一次点击之后图确实从指针下挪开了
    const after = await settledBox(page, gid)
    expect(Math.abs(after.x - before.x)).toBeGreaterThan(before.width / 2)
  })
}
