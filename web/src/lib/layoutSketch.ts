/**
 * 「一键排版」示意图的几何（ADR 0199 修订「示意预览」）：纯函数，只算示意，**不写文档、不调用 `/api/pro/*`**。
 *
 * 免费用户点没解锁的「一键排版」时，浮层里的示意动画（`lib/layoutSketchScene`）取这里的真规则当「排好」那一套；示意的版式是：
 * 纸面就是目标栏宽（读画布页面宽度：单栏约 85 mm、双栏约 180 mm），各图**填满栏宽**；一行排完的模板同一行等高
 * （行高 = (栏宽 − 间距总和) / Σ宽高比）；「一大几小」左大右小、大图高度等于右侧一列小图总高；「2 × 2」两列等宽、列缝对齐；图间距统一 2 mm、整体高度由内容决定；子图序号在各图左上角外侧一条固定高的标签带里。
 * 示意只画 Pro 一键排版真会做的事（ADR 0199 §三、§六）：**对齐的是绘图框（坐标轴框），不是图片外框**——同一行的绘图框下边对齐、
 * 同一列的绘图框左边对齐；刻度标签宽度不同造成的错位由绘图框外侧的留白吸收（留白在每张图里固定，所以框线对得齐）；各图的图幅由求解器按行列调整
 * （同行等高、「一大几小」的大图高度等于右列总高、2 × 2 同行等高）。这里不求解、不按规范改字号。授权判断仍只在后端两处（ADR 0199 §九），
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

/** 绘图框外侧给刻度标签 / 轴标题的留白（mm，随栏宽走）：每张图都一样，绘图框才对得齐 */
export interface SketchMargins {
  left: number
  right: number
  top: number
  bottom: number
}
export const sketchMargins = (width: number): SketchMargins => ({
  left: 0.1 * width,
  right: 0.02 * width,
  top: 0.02 * width,
  bottom: 0.075 * width,
})

export interface SketchItem {
  id: string
  /** 子图标签，如「(a)」 */
  label: string
  /** 标签左上角（图框外侧上方的标签带左上角） */
  labelAt: { x: number; y: number }
  /** 图在纸面里的矩形（等比、不拉伸、不裁剪） */
  image: SketchRect
  /** 绘图框（坐标轴框）：图幅内侧、留白之内 */
  axes: SketchRect
}

export interface LayoutSketch {
  /** 纸面：宽 = 栏宽，高由内容决定 */
  page: { w: number; h: number }
  /** 实际采用的模板（传入的模板与图数不符时退回该图数的第一个） */
  template: SketchTemplate | null
  /** 标签带高度（mm）；序号字号取它的约 0.86 倍 */
  labelStrip: number
  items: SketchItem[]
  /** 对齐参考线：各行绘图框下边的 y、各列绘图框左边的 x（每个值至少两张图共用；去重） */
  guides: { rows: number[]; cols: number[] }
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
  if (!allowed.length || !(width > 0)) return { page: { w: Math.max(width, 0), h: 0 }, template: null, labelStrip: sketchLabelStrip(width), items: [], guides: { rows: [], cols: [] } }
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
      axes: { x, y: y + s, w, h }, // 占位：排完后统一按留白收进去（见下）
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
      // 大图的图幅由求解器按右列总高调整：整格填满（不再按原比例缩小），绘图框上下沿才与右列首尾对齐
      put(0, 0, y, wb, boxH)
      y += right
      break
    }
    case 'grid22': {
      // 等列宽：两列同宽；同一行两张图幅等高（取较高者为行高），绘图框下边才对得齐
      const cw = (W - g) / 2
      for (const r of [[0, 1], [2, 3]]) {
        const rowH = Math.max(...r.map((i) => cw / safeAspect(list[i].aspect)))
        r.forEach((i, c) => put(i, c * (cw + g), y, cw, rowH))
        y += s + rowH + (r[0] === 0 ? g : 0)
      }
      break
    }
    default: // side / row3 / row4：一行排完
      y += row(all, y)
  }
  // 一大几小是先排右列、后排大图：按图的顺序（= 序号顺序）还原
  items.sort((p, q) => p.label.localeCompare(q.label))
  // 留白全版统一（绘图框才对得齐）；最窄 / 最矮的那张放不下时整体按比例收小，保证每张的框都有可见面积
  const m = sketchMargins(W)
  const kx = Math.min(1, (0.55 * Math.min(...items.map((i) => i.image.w))) / (m.left + m.right))
  const ky = Math.min(1, (0.55 * Math.min(...items.map((i) => i.image.h))) / (m.top + m.bottom))
  for (const it of items) {
    it.axes = {
      x: it.image.x + m.left * kx,
      y: it.image.y + m.top * ky,
      w: it.image.w - (m.left + m.right) * kx,
      h: it.image.h - (m.top + m.bottom) * ky,
    }
  }
  return { page: { w: W, h: y }, template: tpl, labelStrip: s, items, guides: alignGuides(items) }
}

const EPS = 1e-6
/** 至少两张图共用的绘图框下边（行）/ 左边（列）；按值去重 */
function alignGuides(items: readonly SketchItem[]): { rows: number[]; cols: number[] } {
  const shared = (vals: number[]): number[] => {
    const out: number[] = []
    for (const v of vals) {
      if (out.some((o) => Math.abs(o - v) < EPS)) continue
      if (vals.filter((u) => Math.abs(u - v) < EPS).length >= 2) out.push(v)
    }
    return out.sort((a, b) => a - b)
  }
  return {
    rows: shared(items.map((i) => i.axes.y + i.axes.h)),
    cols: shared(items.map((i) => i.axes.x)),
  }
}
