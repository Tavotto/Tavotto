import type { PageSetup } from '@/types/document'

/**
 * 「全部添加到画布」一次放 N 张图的格子（体验报告 v3.1 第 1 条，本批专用；单张加图与「一键排版」不走这里）。
 *
 * 点击时按本批总数 N 与纸面比例**一次算好**行列与每个格子（mm，留页边与间距），清单里第 i 项占第 i 格：
 * 已有的图立即放进自己的格，待生成的图生成后放进自己的格——先到后到不影响位置，没生成出来的那一格留空、不重排别的图。
 * 图在格内**等比缩小、居中，不放大、不裁剪**；格与格互不相交、都在页面可用区内。不对齐坐标轴、不统一字号（那是 Pro 的事）。
 */
export type Cell = { x: number; y: number; w: number; h: number }

/** 页边：页面自己没设（0）时也留这么多，图不贴着纸边 */
export const BATCH_MIN_INSET = 6

/** 格与格之间的空隙（mm）：比常规摆放的 3 mm 松一些，图缩小之后行与行不显得贴 */
export const BATCH_GAP = 5

/** 选行列时假定的图宽高比（科研图常见的 4:3）：只用来比较「哪种行列让格子里的图更大」 */
const TYPICAL_ASPECT = 4 / 3

/** 在 `area` 里切 N 个格子（选行列让 4:3 的图在格里最大；行优先） */
function gridIn(area: Cell, n: number, gap: number): Cell[] {
  let best: { cols: number; rows: number; score: number } | null = null
  for (let cols = 1; cols <= n; cols++) {
    const rows = Math.ceil(n / cols)
    const cw = (area.w - (cols - 1) * gap) / cols
    const ch = (area.h - (rows - 1) * gap) / rows
    if (cw <= 0 || ch <= 0) continue
    // 装一张 4:3 的图，在这个格里最宽能有多宽
    const score = Math.min(cw, ch * TYPICAL_ASPECT)
    if (!best || score > best.score + 1e-9) best = { cols, rows, score }
  }
  const cols = best?.cols ?? n
  const rows = best?.rows ?? 1
  const cw = Math.max((area.w - (cols - 1) * gap) / cols, 0.1)
  const ch = Math.max((area.h - (rows - 1) * gap) / rows, 0.1)
  return Array.from({ length: n }, (_, i) => ({
    x: area.x + (i % cols) * (cw + gap),
    y: area.y + Math.floor(i / cols) * (ch + gap),
    w: cw,
    h: ch,
  }))
}

export function batchGridCells(page: Pick<PageSetup, 'w' | 'h' | 'margin'>, n: number, gap = BATCH_GAP): Cell[] {
  if (n <= 0) return []
  const inset = Math.max(page.margin && page.margin > 0 ? page.margin : 0, BATCH_MIN_INSET)
  const aw = Math.max(page.w - 2 * inset, 1)
  const ah = Math.max(page.h - 2 * inset, 1)
  return gridIn({ x: inset, y: inset, w: aw, h: ah }, n, gap)
}

/** 同一个脚本画出 k 张图时，把它那一格再切成 k 个小格（k = 1 就是原格）：多出来的图不另占格子，也不去压别的图（#2858） */
export function splitCell(cell: Cell, k: number, gap = BATCH_SUB_GAP): Cell[] {
  return k <= 1 ? [cell] : gridIn(cell, k, gap)
}

/** 一个脚本的格子再切小格时的间隙（mm）：格子本来就小，比格与格之间的空隙更紧 */
export const BATCH_SUB_GAP = 3

/** 图（原始尺寸 mm）放进格子：等比缩小到装得下、居中；不放大 */
export function fitInCell(nativeW: number, nativeH: number, cell: Cell): Cell {
  const k = nativeW > 0 && nativeH > 0 ? Math.min(1, cell.w / nativeW, cell.h / nativeH) : 1
  const w = nativeW * k
  const h = nativeH * k
  return { x: cell.x + (cell.w - w) / 2, y: cell.y + (cell.h - h) / 2, w, h }
}

export const rectsOverlap = (a: Cell, b: Cell): boolean =>
  a.x < b.x + b.w - 1e-6 && a.x + a.w > b.x + 1e-6 && a.y < b.y + b.h - 1e-6 && a.y + a.h > b.y + 1e-6
