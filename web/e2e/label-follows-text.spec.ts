import type { Page } from '@playwright/test'
import { expect, test, waitForDocumentReady } from './fixtures'

/**
 * 贴着字的标注跟着字变宽变窄（ADR 0163 第 4 条的补充）：真浏览器排版，框的数值取自动保存的请求体。
 * 从「改字」与「改字号」两条入口各走一遍；用户自己拉宽的文字框照旧折行、宽度不动。
 */
type Obj = { id: string; type: string; text?: string; x: number; y: number; w: number; h: number }

const label = (id: string, over: object) => ({
  id, type: 'text', text: '馏出液', x: 40, y: 20, w: 11.4, h: 4.5, sizePt: 10.2, bold: true, italic: false,
  color: '#26323b', align: 'left', fontFamily: 'sans-serif', ...over,
})

async function open(page: Page, baseURL: string, objects: object[]) {
  const doc = { schema: 4, project: { id: 'labels', name: 'Labels' }, canvases: [{ id: 'c1', name: 'Canvas', page: { w: 120, h: 100 }, objects, guides: [] }], activeCanvasId: 'c1' }
  const saved = await fetch(`${baseURL}/api/layouts/Labels?target=project`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(doc) })
  expect(saved.ok, await saved.clone().text()).toBe(true)
  let objs = objects as Obj[]
  page.on('request', (r) => {
    if (r.method() === 'PUT' && /\/api\/autosave\//.test(r.url())) objs = (r.postDataJSON() as { canvases: { objects: Obj[] }[] }).canvases[0].objects
  })
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  await page.locator('[data-document-menu]').click()
  await page.getByRole('menuitem', { name: /^(打开(文档|排版)|Open)/ }).first().click()
  await page.getByRole('dialog').locator('[data-layout-row="Labels"]').click()
  await expect(page.locator('[data-canvas-stage] [data-object-id="t"]')).toBeVisible()
  return (id: string) => objs.find((o) => o.id === id)!
}

const box = (page: Page, id: string) => page.locator(`[data-canvas-stage] [data-object-id="${id}"]`)

async function retype(page: Page, id: string, text: string, done: 'escape' | 'click-away') {
  await box(page, id).dblclick()
  const editor = page.locator('[data-testid="canvas-text-editor"]')
  await expect(editor).toBeVisible()
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.type(text)
  if (done === 'escape') await page.keyboard.press('Escape')
  else {
    const s = (await page.locator('[data-canvas-stage]').boundingBox())!
    await page.mouse.click(s.x + s.width / 2, s.y + 60)
  }
  await expect(editor).toHaveCount(0)
}

for (const done of ['escape', 'click-away'] as const) {
  test(`贴字的标注：改长不折行、改短收回，锚点不动，撤销一次还原（${done}）`, { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
    const a = await app()
    const at = await open(page, a.baseURL, [label('t', {}), label('m', { y: 40, align: 'center' }), label('r', { y: 60, align: 'right' })])
    for (const [id, keep] of [['t', (o: Obj) => o.x], ['m', (o: Obj) => o.x + o.w / 2], ['r', (o: Obj) => o.x + o.w]] as const) {
      const before = { ...at(id) }
      await retype(page, id, '塔顶产品', done)
      await expect.poll(() => at(id).text).toBe('塔顶产品')
      await expect.poll(() => at(id).w).toBeGreaterThan(14)
      expect(at(id).h).toBeLessThan(6) // 一行
      expect(keep(at(id))).toBeCloseTo(keep(before), 2)
      await page.keyboard.press('ControlOrMeta+z')
      await expect.poll(() => [at(id).text, at(id).w]).toEqual(['馏出液', before.w])
    }
    await retype(page, 't', '水', done)
    await expect.poll(() => at('t').w).toBeLessThan(7)
  })
}

test('贴字的标注：在属性页改大字号也不折行（转过的一样）', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  const at = await open(page, a.baseURL, [label('t', {}), label('q', { y: 60, rotationDeg: 90 })])
  for (const id of ['t', 'q']) {
    const before = { ...at(id) }
    await box(page, id).click()
    const size = page.locator('[data-inspector] input, [data-inspector-panel] input, aside input').filter({ visible: true }).and(page.locator('[inputmode="decimal"]')).first()
    await size.fill('14')
    await size.press('Enter')
    await expect.poll(() => at(id).w).toBeGreaterThan(before.w * 1.3)
    expect(at(id).h).toBeLessThan(8) // 一行
  }
})

test('用户拉宽的文字框照旧折行；贴字的标注长到页边为止再折行', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  const at = await open(page, a.baseURL, [label('t', { w: 30 }), label('e', { x: 100, y: 50 })])
  await retype(page, 't', '这是一段比框更长所以要折行的说明', 'escape')
  await expect.poll(() => at('t').h).toBeGreaterThan(8)
  expect(at('t').w).toBe(30)
  await retype(page, 'e', '靠近页边的长标注', 'escape')
  await expect.poll(() => at('e').w).toBeCloseTo(20, 1)
  await expect.poll(() => at('e').h).toBeGreaterThan(8)
})
