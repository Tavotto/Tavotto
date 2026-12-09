/**
 * 「一键排版」示意图的几何（ADR 0199 修订「示意预览」）：纯函数，只算示意，**不写文档、不调用 `/api/pro/*`**。
 *
 * 免费用户点没解锁的「一键排版」时，原位浮层里用他自己画布上的图，按期刊组图的真实做法画一张静态示意：
 * 纸面就是目标栏宽（读画布页面宽度：单栏约 85 mm、双栏约 180 mm），各图**填满栏宽**；一行排完的模板同一行等高
 * （行高 = (栏宽 − 间距总和) / Σ宽高比）；「一大几小」左大右小、大图高度等于右侧一列小图总高；「2 × 2」两列等宽、列缝对齐；图间距统一 2 mm、整体高度由内容决定；子图序号在各图左上角外侧一条固定高的标签带里。
 * 这不是 Pro 的求解：没有跨图对齐轴线、没有按规范改字号。授权判断仍只在后端两处（ADR 0199 §九），
 * 这个文件里没有、也不许出现任何权益判断。
 */

export type SketchTemplate = 'side' | 'stack' | 'row3' | 'oneTwo' | 'grid22' | 'row4' | 'oneThree'

/** 示意最多放几张：多于 4 张取前 4 张、照 4 张给模板 */
export const SKETCH_MAX_ITEMS = 4
/** 图间距（mm，示意坐标就是栏宽毫米） */
export const SKETCH_GAP_MM = 2
/**
 * 每张图上方放子图序号的标签带高度（mm）：随栏宽走（栏宽的 4.7%，85 mm 单栏约 4 mm），各图统一；
 * 示意缩小后序号仍读得清，单栏 / 双栏预览里序号的屏幕大小相近
 */
export const sketchLabelStrip = (width: number): number => Math.max(0.047 * width, 1)

/** 按图数给的模板（2 张两种、3 张两种、4 张三种）；少于 2 张没有示意 */
export function templatesFor(count: number): readonly SketchTemplate[] {
  const n = Math.min(count, SKETCH_MAX_ITEMS)
  if (n < 2) return []
  if (n === 2) return ['side', 'stack']
  if (n === 3) return ['row3', 'oneTwo']
  return ['grid22', 'row4', 'oneThree']
}

export interface SketchInput {
  id: string
  /** 宽 / 高（原始宽高比，不是画布上当前的拉伸） */
  aspect: number
}

export interface SketchRect {
  x: number
  y: number
  w: number
  h: number
}

export interface SketchItem {
  id: string
  /** 子图标签，如「(a)」 */
  label: string
  /** 标签左上角（图框外侧上方的标签带左上角） */
  labelAt: { x: number; y: number }
  /** 图在纸面里的矩形（等比、不拉伸、不裁剪） */
  image: SketchRect
}

export interface LayoutSketch {
  /** 纸面：宽 = 栏宽，高由内容决定 */
  page: { w: number; h: number }
  /** 实际采用的模板（传入的模板与图数不符时退回该图数的第一个） */
  template: SketchTemplate | null
  /** 标签带高度（mm）；序号字号取它的约 0.86 倍 */
  labelStrip: number
  items: SketchItem[]
}

const safeAspect = (a: number): number => (a > 0 && Number.isFinite(a) ? a : 1)

/**
 * 示意：少于 2 张图返回空（界面改写成「请先放入至少两张图」）；多于 4 张只用前 4 张。
 * `width` 是目标栏宽（mm，读画布页面宽度）。
 */
export function sketchLayout(
  template: SketchTemplate,
  inputs: readonly SketchInput[],
  width: number,
): LayoutSketch {
  const list = inputs.slice(0, SKETCH_MAX_ITEMS)
  const allowed = templatesFor(list.length)
  if (!allowed.length || !(width > 0)) return { page: { w: Math.max(width, 0), h: 0 }, template: null, labelStrip: sketchLabelStrip(width), items: [] }
  const tpl = allowed.includes(template) ? template : allowed[0]
  const W = width
  const g = SKETCH_GAP_MM
  const s = sketchLabelStrip(W)
  const items: SketchItem[] = []

  const put = (idx: number, x: number, y: number, w: number, h: number) => {
    items.push({
      id: list[idx].id,
      label: `(${String.fromCharCode(97 + idx)})`,
      labelAt: { x, y },
      image: { x, y: y + s, w, h },
    })
  }
  /** 一行：同一行等高、填满栏宽；返回这一行占的高（含标签带） */
  const row = (idxs: number[], y: number): number => {
    const sum = idxs.reduce((n, i) => n + safeAspect(list[i].aspect), 0)
    const h = (W - (idxs.length - 1) * g) / sum
    let x = 0
    for (const i of idxs) {
      const w = safeAspect(list[i].aspect) * h
      put(i, x, y, w, h)
      x += w + g
    }
    return s + h
  }
  /** 一张占满栏宽 */
  const full = (i: number, y: number): number => {
    const h = W / safeAspect(list[i].aspect)
    put(i, 0, y, W, h)
    return s + h
  }

  const n = list.length
  const all = list.map((_, i) => i)
  let y = 0
  switch (tpl) {
    case 'stack':
      for (const i of all) y += full(i, y) + (i < n - 1 ? g : 0)
      break
    case 'oneTwo':
    case 'oneThree': {
      // 左大右小：大图约占栏宽 2/3，右侧小图竖排、等宽；大图高度 = 右侧一列的总高（含标签带与间距）
      const k = n - 1
      const rest = all.slice(1)
      const inv = rest.reduce((acc, i) => acc + 1 / safeAspect(list[i].aspect), 0)
      const a0 = safeAspect(list[0].aspect)
      const avail = W - g
      // 令大图（宽 avail − ws，高 = 宽 / a0）正好与右列等高解出 ws；落在 [28%, 40%] 之外就夹回去（大图在框里等比缩放）
      const solved = (avail / a0 - (k - 1) * (s + g)) / (1 / a0 + inv)
      const ws = Math.min(Math.max(solved, 0.28 * avail), 0.4 * avail)
      const wb = avail - ws
      let yy = y
      for (const i of rest) {
        const h = ws / safeAspect(list[i].aspect)
        put(i, wb + g, yy, ws, h)
        yy += s + h + g
      }
      const right = yy - g - y
      const boxH = Math.max(right - s, 1)
      const bw = Math.min(wb, boxH * a0)
      put(0, 0, y, bw, bw / a0)
      y += Math.max(right, s + bw / a0)
      break
    }
    case 'grid22': {
      // 等列宽：两列同宽、列缝上下对齐；每格图按自身比例放入列宽、左上对齐，同一行取最高者为行高
      const cw = (W - g) / 2
      for (const r of [[0, 1], [2, 3]]) {
        let rowH = 0
        r.forEach((i, c) => {
          const h = cw / safeAspect(list[i].aspect)
          put(i, c * (cw + g), y, cw, h)
          rowH = Math.max(rowH, h)
        })
        y += s + rowH + (r[0] === 0 ? g : 0)
      }
      break
    }
    default: // side / row3 / row4：一行排完
      y += row(all, y)
  }
  // 一大几小是先排右列、后排大图：按图的顺序（= 序号顺序）还原
  items.sort((p, q) => p.label.localeCompare(q.label))
  return { page: { w: W, h: y }, template: tpl, labelStrip: s, items }
}
