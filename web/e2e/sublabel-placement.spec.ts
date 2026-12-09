import { addSecondFigure, expect, test } from './fixtures'

/**
 * 面板序号 (a)(b)(c) 落位（真浏览器）：点工具条「序号」后，每个序号的画出来的盒子
 * 与它所在那张图里的刻度标签（matplotlib SVG 的 `xtick_*` / `ytick_*` 组）都不相交。
 * 单测在 `lib/subLabelPlacement.test.ts`（纯函数）与 `store/subLabelsAction.test.ts`（动作层）；
 * 这里只放 jsdom 量不到的：序号的屏幕盒子 vs 图里刻度文字的屏幕盒子。
 * 定位认稳定 `data-*`：`data-object-id` / `data-canvas-toolbar`。
 */
interface Render {
  w: number
  h: number
  ticks: number[][]
  /** figure.ink_bbox：内容外框 [x0, y0, x1, y1]（图幅分数） */
  ink: number[] | null
}

test('点「序号」：序号不压任何一张图的刻度标签；再点一次不叠', async ({ app, page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const a = await app()
  // 引擎每次渲染给的 manifest：按图名留最新一份的图幅与刻度标签框
  const byStem = new Map<string, Render>()
  const renders = () => [...byStem.values()]
  page.on('response', async (r) => {
    if (!r.url().includes('/api/engine/render')) return
    try {
      const j = (await r.json()) as { manifest?: { stem: string; size_mm: number[]; elements: { gid: string; role: string; bbox: number[]; ink_bbox?: number[] }[] } }
      if (!j.manifest) return
      const m = j.manifest
      byStem.set(m.stem, { w: m.size_mm[0], h: m.size_mm[1], ticks: m.elements.filter((e) => e.role === 'ticklabel').map((e) => e.bbox), ink: m.elements.find((e) => e.gid === 'figure')?.ink_bbox ?? null })
    } catch {
      /* 非 JSON 响应：忽略 */
    }
  })
  await page.goto(a.baseURL)
  const card = page.locator('[data-card="Fig1_kinetics.pdf"]')
  await expect(card).toHaveCount(1, { timeout: 30_000 })
  await card.dblclick()
  await addSecondFigure(page)

  // 进第一张图的图内编辑再退出：引擎会把两张图都渲染一遍（权威 manifest），序号才有图内几何可读
  const objs = page.locator('[data-object-id]')
  const first = (await objs.first().boundingBox())!
  await page.mouse.click(first.x + first.width / 2, first.y + first.height / 2)
  await page.keyboard.press('Enter')
  await expect(page.locator('[data-element-svg] > svg')).toBeVisible({ timeout: 60_000 })
  await expect.poll(() => byStem.size, { timeout: 60_000, message: '两张图都应被引擎渲染过' }).toBe(2)
  await page.keyboard.press('Escape')

  const btn = page.locator('[data-canvas-toolbar] [data-sub-labels]')
  await expect(btn).toHaveCount(1)
  await btn.click()

  const measure = (renders: Render[]) =>
    page.evaluate((rs) => {
      const box = (r: DOMRect) => ({ left: r.left, top: r.top, right: r.right, bottom: r.bottom })
      const objs = [...document.querySelectorAll('[data-object-id]')]
      const isLabel = (o: Element) => /^\([a-z]\)$/.test(((o as HTMLElement).innerText ?? '').trim())
      // 序号里真正画字的那一块（对象盒子比字大，量字的包围盒）
      const glyph = (o: Element) => {
        const r = document.createRange()
        r.selectNodeContents(o)
        return box(r.getBoundingClientRect())
      }
      const labels = objs.filter(isLabel).map((o) => ({ text: (o as HTMLElement).innerText.trim(), box: glyph(o) }))
      // 图在排版画布上是位图：刻度标签的位置取引擎渲染它时给的 manifest（图幅分数坐标），
      // 按「对象盒子长宽比 = 图幅长宽比」认出哪张图对哪份 manifest，再换算成屏幕盒子
      const ticks: { left: number; top: number; right: number; bottom: number }[] = []
      const inks: { left: number; top: number; right: number; bottom: number }[] = []
      for (const o of objs) {
        if (isLabel(o) || !o.querySelector('img, [data-element-svg]')) continue
        const r = o.getBoundingClientRect()
        for (const m of rs) {
          if (Math.abs(r.width / r.height - m.w / m.h) > 0.03 * (m.w / m.h)) continue
          if (m.ink) inks.push({ left: r.left + m.ink[0] * r.width, top: r.top + m.ink[1] * r.height, right: r.left + m.ink[2] * r.width, bottom: r.top + m.ink[3] * r.height })
          for (const [x, y, w, h] of m.ticks)
            ticks.push({ left: r.left + x * r.width, top: r.top + y * r.height, right: r.left + (x + w) * r.width, bottom: r.top + (y + h) * r.height })
        }
      }
      return { labels, ticks, inks }
    }, renders)

  await expect.poll(async () => (await measure(renders())).labels.length, { timeout: 15_000 }).toBe(2)
  const { labels, ticks, inks } = await measure(renders())
  expect(ticks.length, '没有量到图里的刻度标签（引擎的 manifest 没收到？）' + JSON.stringify([...byStem].map(([k, v]) => [k, v.w, v.h, v.ticks.length])) + JSON.stringify(await page.evaluate(() => [...document.querySelectorAll('[data-object-id]')].map((o) => [o.getBoundingClientRect().width, o.getBoundingClientRect().height, !!o.querySelector('img, [data-element-svg]'), (o as HTMLElement).innerText.slice(0, 8)])))).toBeGreaterThan(0)
  expect(inks.length, '两张图都应量到内容外框（ink_bbox）').toBe(2)
  const hit = (a: { left: number; top: number; right: number; bottom: number }, b: typeof a) =>
    Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5
  for (const l of labels) {
    // 序号整个在图的内容外框外面（旧位置在可见框内左上，压在内容上）
    for (const k of inks) expect(hit(l.box, k), JSON.stringify({ label: l, ink: k })).toBe(false)
    for (const t of ticks) {
      const overlap = Math.min(l.box.right, t.right) - Math.max(l.box.left, t.left) > 0.5 && Math.min(l.box.bottom, t.bottom) - Math.max(l.box.top, t.top) > 0.5
      expect(overlap, JSON.stringify({ label: l, tick: t })).toBe(false)
    }
  }

  // 再点一次：旧序号先移除，数量不变
  await btn.click()
  await expect.poll(async () => (await measure(renders())).labels.length, { timeout: 10_000 }).toBe(2)
})
