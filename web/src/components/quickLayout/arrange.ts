/** 候选区的三种摆法（大图 + 一列 / 2x2 / 一行并排）与窗口放不下时的网格。纯计算，单位 px。 */

export const GAP = 12
/** 卡格内边距 */
export const PAD = 10
/** 卡格里页面以外占掉的高度：上下内边距 + 名称行 + 页面与名称行的间距 */
const CHROME = PAD * 2 + 24 + 8
/** 尽量一屏比全；低于这个比例（px / mm）连版式都看不清，才滚动 */
const MIN_S = 1.05
const MAX_S = 5

export interface Page {
  w: number
  h: number
}
export interface CellBox {
  /** px / mm */
  s: number
  cellW: number
  cellH: number
}
export interface Arrangement {
  kind: 'lead' | 'grid'
  cols: number
  cells: CellBox[]
}

/** 每页各按自己的格子等比放到最大（不强求各页同一比例） */
const fitPage = (p: Page, cellW: number, cellH: number): CellBox => ({
  s: Math.max(0, Math.min((cellW - PAD * 2) / p.w, (cellH - CHROME) / p.h, MAX_S)),
  cellW,
  cellH,
})

/** 卡格等大并撑满候选区。列数按页面形状挑：页面能显示得最大的那种；相差不到一成时取列数少的 */
function fitGrid(pages: Page[], w: number, h: number): Arrangement {
  const maxW = Math.max(...pages.map((p) => p.w))
  const maxH = Math.max(...pages.map((p) => p.h))
  // 只考虑排得整齐的列数（不留落单的一格）
  const tries = pages
    .map((_, i) => i + 1)
    .filter((c) => pages.length % c === 0)
    .map((cols) => {
      const rows = pages.length / cols
      const cellW = (w - (cols + 1) * GAP) / cols
      const share = (h - (rows + 1) * GAP) / rows
      const s = Math.min((cellW - PAD * 2) / maxW, (share - CHROME) / maxH, MAX_S)
      return { cols, cellW, share, s }
    })
  const best = Math.max(...tries.map((t) => t.s))
  let pick = tries.find((t) => t.s >= best * 0.9) ?? tries[0]
  // 哪种排法都放不下（窗口很小）：按可读比例排，纵向滚动
  if (best < MIN_S) pick = [...tries].reverse().find((t) => (t.cellW - PAD * 2) / maxW >= MIN_S * 0.95) ?? tries[0]
  const s = Math.min((pick.cellW - PAD * 2) / maxW, Math.max(pick.s, MIN_S))
  const cellH = Math.max(pick.share, maxH * s + CHROME)
  return { kind: 'grid', cols: pick.cols, cells: pages.map((p) => fitPage(p, pick.cellW, cellH)) }
}

/** 推荐版的页面被卡格宽度卡住、显示宽度又不到展示区这个比例 = 看不清 */
const LEAD_MIN_SHARE = 0.4

/**
 * 三、四个候选：左大右叠 / 2x2 / 一行并排都算一遍，取各页显示面积之和最大的；任何一页的显示宽度低于它在一行
 * 并排时的八成，那种摆法就不用。其余个数、或窗口小到一行看不清时照网格排。第一个候选（推荐版）占左侧大格。
 * 三个及以上时还有一条：推荐版先要看得清——扁页被挤得太窄就让它占半个展示区宽：四个排两行两列，三个左大右两格。
 */
export function arrange(pages: Page[], w: number, h: number): Arrangement {
  const n = pages.length
  const colW = (cols: number) => (w - (cols + 1) * GAP) / cols
  const rowH = (rows: number) => (h - (rows + 1) * GAP) / rows
  const grid = (cols: number): Arrangement => ({
    kind: 'grid',
    cols,
    cells: pages.map((p) => fitPage(p, colW(cols), rowH(Math.ceil(n / cols)))),
  })
  const lead = (): Arrangement => ({ kind: 'lead', cols: 2, cells: pages.map((p, i) => fitPage(p, colW(2), rowH(i ? n - 1 : 1))) })
  const legible = (a: Arrangement) => {
    const [p, c] = [pages[0], a.cells[0]]
    const widthBound = (c.cellW - PAD * 2) / p.w <= (c.cellH - CHROME) / p.h
    return n >= 3 && widthBound && p.w * c.s < w * LEAD_MIN_SHARE ? (n === 4 ? grid(2) : lead()) : a
  }
  const row = n === 3 || n === 4 ? grid(n) : null
  if (!row || row.cells.some((c) => c.s < MIN_S)) return legible(fitGrid(pages, w, h))
  const area = (a: Arrangement) => a.cells.reduce((sum, c, i) => sum + pages[i].w * pages[i].h * c.s * c.s, 0)
  const wideEnough = (a: Arrangement) => a.cells.every((c, i) => c.s >= row.cells[i].s * 0.8)
  return legible([lead(), ...(n === 4 ? [grid(2)] : []), row].filter(wideEnough).reduce((best, a) => (area(a) > area(best) ? a : best)))
}
