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

async function open(page: Page, baseURL: string, objects: object[], size = { w: 120, h: 100 }) {
  const doc = { schema: 4, project: { id: 'labels', name: 'Labels' }, canvases: [{ id: 'c1', name: 'Canvas', page: size, objects, guides: [] }], activeCanvasId: 'c1' }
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
  const size = page.locator('[data-inspector-panel] [data-prop="sizePt"] input')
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

/**
 * 旧版保存、框高与文字不一致的带底色标注（样例直接手写，不是先打开再存出来的）：打开后的框与页面位置同 1.0.3。
 * 1.0.3 的写法：整像素读数（10.5 pt 单行 17.5 px → 18 px）与存值差超过 0.05 mm 就只改量出的那一边，x / y 不动
 * （竖排右边缘不动）。下面的期望值在 v1.0.3 的构建上跑「打开」这一条实测通过。
 * 唯一例外是存值恰为小数行高（绘图生成的稿）：不写，转过的底色与 1.0.3 相差不超过 0.07 mm。
 */
const LINE = (17.5 * 25.4) / 96
const LEGACY = (18 * 25.4) / 96
const PAGE = { w: 210, h: 130 }
const matrix = [['tall', 9], ['exact', LINE], ['short', 4.2]].flatMap(([fit, size], row) =>
  [['flat', 0, false], ['quarter', 90, false], ['slant', -32, false], ['column', 0, true]].flatMap(([turn, deg, vertical], group) =>
    (['left', 'center', 'right'] as const).map((align, i) => {
      const id = fit === 'tall' && turn === 'flat' && align === 'left' ? 't' : `${fit}-${turn}-${align}`
      return label(id, {
        text: 'A', sizePt: 10.5, bold: false, bg: '#ff00ff', align, rotationDeg: deg,
        x: 6 + (group * 3 + i) * 17, y: 12 + (row as number) * 40,
        ...(vertical ? { writingMode: 'vertical', w: size as number, h: 15 } : { w: 12, h: size as number }),
      }) as unknown as Obj & { align: string; rotationDeg: number; writingMode?: string }
    })))

/** 1.0.3 打开后存着的框 */
function opened(o: (typeof matrix)[number]) {
  const vertical = o.writingMode === 'vertical'
  const stored = vertical ? o.w : o.h
  if (Math.abs(stored - LINE) < 1e-6 || Math.abs(stored - LEGACY) <= 0.05) return o
  return vertical ? { ...o, x: o.x + o.w - LEGACY, w: LEGACY } : { ...o, h: LEGACY }
}

/** 底色（文字节点）在页面上的外接框 [左, 上, 右, 下]，mm */
const painted = (page: Page) => page.evaluate((pageW) => {
  const sheet = document.querySelector('[data-page-sheet]')!.getBoundingClientRect()
  const mm = pageW / sheet.width
  return Object.fromEntries([...document.querySelectorAll('[data-canvas-stage] [data-object-id]')].map((node) => {
    const r = node.querySelector('[data-text-body]')!.getBoundingClientRect()
    return [node.getAttribute('data-object-id')!, [(r.left - sheet.left) * mm, (r.top - sheet.top) * mm, (r.right - sheet.left) * mm, (r.bottom - sheet.top) * mm]]
  }))
}, PAGE.w)

/** 按框推出底色该落的位置：横排贴框上边、高为一行；竖排贴框右边、宽为一列；整体绕框心转 */
function paintedFrom(o: (typeof matrix)[number]) {
  const vertical = o.writingMode === 'vertical'
  const [x0, x1, y0, y1] = vertical ? [o.x + o.w - LINE, o.x + o.w, o.y, o.y + o.h] : [o.x, o.x + o.w, o.y, o.y + LINE]
  const [cx, cy, r] = [o.x + o.w / 2, o.y + o.h / 2, (o.rotationDeg * Math.PI) / 180]
  const corners = [[x0, y0], [x1, y0], [x0, y1], [x1, y1]].map(([x, y]) => [
    cx + (x - cx) * Math.cos(r) - (y - cy) * Math.sin(r), cy + (x - cx) * Math.sin(r) + (y - cy) * Math.cos(r),
  ])
  const xs = corners.map((c) => c[0])
  const ys = corners.map((c) => c[1])
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]
}

/** 首行（首列）起始边上按对齐方式取的点 */
function anchor(o: (typeof matrix)[number]) {
  const t = o.align === 'left' ? -0.5 : o.align === 'center' ? 0 : 0.5
  const [u, v] = o.writingMode === 'vertical' ? [o.w / 2, t * o.h] : [t * o.w, -o.h / 2]
  const r = (o.rotationDeg * Math.PI) / 180
  return [o.x + o.w / 2 + u * Math.cos(r) - v * Math.sin(r), o.y + o.h / 2 + u * Math.sin(r) + v * Math.cos(r)]
}

async function openMatrix(page: Page, baseURL: string) {
  const at = await open(page, baseURL, matrix, PAGE)
  type Row = (typeof matrix)[number]
  const read = (id: string) => at(id) as Row
  const boxes = () => matrix.map((o) => [read(o.id).x, read(o.id).y, read(o.id).w, read(o.id).h].map((v) => v.toFixed(2)).join())
  const want = matrix.map((o) => [opened(o).x, opened(o).y, opened(o).w, opened(o).h].map((v) => v.toFixed(2)).join())
  await expect.poll(boxes).toEqual(want)
  // 视图缓动结束后再量屏幕
  await expect(page.locator('[data-view-tweening]')).toHaveCount(0)
  const seen = await painted(page)
  for (const o of matrix) {
    const tolerance = o.id.startsWith('exact') ? 0.08 : 0.03
    paintedFrom(opened(o)).forEach((v, i) => expect(Math.abs(seen[o.id][i] - v), `${o.id} 边 ${i}`).toBeLessThan(tolerance))
  }
  return { read, boxes, want }
}

test('旧版框高与文字不一致的带底色标注：打开后的框与底色位置同 1.0.3', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  await openMatrix(page, a.baseURL)
})

test('打开旧版标注后改字号：从打开后的位置起对齐点不动，撤销回到打开后的样子', { tag: ['@feature:canvas.text-annotation'] }, async ({ app, page }) => {
  const a = await app()
  const { read, boxes } = await openMatrix(page, a.baseURL)
  const before = boxes()
  const points = matrix.map((o) => anchor(read(o.id)))
  await page.keyboard.press('ControlOrMeta+a')
  const size = page.locator('[data-inspector-panel] [data-prop="sizePt"] input')
  await size.fill('14')
  await size.press('Enter')
  const grown = (id: string) => { const o = read(id); return o.writingMode === 'vertical' ? o.w : o.h }
  await expect.poll(() => matrix.every((o) => grown(o.id) > 6)).toBe(true)
  matrix.forEach((o, i) => anchor(read(o.id)).forEach((v, k) => expect(Math.abs(v - points[i][k]), `${o.id} 轴 ${k}`).toBeLessThan(0.01)))
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(boxes).toEqual(before)
  await page.waitForTimeout(1500)
  expect(boxes()).toEqual(before)
})
