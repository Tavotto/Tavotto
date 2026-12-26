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
  await page.locator('[data-open-document]').click()
  await page.locator('[data-layout-row="Labels"]').click()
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
    const size = page.locator('[data-inspector-panel] [data-prop="sizePt"] input')
    await size.fill('14')
    await size.press('Enter')
    await expect.poll(() => at(id).w).toBeGreaterThan(before.w * 1.3)
    expect(at(id).h).toBeLessThan(8) // 一行
  }
})

test('框比字宽、放大后才贴字的标注：撤销与重做逐值回原，之后改字号照常判定', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  const h = 10.5 * 25.4 / 72 * 1.25
  const wide = { text: 'HCN 甲', sizePt: 10.5, bold: false, w: 20, h }
  const at = await open(page, a.baseURL, [
    label('t', { ...wide, x: 40, y: 40, rotationDeg: 90 }),
    label('flat', { ...wide, x: 10, y: 12 }),
    label('middle', { ...wide, x: 45, y: 72, align: 'center', rotationDeg: 32 }),
    label('end', { ...wide, x: 80, y: 14, align: 'right' }),
  ])
  const ids = ['t', 'flat', 'middle', 'end']
  const size = page.locator('[data-inspector-panel] [data-prop="sizePt"] input').first()
  const setSize = async (id: string, pt: number) => {
    await size.fill(String(pt))
    await size.press('Enter')
    await expect.poll(() => (at(id) as Obj & { sizePt: number }).sizePt).toBe(pt)
  }
  const geometry = (id: string) => [at(id).x, at(id).y, at(id).w, at(id).h].map((v) => v.toFixed(3)).join()
  const snapshot = () => ids.map(geometry)
  const history = async (keys: string, want: string[]) => {
    await page.keyboard.press(keys)
    await expect.poll(snapshot).toEqual(want)
    // 错的收框发生在撤销之后的布局里：再等一轮自动保存，确认没有被改走
    await page.waitForTimeout(1500)
    expect(snapshot()).toEqual(want)
  }
  const undo = 'ControlOrMeta+z'
  const redo = 'ControlOrMeta+Shift+z'
  // 打开后存一次盘，取到起点
  await box(page, 'flat').click()
  await setSize('flat', 11)
  await page.keyboard.press(undo)
  await expect.poll(() => (at('flat') as Obj & { sizePt: number }).sizePt).toBe(10.5)
  const start = snapshot()

  for (const id of ids) {
    await box(page, id).click()
    await setSize(id, 14)
    await page.waitForTimeout(1500)
    expect(at(id).w).toBe(20)
    const big = snapshot()
    await history(undo, start)
    await history(redo, big)
    await history(undo, start)
  }

  // 全选一起改
  await page.keyboard.press('ControlOrMeta+a')
  await setSize('t', 14)
  await page.waitForTimeout(1500)
  await history(undo, start)

  // 连改三次（14 时贴字，16 时框跟着变宽并进同一条历史），连撤三次
  await box(page, 't').click()
  const steps = [start]
  for (const pt of [12, 14, 16]) {
    await setSize('t', pt)
    await page.waitForTimeout(1500)
    steps.push(snapshot())
  }
  expect(at('t').w).toBeGreaterThan(20.5)
  await history(undo, steps[2])
  await history(undo, steps[1])
  await history(undo, steps[0])

  // 撤销之后再改字号，按放回来的样子判：此时框比字宽，不跟
  await setSize('t', 11)
  await page.waitForTimeout(1500)
  expect(at('t').w).toBe(20)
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

/** 取第一行顶边按对齐方式留下的实际落点。绕未转框的中心转正角（屏幕 y 向下）。 */
function labelOrigin(o: Obj, angle: number, anchor: number) {
  const radians = angle * Math.PI / 180
  const dx = (anchor - 0.5) * o.w
  return {
    x: o.x + o.w / 2 + dx * Math.cos(radians) + o.h / 2 * Math.sin(radians),
    y: o.y + o.h / 2 + dx * Math.sin(radians) - o.h / 2 * Math.cos(radians),
  }
}

test('机理图的单行标签保留毫米框高，缩放后不把整数像素写进原稿', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  // 10.5 pt × 1.25 对应 17.5 CSS px，整像素量高会多出 0.132 mm。
  const mm = 10.5 * 25.4 / 72 * 1.25
  const probes = [
    label('flat', { text: 'S(2)', x: 15, y: 35, sizePt: 10.5, h: mm, w: 18 }),
    label('turn', { text: 'HCN1', x: 50, y: 43, sizePt: 10.5, h: mm, w: 20, rotationDeg: 90 }),
    label('oxide', { text: 'RuO₂', x: 80, y: 32, sizePt: 10.5, h: mm, w: 20, rotationDeg: -32 }),
  ]
  const at = await open(page, a.baseURL, [label('t', { y: 70 }), ...probes])
  // 静默写回不一定触发保存。另改图例，请求体中检查同页所有对象。
  await retype(page, 't', 'Ion', 'escape')
  await expect.poll(() => at('t').text).toBe('Ion')
  const element = box(page, 'turn')
  const width = (await element.boundingBox())!.width
  await page.keyboard.press('ControlOrMeta+-')
  const tween = page.locator('[data-world-transform][data-view-tweening]')
  await expect.poll(async () => (await tween.count()) === 0 ? (await element.boundingBox())!.width : width).toBeLessThan(width * 0.96)
  await retype(page, 't', 'Ions', 'escape')
  await expect.poll(() => at('t').text).toBe('Ions')
  for (const { id, x, y, w } of probes) {
    expect(at(id)).toMatchObject({ x, y, w })
    expect(at(id).h).toBeCloseTo(mm, 3)
  }
})

test('斜排与直角机理标签同时变宽变高时仍锚在引线处，撤销一次复原', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  const settings = [
    { id: 't', angle: 90, align: 'left', keep: 0, y: 18 },
    { id: 'oblique', angle: -31, align: 'right', keep: 1, y: 49 },
    { id: 'middle', angle: 37, align: 'center', keep: 0.5, y: 79 },
  ]
  const at = await open(page, a.baseURL, settings.map(({ id, angle, align, y }) =>
    label(id, { rotationDeg: angle, align, y, h: 10.2 * 25.4 / 72 * 1.25 })))
  for (const { id, angle, keep } of settings) {
    const initial = { ...at(id) }
    const start = labelOrigin(initial, angle, keep)
    await box(page, id).click()
    const size = page.locator('[data-inspector-panel] [data-prop="sizePt"] input')
    await size.fill('15')
    await size.press('Enter')
    await expect.poll(() => at(id).w).toBeGreaterThan(initial.w * 1.3)
    await expect.poll(() => at(id).h).toBeGreaterThan(initial.h * 1.25)
    const end = labelOrigin(at(id), angle, keep)
    expect(end.x).toBeCloseTo(start.x, 2)
    expect(end.y).toBeCloseTo(start.y, 2)
    await page.keyboard.press('ControlOrMeta+z')
    await expect.poll(() => at(id).w).toBeCloseTo(initial.w, 3)
    expect(at(id).h).toBeCloseTo(initial.h, 3)
    expect(at(id).x).toBeCloseTo(initial.x, 3)
    expect(at(id).y).toBeCloseTo(initial.y, 3)
  }
})

test('带描边的竖排标签加大字号，首列落点不动，撤销重做保留原行长', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  const borderPt = 0.45
  const padding = 0.8
  const angle = -37
  const width = (sizePt: number) => (sizePt * 1.25 + borderPt * 2) * 25.4 / 72 + 2 * padding
  const origin = (o: Obj) => {
    // 竖排右对齐的最后一个字贴在右下角。比较这个点在页面上的位置。
    const r = angle * Math.PI / 180
    return [
      o.x + o.w / 2 + o.w / 2 * Math.cos(r) - o.h / 2 * Math.sin(r),
      o.y + o.h / 2 + o.w / 2 * Math.sin(r) + o.h / 2 * Math.cos(r),
    ]
  }
  const at = await open(page, a.baseURL, [label('t', {
    text: '电荷', sizePt: 10.5, writingMode: 'vertical', align: 'right', rotationDeg: angle,
    borderColor: '#4e6a67', borderPt, padding, w: width(10.5), h: 23, x: 45, y: 35,
  })])
  const saved = { ...at('t') }
  const start = origin(saved)
  await box(page, 't').click()
  const size = page.locator('[data-inspector-panel] [data-prop="sizePt"] input')
  await size.fill('15')
  await size.press('Enter')
  await expect.poll(() => at('t').w).toBeGreaterThan(saved.w + 1)
  const enlarged = { ...at('t') }
  expect(Math.abs(enlarged.w - width(15))).toBeLessThan(0.02)
  expect(enlarged.h).toBe(saved.h)
  const end = origin(enlarged)
  expect(end[0]).toBeCloseTo(start[0], 2)
  expect(end[1]).toBeCloseTo(start[1], 2)
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(() => at('t').w).toBeCloseTo(saved.w, 3)
  expect(at('t').x).toBeCloseTo(saved.x, 3)
  expect(at('t').y).toBeCloseTo(saved.y, 3)
  expect(at('t').h).toBe(saved.h)
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect.poll(() => at('t').w).toBeCloseTo(enlarged.w, 3)
  expect(at('t').x).toBeCloseTo(enlarged.x, 3)
  expect(at('t').y).toBeCloseTo(enlarged.y, 3)
  expect(at('t').h).toBe(saved.h)
})

test('密集图中单改图例，保留其他 48 个标签的框、引线、位点及两层组名', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  // 每个短标注都有独立的位点和引线，每一排再组成一组。避免只有整数行高的测试稿。
  const sites = Array.from({ length: 48 }, (_, i) => {
    const col = i % 6
    const row = Math.floor(i / 6)
    const strip = 'g_strip' + row
    const site = 'g_site' + i
    const ancestry = {
      groupId: site, groupPath: [strip, site],
      groupNames: { [strip]: 'Section ' + (row + 1), [site]: 'Site ' + (i + 1) },
    }
    const x = 4 + col * 19
    const y = 5 + row * 10
    const sizePt = [7.25, 8.5, 9.1, 9.85, 10.5, 11.3][col]
    const rotationDeg = [0, -13.5, 23, 0, -18, 18][col]
    const h = sizePt * 25.4 / 72 * 1.25
    const tag = {
      ...label('t_' + i, {}), ...ancestry, x: x + 6, y, w: 10.2, h,
      text: 'S' + (i + 1), sizePt, rotationDeg, bold: false,
    }
    const marker = {
      id: 's_' + i, type: 'shape', shape: 'ellipse', x, y: y + h / 2 - 0.9, w: 1.8, h: 1.8,
      fill: '#b4cec8', color: '#415b60', strokePt: 0.55, ...ancestry,
    }
    const leader = {
      id: 'a_' + i, type: 'arrow', x: x + 1.8, y: y + h / 2 - 0.005, w: 3.5, h: 0.01,
      color: '#567174', strokePt: 0.5, head: 'none', headEnd: 'none',
      start: { rx: 0, ry: 0.5 }, end: { rx: 1, ry: 0.5 }, ...ancestry,
    }
    return { marker, leader, tag }
  })
  const objects = sites.flatMap(({ tag, leader, marker }) => [marker, leader, tag])
  const at = await open(page, a.baseURL, [label('t', { y: 88, text: 'Sites', w: 23 }), ...objects])
  await expect(page.locator('[data-canvas-stage] [data-text-body]')).toHaveCount(49)
  await retype(page, 't', 'Surface sites', 'escape')
  await expect.poll(() => at('t').text).toBe('Surface sites')
  for (const o of objects) {
    // 逐值对账。人工指定的位置、尺寸与嵌套结构必须保留，有意修改的图例除外。
    const { id, type, x, y, w, h, groupId, groupPath, groupNames } = o
    expect(at(id)).toMatchObject({ id, type, x, y, w, h, groupId, groupPath, groupNames })
  }
  for (const { tag, marker, leader } of sites) {
    expect(at(tag.id).text).toBe(tag.text)
    expect(at(marker.id)).toMatchObject({ fill: marker.fill, shape: marker.shape })
    expect(at(leader.id)).toMatchObject({ start: leader.start, end: leader.end })
  }
})
