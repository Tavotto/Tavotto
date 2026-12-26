/**
 * 图标集的几何定义——全产品 150 个界面图标的唯一出处（ADR 0052；说明书
 * `docs/ux/ICONOGRAPHY.md`）。
 *
 * 画法：24 网格；一切线条都是 1.5 单位描边（2026-10-31 起，ADR 0157；此前 2）、圆头圆角；落在线上的点最后统一吸到
 * 0.75 网格（`snapToPixelGrid`，16px 上 = 1 个物理像素）；实心形状 = 同一条路径再填色；
 * 闭合外形外角 ≥ 2.5、内角 ≥ 1；标点是直径 2.5 的纯填充圆；每个图标 ≤ 3 个可辨元素。
 * 规格是从 OpenAI 的 `@openai/apps-sdk-ui`（755 个图标）量出来再落到这个网格上的，
 * 图形本身都是自己画的。
 *
 * 状态记号（警告 / 提示 / 完成 / 出错 / 盾牌警告）默认就是实心底 + 挖空符号，没有线条版（2026-11-01 用户选定，
 * ADR 0158）：「现在是什么状态」用实心，「点了会做什么」用线条。
 *
 * 每个图标：s = 描边路径，f = 实心路径，k = 挖空（蒙版里画黑），o = 挖空后再压上去的
 * 线；sel = 选中态的实心孪生（f 实心外形 + k 挖出内部细节 + s 保留的线）。只有真正
 * 用作开关 / 激活态的图标才有 sel（`filled` 属性对没有 sel 的图标不起作用）。
 *
 * 路径由下面几个小函数在模块加载时算出来（圆角矩形 / 圆 / 圆角多边形），改几何改
 * 数字就行，不用手算弧线。
 */

export interface IconPath {
  d: string
  /** 描边宽度；0 = 纯填充（点） */
  w?: number
  dash?: string
  /** 只在挖空 / 压线里用：这条按实心画 */
  solid?: boolean
  /** 静止时不画（描边 / 填充透明），只在微动效里显形的辅助形（ADR 0156） */
  ghost?: boolean
  /** 只给纯填充（`w: 0`）：填充不透明度 0–1。目前只有 Pro 切面星的两片淡切面用（2026-11-25） */
  tint?: number
}
export type IconPathSpec = string | IconPath
export interface IconVariant {
  s?: IconPathSpec[]
  f?: IconPathSpec[]
  k?: IconPathSpec[]
  o?: IconPathSpec[]
}
export interface IconDef extends IconVariant {
  sel?: IconVariant
}

const N = (v: number) => (Math.round(v * 1000) / 1000).toString()
// 圆角矩形（顺时针，从左上圆角后的点起）
const rr = (x: number, y: number, w: number, h: number, r: number) =>
  `M${N(x + r)} ${N(y)}h${N(w - 2 * r)}a${r} ${r} 0 0 1 ${r} ${r}v${N(h - 2 * r)}a${r} ${r} 0 0 1 -${r} ${r}h-${N(w - 2 * r)}a${r} ${r} 0 0 1 -${r} -${r}v-${N(h - 2 * r)}a${r} ${r} 0 0 1 ${r} -${r}z`
const circ = (cx: number, cy: number, r: number) => `M${N(cx - r)} ${N(cy)}a${r} ${r} 0 1 0 ${N(2 * r)} 0a${r} ${r} 0 1 0 -${N(2 * r)} 0z`
// 视觉半径 R 的实心点（描边 2 会向外长 1）
const dot = (cx: number, cy: number, R = 1.25): IconPath => ({ d: circ(cx, cy, R), w: 0 })
// 圆角多边形：pts 顶点，r 圆角半径（中心线）
const poly = (pts: number[][], r: number) => {
  const n = pts.length
  let area = 0
  for (let i = 0; i < n; i++) { const a = pts[i], b = pts[(i + 1) % n]; area += a[0] * b[1] - b[0] * a[1]; }
  const sweep = area > 0 ? 1 : 0
  let d = ''
  for (let i = 0; i < n; i++) {
    const p0 = pts[(i - 1 + n) % n], p1 = pts[i], p2 = pts[(i + 1) % n]
    const v1 = [p0[0] - p1[0], p0[1] - p1[1]], v2 = [p2[0] - p1[0], p2[1] - p1[1]]
    const l1 = Math.hypot(...v1), l2 = Math.hypot(...v2)
    const u1 = [v1[0] / l1, v1[1] / l1], u2 = [v2[0] / l2, v2[1] / l2]
    const cos = u1[0] * u2[0] + u1[1] * u2[1]
    const theta = Math.acos(Math.max(-1, Math.min(1, cos)))
    const t = Math.min(r / Math.tan(theta / 2), l1 / 2, l2 / 2)
    const a = [p1[0] + u1[0] * t, p1[1] + u1[1] * t], b = [p1[0] + u2[0] * t, p1[1] + u2[1] * t]
    const rr2 = t * Math.tan(theta / 2)
    d += (i === 0 ? 'M' : 'L') + `${N(a[0])} ${N(a[1])}A${N(rr2)} ${N(rr2)} 0 0 ${sweep} ${N(b[0])} ${N(b[1])}`
  }
  return d + 'z'
}
const regular = (cx: number, cy: number, R: number, n: number, rotDeg: number) => {
  const pts: number[][] = []
  for (let i = 0; i < n; i++) { const a = ((rotDeg + (360 / n) * i) * Math.PI) / 180; pts.push([cx + R * Math.cos(a), cy + R * Math.sin(a)]); }
  return pts
}
const chev = { down: 'M5.5 9l6.5 6.5L18.5 9', up: 'M5.5 15l6.5-6.5L18.5 15', right: 'M9 5.5l6.5 6.5L9 18.5', left: 'M15 5.5L8.5 12l6.5 6.5' }

// 圆形状态家族的公共外圈（中心线半径 9，外沿到 r=10）
const RING = circ(12, 12, 9)
const RING_SOLID = circ(12, 12, 9)
// 文档外形（15×17，右上折角）
const DOC = 'M13.5 3.5H7A2.5 2.5 0 0 0 4.5 6v12A2.5 2.5 0 0 0 7 20.5h10a2.5 2.5 0 0 0 2.5-2.5V9.5z'
const DOC_FOLD = 'M13.5 3.5v6h6'
// 盾
const SHIELD = 'M12 3l7.5 2.8v6.2c0 4.4-3 7.7-7.5 9.5C7.5 19.7 4.5 16.4 4.5 12V5.8z'
// 三角警示
const TRI = 'M9.9 5.5a2.4 2.4 0 0 1 4.2 0l7.4 12.7a2.4 2.4 0 0 1-2.1 3.6H4.6a2.4 2.4 0 0 1-2.1-3.6z'
// 大火花（四角凹边星）
const SPARK = 'M11 4C11.55 9.2 12.8 11.7 20 12.5 12.8 13.3 11.55 15.8 11 21 10.45 15.8 9.2 13.3 2 12.5 9.2 11.7 10.45 9.2 11 4z'
// Pro 切面星（2026-11-25 维护者选定，agy 审过两轮）：直边四芒星，尖 R=9.75、腰 ±2.25；对角两片切面淡压一层，
// 打开态 = 全实心挖一颗中心小菱形（呼应创始铭牌的蚀刻）。母题取自 Pro 页的铭牌：切面、钛、蚀刻
const FACET_STAR = poly([[12, 2.25], [14.25, 9.75], [21.75, 12], [14.25, 14.25], [12, 21.75], [9.75, 14.25], [2.25, 12], [9.75, 9.75]], 0.6)
const FACET_STAR_FACETS: IconPath[] = [
  { d: 'M21.75 12L14.25 14.25L12 12z', w: 0, tint: 0.45 },
  { d: 'M2.25 12L9.75 9.75L12 12z', w: 0, tint: 0.45 },
]
const FACET_STAR_CORE: IconPath = { d: 'M12 9.75L14.25 12L12 14.25L9.75 12z', w: 0 }
const SPARK_SM = 'M19 2.5c.2 1.7.7 2.3 2.5 2.5-1.8.2-2.3.8-2.5 2.5-.2-1.7-.7-2.3-2.5-2.5 1.8-.2 2.3-.8 2.5-2.5z'
// 坐标轴 L
const AXES = 'M4 4v14.5A1.5 1.5 0 0 0 5.5 20H20'
const PIN_BODY = 'M8.5 3.5h7V9l2 2.5V14h-11v-2.5L8.5 9z'
const EYE = 'M2.5 12c2.4-4.4 5.6-6.5 9.5-6.5s7.1 2.1 9.5 6.5c-2.4 4.4-5.6 6.5-9.5 6.5S4.9 16.4 2.5 12z'
const BULB = 'M9.5 16.5c-2.5-1.3-4-3.6-4-6.5a6.5 6.5 0 0 1 13 0c0 2.9-1.5 5.2-4 6.5'
const BULB_BASE = 'M9.5 16.5v1.5a2.5 2.5 0 0 0 2.5 2.5a2.5 2.5 0 0 0 2.5-2.5v-1.5'
const FOLDER = 'M3.5 7A2.5 2.5 0 0 1 6 4.5h3.2a2 2 0 0 1 1.4.6L12 6.5h6a2.5 2.5 0 0 1 2.5 2.5v8.5A2.5 2.5 0 0 1 18 20H6a2.5 2.5 0 0 1-2.5-2.5z'
// 打开的文件夹（FolderOpen 同一份）：后片 + 朝观众倒下的前片
const FOLDER_OPEN_BACK = 'M3.5 11V7A2.5 2.5 0 0 1 6 4.5h3.2a2 2 0 0 1 1.4.6L12 6.5h6a2.5 2.5 0 0 1 2.5 2.5V11'
const FOLDER_OPEN_FRONT = 'M2.9 11h17.3a1.5 1.5 0 0 1 1.4 2l-2 5.5A2 2 0 0 1 17.7 20H5.3a2 2 0 0 1-1.9-1.5L2.9 11z'
const HEX = poly(regular(12, 12, 9.3, 6, -90), 2.4)
// 八角（平边朝上，边心距 9 与 RING 同外沿）
const OCT = poly(regular(12, 12, 9 / Math.cos(Math.PI / 8), 8, -67.5), 2.5)
const TWO = (x: number, y: number) => `M${x} ${y + 1.75}a2.25 2.25 0 0 1 4.5 0c0 2-4.5 3.25-4.5 6h4.5`
// 光学居中：指针 + 三道点击射线整体外接盒（含 2 单位描边）原先是 x 1.5–18.5 / y 1.5–18，中心 (10, 9.75)，
// 离 24 网格中心 (12, 12) 偏左上约 2 单位——放进 32px 的墨色实心圆里（选中态）肉眼就是没居中。
// 整组平移 (+2, +2.25) 把外接盒中心挪回 (12, 12)；射线与指针的相对位置不变。
const CURSOR = 'M8 7.75l11.5 4.6-5 1.9-1.9 5z'
const DIAMOND = poly([[12, 3], [21, 12], [12, 21], [3, 12]], 1.6)
const CARD = rr(3, 8, 13, 13, 2.5)
const CARD_BACK = 'M8 8V5.5A2.5 2.5 0 0 1 10.5 3h8A2.5 2.5 0 0 1 21 5.5v8a2.5 2.5 0 0 1-2.5 2.5H16'
const TAG = 'M5.5 3.5h5.2a2 2 0 0 1 1.4.6l8 8a2 2 0 0 1 0 2.8l-5.4 5.4a2 2 0 0 1-2.8 0l-8-8a2 2 0 0 1-.6-1.4V5.5a2 2 0 0 1 2-2z'
const IMG_FRAME = rr(3, 4, 18, 16, 2.5)
const LOCK_BODY_IN: IconPath = { d: rr(5.25, 11.25, 13.5, 8.5, 1.75), w: 0 }
const LOCK_KEYHOLE: IconPath = { d: circ(12, 15.5, 1.6), solid: true }
const MOUNTAIN = 'M3.5 17l4.5-4.5 3 3 3-3 6.5 6.5'
const CLIP_BOARD = 'M8.5 4.5H6.5A2.5 2.5 0 0 0 4 7v11.5A2.5 2.5 0 0 0 6.5 21h11a2.5 2.5 0 0 0 2.5-2.5V7a2.5 2.5 0 0 0-2.5-2.5h-2'
const CLIP = rr(8.5, 2.5, 7, 4, 1.5)
const CUBE = 'M12 3l8 4.5v9L12 21l-8-4.5v-9z'
const PENCIL = 'M4 20l4.1-.9L19.6 7.6a2.2 2.2 0 0 0-3.1-3.1L5 16z'


const bar = (x: number, y: number, w: number, h: number) => rr(x, y, w, h, 1.5)

const HEART = 'M12 20.2C6.6 16.4 3.8 13.1 3.8 9.6A4.3 4.3 0 0 1 12 7.6a4.3 4.3 0 0 1 8.2 2c0 3.5-2.8 6.8-8.2 10.6z'

const RAW_DEFS = {
  // ───────── 左轨 ─────────
  LayoutGrid: { s: [rr(3, 3, 7, 7, 2), rr(14, 3, 7, 7, 2), rr(3, 14, 7, 7, 2), rr(14, 14, 7, 7, 2)],
    sel: { f: [rr(3, 3, 7, 7, 2), rr(14, 3, 7, 7, 2), rr(3, 14, 7, 7, 2), rr(14, 14, 7, 7, 2)] } },
  Images: { s: ['M7 7V5.5A2.5 2.5 0 0 1 9.5 3h9A2.5 2.5 0 0 1 21 5.5v9a2.5 2.5 0 0 1-2.5 2.5H17', rr(3, 7, 14, 14, 2.5), 'M3.5 17.5l4-4 3 3 2.5-2.5 3.5 3.5'],
    sel: { s: ['M7 7V5.5A2.5 2.5 0 0 1 9.5 3h9A2.5 2.5 0 0 1 21 5.5v9a2.5 2.5 0 0 1-2.5 2.5H17'], f: [rr(3, 7, 14, 14, 2.5)], k: ['M3.5 17.5l4-4 3 3 2.5-2.5 3.5 3.5'] } },
  Layers: { s: [poly([[12, 3], [20, 7], [12, 11], [4, 7]], 1.2), 'M4 13l8 4 8-4', 'M4 17l8 4 8-4'],
    sel: { f: [poly([[12, 3], [20, 7], [12, 11], [4, 7]], 1.2)], s: ['M4 13l8 4 8-4', 'M4 17l8 4 8-4'] } },
  SquareMousePointer: { s: ['M13.5 21H5.5A2.5 2.5 0 0 1 3 18.5v-13A2.5 2.5 0 0 1 5.5 3h13A2.5 2.5 0 0 1 21 5.5V13.5'], f: ['M12.5 12.5L21 15.6l-3.3 1.4-1.4 3.3z'],
    sel: { f: [rr(3, 3, 18, 18, 2.5)], k: [{ d: 'M12.5 12.5L21 15.6l-3.3 1.4-1.4 3.3z', w: 3 }], o: [{ d: 'M12.5 12.5L21 15.6l-3.3 1.4-1.4 3.3z', solid: true }] } },
  TriangleAlert: { f: [TRI], k: ['M12 9.5v4', dot(12, 17.2)] },
  Settings: { s: [HEX, circ(12, 12, 2.75)],
    sel: { f: [HEX], k: [{ d: circ(12, 12, 2.4), solid: true }] } },
  ClipboardList: { s: [CLIP_BOARD, CLIP, 'M8.5 13.5l2.4 2.4 4.6-5'],
    sel: { f: [CLIP_BOARD + 'z', CLIP], k: ['M8.5 13.5l2.4 2.4 4.6-5'] } },

  // ───────── 顶栏 ─────────
  Undo2: { s: ['M7 7h8a5 5 0 0 1 0 10h-4', 'M10.5 3.5L7 7l3.5 3.5'] },
  Redo2: { s: ['M17 7H9a5 5 0 0 0 0 10h4', 'M13.5 3.5L17 7l-3.5 3.5'] },
  RotateCcw: { s: ['M3.5 12a8.5 8.5 0 1 0 2.49-6.01', 'M6 2.5V6h3.5'] },
  RefreshCw: { s: ['M20.5 12a8.5 8.5 0 1 1-2.49-6.01', 'M18 2.5V6h-3.5'] },
  RotateCcwClock: { s: ['M3.5 12a8.5 8.5 0 1 0 2.49-6.01', 'M6 2.5V6h3.5', 'M12 8v4.5l2.8 1.8'] },
  Type: { s: ['M5.5 5.5h13', 'M12 5.5V19'] },
  Shapes: { s: ['M10.6 13H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2v5.6', 'M13 10.6A5.5 5.5 0 1 1 10.6 13'] },
  ArrowUpRight: { s: ['M7 17L17 7', 'M8.5 7H17v8.5'] },
  Square: { s: [rr(3.5, 3.5, 17, 17, 2.5)], sel: { f: [rr(3.5, 3.5, 17, 17, 2.5)] } },
  Circle: { s: [circ(12, 12, 8.5)], sel: { f: [circ(12, 12, 8.5)] } },
  Slash: { s: ['M6 18L18 6'] },
  Tags: { s: [TAG], f: [dot(8, 8, 1.4)], sel: { f: [TAG], k: [dot(8, 8, 1.4)] } },
  Minus: { s: ['M6 12h12'] },
  Plus: { s: ['M12 6v12', 'M6 12h12'] },
  // 单独编辑这张图（#3004）：上排两个略小的格（排版里的其余几张，只靠更矮退到背景），下排一张宽框 = 拿出来单独看的这一张。三个元素、同一描边、无填充、无虚线。
  FigureSolo: { s: [rr(3, 3, 7, 6, 2), rr(14, 3, 7, 6, 2), rr(3, 13, 18, 8, 2)] },
  Maximize2: { s: ['M14.5 3.5h6v6', 'M20.5 3.5L14 10', 'M9.5 20.5h-6v-6', 'M3.5 20.5L10 14'] },
  Minimize2: { s: ['M20.5 9.5h-6v-6', 'M14.5 9.5L21 3', 'M3.5 14.5h6v6', 'M9.5 14.5L3 21'] },
  Download: { s: ['M4 15v2.5A2.5 2.5 0 0 0 6.5 20h11a2.5 2.5 0 0 0 2.5-2.5V15', 'M12 3.5V14.5', 'M7.5 10l4.5 4.5 4.5-4.5'] },
  Upload: { s: ['M4 15v2.5A2.5 2.5 0 0 0 6.5 20h11a2.5 2.5 0 0 0 2.5-2.5V15', 'M12 14.5V3.5', 'M7.5 8L12 3.5 16.5 8'] },
  Ellipsis: { f: [dot(5, 12, 1.9), dot(12, 12, 1.9), dot(19, 12, 1.9)] },
  // 拖动把手：两列三行的点（一个可辨元素——「这里能抓」），点径与 Ellipsis 同档
  GripVertical: { f: [dot(9, 5.5, 1.6), dot(15, 5.5, 1.6), dot(9, 12, 1.6), dot(15, 12, 1.6), dot(9, 18.5, 1.6), dot(15, 18.5, 1.6)] },
  Menu: { s: ['M4 7h16', 'M4 12h16', 'M4 17h16'] },
  ChevronDown: { s: [chev.down] },
  ChevronUp: { s: [chev.up] },
  ChevronRight: { s: [chev.right] },

  // ───────── 右栏 / 助手 ─────────
  Sparkles: { s: [SPARK], f: [SPARK_SM], sel: { f: [SPARK, SPARK_SM] } },
  // Pro 入口（左轨底部，开 Pro 页）。不与改图助手的 Sparkles 共形（2026-11-25 前两处同用一颗星，看不出是 Pro）
  FacetStar: { s: [FACET_STAR], f: FACET_STAR_FACETS, sel: { f: [FACET_STAR], k: [FACET_STAR_CORE] } },
  /** 关掉的 ✦：星上一道贯穿整个图标的对角线（3,3 → 21,21），「不用 AI 分析」 */
  SparklesOff: { s: [SPARK, 'M3 3L21 21'] },
  Heart: { s: [HEART], sel: { f: [HEART] } },
  Pin: { s: [PIN_BODY, 'M12 14v6.5'], sel: { f: [PIN_BODY], s: ['M12 14v6.5'] } },
  MousePointerClick: { f: [CURSOR], s: ['M6 10.75H4.5', 'M10.5 6.25V4.75', 'M7 7.25L5.9 6.15'] },
  // 旋钮右侧会缩短的两段从外端画起（同一条线反向画，静止逐像素同形）；会变长的两段静止就是原来那截，另有两条
  // 只在动作里显形的延长线（ghost，静止不画）：悬停动作（ADR 0156）里旋钮滑到哪、线就接到哪
  SlidersHorizontal: {
    s: ['M3.5 7.5h8.75', 'M18.75 7.5h1.75', circ(15.5, 7.5, 2.25), 'M3.5 16.5h1.75', 'M20.5 16.5h-8.75', circ(8.5, 16.5, 2.25),
      { d: 'M20.5 7.5h-8.25', ghost: true }, { d: 'M3.5 16.5h8.25', ghost: true }],
  },
  X: { s: ['M6 6l12 12', 'M18 6L6 18'] },
  Check: { s: ['M5 12.5l4.5 4.5L19 7'] },
  Pencil: { s: [PENCIL, 'M14.6 5.5l3.9 3.9'] },
  Bot: { s: [rr(4, 8, 16, 11, 3), 'M12 8V5.5'], f: [dot(12, 4, 1.4), dot(9, 13.5, 1.5), dot(15, 13.5, 1.5)],
    sel: { f: [rr(4, 8, 16, 11, 3), dot(12, 4, 1.4)], s: ['M12 8V5.5'], k: [dot(9, 13.5, 1.5), dot(15, 13.5, 1.5)] } },

  // ───────── 状态家族（同一个圆圈、同一套标点） ─────────
  CircleAlert: { f: [RING_SOLID], k: ['M12 8v4', dot(12, 16.5)] },
  // 阻断（问题等级 error）：停车牌的八角，标点与 CircleAlert 同一套（2026-09-14 二审 C1 把阻断与警告分成两个形状）
  OctagonAlert: { s: [OCT, 'M12 8v4'], f: [dot(12, 16.5)] },
  Info: { f: [RING_SOLID], k: ['M12 11.5V16', dot(12, 8)] },
  CircleCheck: { f: [RING_SOLID], k: ['M8 12.5l3 3 5-6.5'] },
  CircleX: { f: [RING_SOLID], k: ['M9 9l6 6', 'M15 9l-6 6'] },
  CircleQuestionMark: { s: [RING, 'M9.6 9.5a2.4 2.4 0 1 1 3.6 2.1c-.8.5-1.2 1-1.2 1.9v.3'], f: [dot(12, 16.8)],
    sel: { f: [RING_SOLID], k: ['M9.6 9.5a2.4 2.4 0 1 1 3.6 2.1c-.8.5-1.2 1-1.2 1.9v.3', dot(12, 16.8)] } },
  CircleMinus: { s: [RING, 'M8.5 12h7'], sel: { f: [RING_SOLID], k: ['M8.5 12h7'] } },
  // 实心孪生 = 实心表盘 + 挖出的指针（「等待」）
  CircleDashed: { s: [{ d: RING, dash: '5.42 4' }], sel: { f: [RING_SOLID], k: ['M12 7v5.2l3.2 2'] } },
  Ban: { s: [RING, 'M5.7 5.7l12.6 12.6'] },
  LoaderCircle: { s: ['M21 12a9 9 0 1 1-2.64-6.36'] },
  Lightbulb: { s: [BULB, BULB_BASE], sel: { f: [BULB + 'z'], s: [BULB_BASE] } },
  ShieldAlert: { f: [SHIELD], k: ['M12 8v4', dot(12, 15.8)] },
  ShieldCheck: { s: [SHIELD, 'M8.5 12l2.5 2.5 4.5-5'], sel: { f: [SHIELD], k: ['M8.5 12l2.5 2.5 4.5-5'] } },
  ShieldQuestionMark: { s: [SHIELD, 'M9.8 9.3a2.3 2.3 0 1 1 3.4 2c-.8.5-1.2 1-1.2 1.8v.2'], f: [dot(12, 16.2)],
    sel: { f: [SHIELD], k: ['M9.8 9.3a2.3 2.3 0 1 1 3.4 2c-.8.5-1.2 1-1.2 1.8v.2', dot(12, 16.2)] } },
  Zap: { s: [poly([[13.5, 3], [4.5, 13.5], [11.5, 13.5], [10.5, 21], [19.5, 10.5], [12.5, 10.5]], 0.9)], sel: { f: [poly([[13.5, 3], [4.5, 13.5], [11.5, 13.5], [10.5, 21], [19.5, 10.5], [12.5, 10.5]], 0.9)] } },

  // ───────── 通用动作 ─────────
  Copy: { s: [CARD_BACK, CARD] },
  // 「选中全部同类」（2026-11-23，来信 TVM-CKRH）：复制的两张卡 + 前卡里一枚勾——「这一类全部选上」
  CopyCheck: { s: [CARD_BACK, CARD, 'M6.3 14.7l2.2 2.2 4.2-4.4'] },
  Trash2: { s: ['M4 7h16', 'M9.5 7V5.5a1.5 1.5 0 0 1 1.5-1.5h2a1.5 1.5 0 0 1 1.5 1.5V7', 'M6 7l.8 11.7A2.5 2.5 0 0 0 9.3 21h5.4a2.5 2.5 0 0 0 2.5-2.3L18 7', 'M10 11v6', 'M14 11v6'] },
  Eye: { s: [EYE, circ(12, 12, 3.25)], sel: { f: [EYE], k: [{ d: circ(12, 12, 3.25), solid: true }] } },
  EyeOff: { s: [EYE, circ(12, 12, 3.25)], k: [{ d: 'M4 4l16 16', w: 4.5 }], o: ['M4 4l16 16'] },
  // 锁身内部挖空（LOCK_BODY_IN）：锁扣上下动时伸进锁身的那段腿被挡住，不压锁孔；锁孔挖空之后再压回（o）
  Lock: { s: ['M8 10.5V8a4 4 0 0 1 8 0v2.5', rr(4.5, 10.5, 15, 10, 2.5)], k: [LOCK_BODY_IN], o: [LOCK_KEYHOLE],
    sel: { s: ['M8 10.5V8a4 4 0 0 1 8 0v2.5'], f: [rr(4.5, 10.5, 15, 10, 2.5)], k: [dot(12, 15.5, 1.6)] } },
  // 与 Lock 同一个锁扣整体抬起 4 单位、右腿离开锁身（2026-11-02 用户选定）
  LockOpen: { s: ['M8 10.5V6.5a4 4 0 0 1 8 0v1', rr(4.5, 10.5, 15, 10, 2.5)], k: [LOCK_BODY_IN], o: [LOCK_KEYHOLE] },
  Link2: { s: ['M10 7H7.5a5 5 0 0 0 0 10H10', 'M14 7h2.5a5 5 0 0 1 0 10H14', 'M8.5 12h7'] },
  Unlink2: { s: ['M9.5 7H7.5a5 5 0 0 0 0 10h2', 'M14.5 7h2a5 5 0 0 1 0 10h-2', 'M10.5 13.5l3-3'] },
  // 线性圆角三角（与同屏其余线性图标一致）；早先是纯实心，16px 内显得重
  Play: { s: ['M7.5 5.2v13.6a1.2 1.2 0 0 0 1.8 1L20 13a1.2 1.2 0 0 0 0-2L9.3 4.2a1.2 1.2 0 0 0-1.8 1z'] },
  Pause: { f: [rr(6, 5, 4, 14, 1.5), rr(14, 5, 4, 14, 1.5)] },
  Search: { s: [circ(10.5, 10.5, 7), 'M15.8 15.8L21 21'] },
  SearchX: { s: [circ(10.5, 10.5, 7), 'M15.8 15.8L21 21', 'M8 8l5 5', 'M13 8l-5 5'] },
  ExternalLink: { s: ['M11 4.5H6.5A2.5 2.5 0 0 0 4 7v10.5A2.5 2.5 0 0 0 6.5 20H17a2.5 2.5 0 0 0 2.5-2.5V13', 'M14 3.5h6.5V10', 'M20.5 3.5L12 12'] },
  // 软盘：缺角收小，上面滑盖居中，下面标签带圆角（2026-11-02 用户选定）
  Save: { s: ['M4 6.5A2.5 2.5 0 0 1 6.5 4H16.5L20 7.5v10a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 17.5z', 'M8.5 4v3a1 1 0 0 0 1 1h5a1 1 0 0 0 1-1V4', 'M7.5 20v-4.5a1 1 0 0 1 1-1h7a1 1 0 0 1 1 1V20'] },
  Bookmark: { s: ['M6 4.5A1.5 1.5 0 0 1 7.5 3h9A1.5 1.5 0 0 1 18 4.5V20.5l-6-4-6 4z'], sel: { f: ['M6 4.5A1.5 1.5 0 0 1 7.5 3h9A1.5 1.5 0 0 1 18 4.5V20.5l-6-4-6 4z'] } },
  Wrench: { s: ['M20.5 8.5a5.5 5.5 0 0 1-7.2 5.2L6.7 20.3a2.1 2.1 0 0 1-3-3l6.6-6.6a5.5 5.5 0 0 1 5.2-7.2l.5.1-3.3 3.3.7 2.6 2.6.7 3.3-3.3z'],
    sel: { f: ['M20.5 8.5a5.5 5.5 0 0 1-7.2 5.2L6.7 20.3a2.1 2.1 0 0 1-3-3l6.6-6.6a5.5 5.5 0 0 1 5.2-7.2l.5.1-3.3 3.3.7 2.6 2.6.7 3.3-3.3z'], k: [dot(5.9, 18.1, 1.1)] } },
  ListFilter: { s: ['M4 7h16', 'M7 12h10', 'M10 17h4'] },
  Pipette: { s: ['M15.5 8.5l-9 9a2 2 0 0 1-1.2.6l-1.8.4.4-1.8a2 2 0 0 1 .6-1.2l9-9', 'M13 6l5 5', 'M17.2 3.6a2 2 0 0 1 2.8 2.8l-1.4 1.4-2.8-2.8z'] },
  // 左轨「样式」（2026-09-24）：选中态是同两块实心——笔杆与笔头都是闭合外形，填上就是孪生
  Paintbrush: { s: ['M18.3 3.5a2.2 2.2 0 0 1 2.2 2.2l-8 8-3-3z', 'M9.5 10.5c-2.5.2-4.2 1.7-4.5 4.2-.2 1.6-1 2.6-2.5 3.3 3.2 1 7.5.2 8.7-3.2.3-1-.2-2.5-1.7-4.3z'],
    sel: { f: ['M18.3 3.5a2.2 2.2 0 0 1 2.2 2.2l-8 8-3-3z', 'M9.5 10.5c-2.5.2-4.2 1.7-4.5 4.2-.2 1.6-1 2.6-2.5 3.3 3.2 1 7.5.2 8.7-3.2.3-1-.2-2.5-1.7-4.3z'] } },
  KeyRound: { s: [circ(7.5, 7.5, 4), 'M10.5 10.5L20.5 20.5', 'M17.5 17.5l2.5-2.5', 'M14.5 14.5l2.5-2.5'] },
  // 「连接 AI」里的两种接入方式（2026-11-25 用户选定第 2 组「订阅票券 + 带点钥匙」；前两版四角星 / 斜钥匙、半身人像 / 细钥匙被嫌空、不精致）：
  // 订阅 = 两侧带半圆撕口的票（撕口线两段、留足间隙，16px 不糊成一条），左半一个实心点；密钥 = 横放的钥匙，圆环中心实心点与票上的点呼应、两齿错落
  Ticket: {
    s: [
      'M3.75 8A2.25 2.25 0 0 1 6 5.75h12A2.25 2.25 0 0 1 20.25 8v1.75a2.25 2.25 0 0 0 0 4.5V16A2.25 2.25 0 0 1 18 18.25H6A2.25 2.25 0 0 1 3.75 16v-1.75a2.25 2.25 0 0 0 0-4.5z',
      'M14.25 9v1M14.25 14v1',
    ],
    f: [dot(9, 12)],
  },
  KeyHorizontal: { s: [circ(7.5, 12, 4.25), 'M11.75 12h9v3.5M17.25 12v2.5'], f: [dot(7.5, 12)] },
  // 插头拔离插座：上面插座、下面插头，中间留一道空（2026-11-02 用户选定）；插座内部挖空，插回去时插脚被挡住
  Unplug: { s: ['M9.5 9v2.5', 'M14.5 9v2.5', 'M6.5 11.5h11v1.5a5.5 5.5 0 0 1-11 0z', 'M12 18.5V21.5', rr(5, 2.5, 14, 3.5, 1.5)], k: [{ d: rr(5.75, 3.25, 12.5, 2, 0.75), w: 0 }] },
  Crop: { s: ['M6.5 2.5v13a2 2 0 0 0 2 2h13', 'M2.5 6.5h13a2 2 0 0 1 2 2v13'] },
  Group: { s: [{ d: rr(3, 3, 18, 18, 2.5), dash: '3.6 2.65' }], f: [rr(7, 7, 4, 4, 1), rr(13, 13, 4, 4, 1)] },
  Ungroup: { s: ['M3 8V5.5A2.5 2.5 0 0 1 5.5 3H8', 'M16 21h2.5a2.5 2.5 0 0 0 2.5-2.5V16'], f: [rr(7, 7, 4, 4, 1), rr(13, 13, 4, 4, 1)] },
  // 剪切蒙版（ADR 0191）：圆形的剪切路径罩着一块内容；释放 = 剪切路径变成虚线
  ClipMask: { s: [circ(12, 12, 8.5)], f: [rr(8, 8, 8, 8, 1)] },
  ReleaseClipMask: { s: [{ d: circ(12, 12, 8.5), dash: '3.6 2.65' }], f: [rr(8, 8, 8, 8, 1)] },
  Crosshair: { s: [circ(12, 12, 8), 'M12 2.5v4', 'M12 17.5v4', 'M2.5 12h4', 'M17.5 12h4'] },
  Clipboard: { s: [CLIP_BOARD, CLIP] },
  ClipboardPaste: { s: [CLIP_BOARD, CLIP, 'M9 12h6', 'M9 16h4'] },
  // 原始比例：大小两个同比例的框套在一起（同一个长宽比，尺寸不同）——旧图是竖条 + 半个角，看不出在说比例（2026-12-17 维护者）
  Ratio: { s: [rr(2.5, 5, 19, 14, 2.5), rr(8, 9.25, 8, 5.9, 1.25)] },
  Replace: { s: [rr(13, 3, 8, 8, 2), rr(3, 13, 8, 8, 2), 'M9.5 7H8a3 3 0 0 0-3 3v1', 'M3.5 9.5L5 11l1.5-1.5'] },
  Scaling: { s: [rr(3, 3, 18, 18, 2.5), 'M9 15l7-7', 'M11 8h5v5'] },
  FlipHorizontal2: { s: [poly([[3.5, 7], [8.5, 12], [3.5, 17]], 0.9), poly([[20.5, 7], [15.5, 12], [20.5, 17]], 0.9), { d: 'M12 3.5v17', dash: '3 2.5' }] },
  FlipVertical2: { s: [poly([[7, 3.5], [12, 8.5], [17, 3.5]], 0.9), poly([[7, 20.5], [12, 15.5], [17, 20.5]], 0.9), { d: 'M3.5 12h17', dash: '3 2.5' }] },
  HardDrive: { s: [rr(3, 6, 18, 12, 2.5), 'M3 12h18'], f: [dot(17, 15, 1.4)] },
  BookOpen: { s: ['M12 6.5c-1.6-1.7-4.4-2.2-8.5-2v14.5c4.1-.2 6.9.3 8.5 2 1.6-1.7 4.4-2.2 8.5-2V4.5c-4.1-.2-6.9.3-8.5 2z', 'M12 6.5V21'] },
  // 静止仍是「整圈外形 + 一道横线」原样；悬停时换成打开的文件夹（与 FolderOpen 同形，ghost，只在动作里显形）、
  // 前片落下露出里面一张纸，再合上（ADR 0156，用户 10-31：朝观众打开；压扁前片的版本在 16px 上看着像破了）
  Folder: { s: [FOLDER, 'M3.5 10h17', { d: FOLDER_OPEN_BACK, ghost: true }, { d: FOLDER_OPEN_FRONT, ghost: true }, { d: 'M7 11V9h10V11', ghost: true }],
    sel: { f: [FOLDER, { d: FOLDER_OPEN_BACK + 'z', ghost: true }, { d: FOLDER_OPEN_FRONT, ghost: true }],
      k: ['M3.5 10h17', { d: 'M2.9 11h17.3', ghost: true }] } },
  FolderOpen: { s: [FOLDER_OPEN_BACK, FOLDER_OPEN_FRONT] },
  FolderPlus: { s: [FOLDER, 'M12 10.5v6', 'M9 13.5h6'] },
  // 主页 = 项目列表（顶栏左上角「回到项目列表」）：屋形外框 + 一扇门，两个元素
  House: { s: [poly([[4, 10], [12, 3.5], [20, 10], [20, 20], [4, 20]], 2.5), 'M9.5 20v-4.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1V20'] },
  File: { s: [DOC, DOC_FOLD] },
  // 附件（改图助手输入框，ADR 0175）：一根回形针，一笔画成（外圈 → 内圈）
  Paperclip: { s: ['M19 11l-7.5 7.5a4.5 4.5 0 0 1-6.4-6.4L13 4.2a3 3 0 0 1 4.2 4.2l-7.9 7.9a1.5 1.5 0 0 1-2.1-2.1L14 7.4'] },
  FileUp: { s: [DOC, DOC_FOLD, 'M12 17.5v-6', 'M9.5 14l2.5-2.5 2.5 2.5'] },
  FileCodeCorner: { s: [DOC, DOC_FOLD, 'M10 12l-2 2.5 2 2.5', 'M14 12l2 2.5-2 2.5'] },
  FileExclamationPoint: { s: [DOC, DOC_FOLD, 'M12 11v3.5'], f: [dot(12, 17.5)] },
  FileSliders: { s: [DOC, DOC_FOLD, 'M8.5 13.5h7', 'M8.5 17h7'], f: [dot(13.5, 13.5, 1.5), dot(10.5, 17, 1.5)] },
  ImageOff: { s: [IMG_FRAME, MOUNTAIN], f: [dot(8, 9, 1.6)], k: [{ d: 'M4 4l16 16', w: 4.5 }], o: ['M4 4l16 16'] },
  Layers2: { s: [poly([[12, 5], [20, 9.5], [12, 14], [4, 9.5]], 1.2), 'M4 15.5l8 4.5 8-4.5'],
    sel: { f: [poly([[12, 5], [20, 9.5], [12, 14], [4, 9.5]], 1.2)], s: ['M4 15.5l8 4.5 8-4.5'] } },
  CornerDownLeft: { s: ['M19 4v7.5a2.5 2.5 0 0 1-2.5 2.5H5', 'M9 10l-4 4 4 4'] },
  CornerUpLeft: { s: ['M19 20v-7.5a2.5 2.5 0 0 0-2.5-2.5H5', 'M9 6l-4 4 4 4'] },
  ArrowUp: { s: ['M12 19V5', 'M6.5 10.5L12 5l5.5 5.5'] },
  ArrowDown: { s: ['M12 5v14', 'M6.5 13.5L12 19l5.5-5.5'] },
  ArrowLeft: { s: ['M19 12H5', 'M10.5 6.5L5 12l5.5 5.5'] },
  // 联系作者的入口（信封：外框 + 封口折线；2026-10-22）
  MessageSquare: { s: [rr(3, 4, 18, 13, 2.5), 'M8 17v3.5L12.5 17'] },
  Mail: { s: [rr(3, 5, 18, 14, 2.5), 'M4 8l8 5.5L20 8'] },
  ArrowRight: { s: ['M5 12h14', 'M13.5 6.5L19 12l-5.5 5.5'] },
  ArrowLeftRight: { s: ['M4 12h16', 'M8 8l-4 4 4 4', 'M16 8l4 4-4 4'] },
  ArrowUpToLine: { s: ['M4 4h16', 'M12 20V8', 'M7.5 12.5L12 8l4.5 4.5'] },
  ArrowDownToLine: { s: ['M4 20h16', 'M12 4v12', 'M7.5 11.5L12 16l4.5-4.5'] },
  MoveUp: { s: ['M12 21.5V3.5', 'M7.5 8L12 3.5 16.5 8'] },
  MoveDown: { s: ['M12 2.5v18', 'M7.5 16l4.5 4.5 4.5-4.5'] },
  MoveVertical: { s: ['M12 3v18', 'M7.5 7.5L12 3l4.5 4.5', 'M7.5 16.5L12 21l4.5-4.5'] },
  MoveHorizontal: { s: ['M3 12h18', 'M7.5 7.5L3 12l4.5 4.5', 'M16.5 7.5L21 12l-4.5 4.5'] },
  MoveUpRight: { s: ['M6 18L18 6', 'M8.5 6H18v9.5'] },

  // ───────── 排列（对齐 / 分布） ─────────
  AlignStartHorizontal: { s: ['M3.5 4h17'], f: [bar(6, 7, 4, 10), bar(14, 7, 4, 6)] },
  AlignCenterHorizontal: { s: ['M3.5 12h17'], f: [bar(6, 7, 4, 10), bar(14, 9, 4, 6)] },
  AlignEndHorizontal: { s: ['M3.5 20h17'], f: [bar(6, 7, 4, 10), bar(14, 11, 4, 6)] },
  AlignStartVertical: { s: ['M4 3.5v17'], f: [bar(7, 6, 10, 4), bar(7, 14, 6, 4)] },
  AlignCenterVertical: { s: ['M12 3.5v17'], f: [bar(7, 6, 10, 4), bar(9, 14, 6, 4)] },
  AlignEndVertical: { s: ['M20 3.5v17'], f: [bar(7, 6, 10, 4), bar(11, 14, 6, 4)] },
  AlignHorizontalDistributeCenter: { s: ['M7.5 3v18', 'M16.5 3v18'], f: [bar(5.5, 6, 4, 12), bar(14.5, 8.5, 4, 7)] },
  AlignVerticalDistributeCenter: { s: ['M3 7.5h18', 'M3 16.5h18'], f: [bar(6, 5.5, 12, 4), bar(8.5, 14.5, 7, 4)] },

  // ───────── 文字 ─────────
  Bold: { s: [{ d: 'M7.5 4h5.5a3.5 3.5 0 0 1 0 7H7.5z', w: 2.1 }, { d: 'M7.5 11h6.5a4.25 4.25 0 0 1 0 8.5h-6.5z', w: 2.1 }] },
  Italic: { s: ['M13.5 4.5h5', 'M5.5 19.5h5', 'M14.5 4.5l-5 15'] },
  Underline: { s: ['M6.5 3.5v7a5.5 5.5 0 0 0 11 0v-7', 'M4.5 20.5h15'] },
  // 上下标：x 放大、2 改成更开的写法（2026-11-01 用户指出原来那版不好看）
  Superscript: { s: ['M4 9l7.5 10', 'M11.5 9l-7.5 10', TWO(15, 3)] },
  Subscript: { s: ['M4 5l7.5 10', 'M11.5 5l-7.5 10', TWO(15, 12.5)] },
  // 大小写：A 与单层 a 同一条基线，a 是圆碗 + 右竖（原来的双层 a 在 16px 上读成 ə）
  CaseSensitive: { s: ['M3 18l4.5-12 4.5 12', 'M4.75 14h5.5', circ(17.25, 15.25, 2.75), 'M20 12.5V18'] },
  TextAlignStart: { s: ['M4 6h16', 'M4 12h10', 'M4 18h14'] },
  TextAlignCenter: { s: ['M4 6h16', 'M7 12h10', 'M5 18h14'] },
  TextAlignEnd: { s: ['M4 6h16', 'M10 12h10', 'M6 18h14'] },

  // ───────── 图内元素角色 ─────────
  Fullscreen: { s: ['M3 8V5.5A2.5 2.5 0 0 1 5.5 3H8', 'M16 3h2.5A2.5 2.5 0 0 1 21 5.5V8', 'M21 16v2.5a2.5 2.5 0 0 1-2.5 2.5H16', 'M8 21H5.5A2.5 2.5 0 0 1 3 18.5V16', rr(8, 8, 8, 8, 1.5)] },
  Box: { s: [CUBE, 'M12 12l8-4.5', 'M12 12L4 7.5', 'M12 12v9'] },
  Image: { s: [IMG_FRAME, MOUNTAIN], f: [dot(8, 9, 1.6)] },
  ChartLine: { s: [AXES, 'M7.5 15l4-5 3.5 3 5-6.5'] },
  ChartScatter: { s: [AXES], f: [dot(8.5, 14, 1.6), dot(12, 9, 1.6), dot(15.5, 12.5, 1.6), dot(18.5, 7, 1.6)] },
  ChartColumn: { s: [AXES], f: [rr(7, 12, 3, 5, 1), rr(11.5, 7.5, 3, 9.5, 1), rr(16, 10, 3, 7, 1)] },
  ChartArea: { s: [AXES], f: ['M7.5 16.5V13l4-5 3.5 3 5-6.5v12z'] },
  GitCommitVertical: { s: ['M12 4v16', 'M8.5 4h7', 'M8.5 20h7'], f: [dot(12, 12, 2.4)],
    sel: { s: ['M12 4v5', 'M12 15v5', 'M8.5 4h7', 'M8.5 20h7'], f: [dot(12, 12, 3.2)] } },
  WavesHorizontal: { s: ['M3 7.5c2-2 4-2 6 0s4 2 6 0 4-2 6 0', 'M3 12c2-2 4-2 6 0s4 2 6 0 4-2 6 0', 'M3 16.5c2-2 4-2 6 0s4 2 6 0 4-2 6 0'] },
  Ruler: { s: [rr(3, 8, 18, 8, 2), 'M7 8v3.5', 'M11 8v5', 'M15 8v3.5', 'M19 8v5'] },
  // 左轨「大纲」：选中态与 ListChecks 同一副骨架——左列两块放大成实心圆角块（与它的底块同尺寸），右列两道照旧
  LayoutList: { f: [rr(3.5, 5, 5, 5, 1.2), rr(3.5, 14, 5, 5, 1.2)], s: ['M12 7.5h8.5', 'M12 16.5h8.5'],
    sel: { f: [rr(2.5, 3.5, 8, 8, 2.5), rr(2.5, 12.5, 8, 8, 2.5)], s: ['M13.5 7.5h7', 'M13.5 16.5h7'] } },
  // 左轨「问题」（2026-10-07 设计审计 §9.4）：此前与警告同形（TriangleAlert），轨上一枚警告三角一直在余光里报警。
  // 与 LayoutList 同一副骨架（左列记号 + 右列两道），左列是两枚对勾——「检查清单」，不是「出事了」。选中态是一整块实心清单、勾与行挖空（第十九批：两小块各挖一个勾，16px 下糊成两团黑）
  ListChecks: {
    s: ['M3.5 7.5l2.2 2.2 3.8-4.2', 'M3.5 16.5l2.2 2.2 3.8-4.2', 'M13 7.5h7.5', 'M13 16.5h7.5'],
    sel: { f: [rr(3, 3, 18, 18, 4.5)], k: ['M6.6 8.9l1.4 1.4 2.4-2.8', 'M6.6 15.5l1.4 1.4 2.4-2.8', 'M13.4 8.9h4', 'M13.4 15.5h4'] },
  },
  Blend: { s: [rr(6.5, 3, 7, 18, 2.5), "M6.5 9h7", "M6.5 15h7", "M16 6h2.5", "M16 12h2.5", "M16 18h2.5"] },
  Diamond: { s: [DIAMOND], sel: { f: [DIAMOND] } },
  Hexagon: { s: [poly(regular(12, 12, 9.3, 6, -90), 1.6)] },
  Triangle: { s: [poly([[12, 4], [21, 20], [3, 20]], 1.8)] },
  // 星形 / 弧线（ADR 0185 M1 的两种新形状）：五角星（外 9.5、内 4）、左下到右上的四分之一弧
  Star: { s: [poly(Array.from({ length: 10 }, (_, i) => { const r = i % 2 ? 4 : 9.5; const a = ((-90 + i * 36) * Math.PI) / 180; return [12 + r * Math.cos(a), 12.8 + r * Math.sin(a)] }), 1)] },
  Arc: { s: ['M5 19C5 11.3 11.3 5 19 5'] },
  // 自由路径（ADR 0185）：一条 S 形曲线 + 两端锚点
  Spline: { s: ['M6 18C6 10 18 14 18 6'], f: [dot(6, 18, 1.6), dot(18, 6, 1.6)] },
  // 铅笔（ADR 0185 M8）：一道随手的波浪线，右上一支斜着的笔尖
  Pencil2: { s: ['M3.5 18.5c2.5-3 4.5 1.5 7-1.5s3.5-2 5-3.5', 'M14 9.5l5-5 1.5 1.5-5 5-2.2.7z'] },
  // 路径文字（ADR 0190）：一道向上拱的弧，弧上方一个 T
  PathText: { s: ['M3.5 19.5C7.5 13 16.5 13 20.5 19.5', 'M8 4.5h8', 'M12 4.5V12'] },
  // 路径查找器（ADR 0185 M2）：后方 3..15、前方 9..21 两个圆角方块，重叠区 9..15。合并 = 并起来实心；减去顶层 = 后方实心、
  // 挖掉前方、前方剩虚线；相交 = 两道轮廓、只有重叠区实心；排除重叠 = 都实心、重叠区挖空；分割 = 两道轮廓（切开的线）
  // 渐变（ADR 0186）：方框里两道虚线由密到疏 = 线性；方框里两圈同心虚线 = 径向（属性栏填充 / 描边类型下拉的触发器）
  GradientLinear: { s: [rr(3, 3, 18, 18, 3.5), { d: 'M9 3v18', dash: '2 2' }, { d: 'M15 3v18', dash: '2 4' }] },
  GradientRadial: { s: [rr(3, 3, 18, 18, 3.5), { d: circ(12, 12, 3), dash: '2 2' }, { d: circ(12, 12, 6.5), dash: '2 4' }] },
  PathUnite: { f: [rr(3, 3, 12, 12, 2.5), rr(9, 9, 12, 12, 2.5)] },
  PathMinusFront: { f: [rr(3, 3, 12, 12, 2.5)], k: [{ d: rr(9, 9, 12, 12, 2.5), solid: true }], o: [{ d: rr(9, 9, 12, 12, 2.5), dash: '2 2' }] },
  PathIntersect: { s: [rr(3, 3, 12, 12, 2.5), rr(9, 9, 12, 12, 2.5)], f: [rr(9, 9, 6, 6, 1)] },
  PathExclude: { f: [rr(3, 3, 12, 12, 2.5), rr(9, 9, 12, 12, 2.5)], k: [{ d: rr(9, 9, 6, 6, 1), solid: true }] },
  PathDivide: { s: [rr(3, 3, 12, 12, 2.5), rr(9, 9, 12, 12, 2.5)] },
  // 修边：前方盖住的那部分从后方删掉，两块都留着——后方实心、挖出前方外加一道缝，前方实心压上去
  PathTrim: { f: [rr(3, 3, 12, 12, 2.5)], k: [{ d: rr(9, 9, 12, 12, 2.5), w: 3 }], o: [{ d: rr(9, 9, 12, 12, 2.5), solid: true }] },
  // 复合路径：一块实心中间挖一个洞；偏移路径：两道同心圆角方框；轮廓化描边：一道粗线的外轮廓 + 中线虚线
  // 形状生成器：两个相交的圆角方块，重叠区实心 + 一道拖过的弧线（「拖过几块就并起来」）
  ShapeBuilder: { s: [rr(3, 3, 12, 12, 2.5), rr(9, 9, 12, 12, 2.5), { d: 'M5 19C9 15 15 9 19 5', dash: '2 2' }], f: [rr(9, 9, 6, 6, 1)] },
  // 简化：一条曲线上只剩两端的锚点（实心点）
  SimplifyPath: { s: ['M4 17C8 5 16 19 20 7'], f: [dot(4, 17, 1.6), dot(20, 7, 1.6)] },
  CompoundPath: { f: [rr(3, 3, 18, 18, 3.5)], k: [{ d: circ(12, 12, 4.5), solid: true }] },
  OffsetPath: { s: [rr(3, 3, 18, 18, 4.5), rr(7.5, 7.5, 9, 9, 2)] },
  OutlineStroke: { s: [rr(3, 8.5, 18, 7, 3.5), { d: 'M7.5 12h9', dash: '2 2' }] },
  Braces: { s: ['M8 3.5H7.5a2 2 0 0 0-2 2v4a2 2 0 0 1-2 2 2 2 0 0 1 2 2v4a2 2 0 0 0 2 2H8', 'M16 3.5h.5a2 2 0 0 1 2 2v4a2 2 0 0 0 2 2 2 2 0 0 0-2 2v4a2 2 0 0 1-2 2H16'] },

} satisfies Record<string, IconDef>

/**
 * 像素对齐（ADR 0157，用户 2026-10-31 在清晰度演示页上选定「描边 1.5 + 对齐像素」）：每条路径里落在线上的点
 * （M / L / H / V 的终点、曲线与圆弧的端点）吸到 0.75 的整数倍——16px 图标在 2 倍屏上 1 单位 = 4/3 物理像素，
 * 0.75 单位 = 1 物理像素，描边 1.5 = 2 物理像素，中心线落在整像素上，两侧边缘也就落在整像素上，不再糊成灰边。
 * 曲线的控制点跟着各自端点平移，圆弧半径不动。几何仍按上面的原值写，改图形照常改原值，吸附在这里统一做。
 */
const GRID = 0.75
const ARGC: Record<string, number> = { m: 2, l: 2, h: 1, v: 1, c: 6, s: 4, q: 4, t: 2, a: 7, z: 0 }

export function snapPathToPixelGrid(d: string, grid = GRID, offset = 0): string {
  const snapV = (v: number) => Math.round((v - offset) / grid) * grid + offset
  const toks = d.match(/[a-zA-Z]|-?(?:\d*\.\d+|\d+\.?)(?:e-?\d+)?/g) ?? []
  const out: string[] = []
  let i = 0
  let cmd = ''
  let x = 0, y = 0, sx = 0, sy = 0
  let dx0 = 0, dy0 = 0 // 当前点被吸附挪了多少（下一段曲线的第一个控制点跟着它挪）
  while (i < toks.length) {
    if (/[a-zA-Z]/.test(toks[i])) cmd = toks[i++]
    const C = cmd.toUpperCase()
    const rel = cmd !== C
    if (C === 'Z') { out.push('Z'); x = sx; y = sy; dx0 = snapV(x) - x; dy0 = snapV(y) - y; continue }
    const a = toks.slice(i, i + ARGC[C.toLowerCase()]).map(Number)
    i += ARGC[C.toLowerCase()]
    const P = (ax: number, ay: number): [number, number] => (rel ? [x + ax, y + ay] : [ax, ay])
    const end = (ex: number, ey: number) => { const qx = snapV(ex), qy = snapV(ey); const r = [qx - ex, qy - ey]; x = ex; y = ey; return { qx, qy, dx: r[0], dy: r[1] } }
    if (C === 'M' || C === 'L' || C === 'T') {
      const [ex, ey] = P(a[0], a[1]); const e = end(ex, ey)
      out.push(`${C}${N(e.qx)} ${N(e.qy)}`)
      if (C === 'M') { sx = ex; sy = ey; cmd = rel ? 'l' : 'L' }
      dx0 = e.dx; dy0 = e.dy
    } else if (C === 'H' || C === 'V') {
      const e = C === 'H' ? end(rel ? x + a[0] : a[0], y) : end(x, rel ? y + a[0] : a[0])
      out.push(`L${N(e.qx)} ${N(e.qy)}`); dx0 = e.dx; dy0 = e.dy
    } else if (C === 'C') {
      const [c1x, c1y] = P(a[0], a[1]), [c2x, c2y] = P(a[2], a[3]), [ex, ey] = P(a[4], a[5])
      const e = end(ex, ey)
      out.push(`C${N(c1x + dx0)} ${N(c1y + dy0)} ${N(c2x + e.dx)} ${N(c2y + e.dy)} ${N(e.qx)} ${N(e.qy)}`); dx0 = e.dx; dy0 = e.dy
    } else if (C === 'S' || C === 'Q') {
      const [c2x, c2y] = P(a[0], a[1]), [ex, ey] = P(a[2], a[3])
      const e = end(ex, ey)
      out.push(`${C}${N(c2x + e.dx)} ${N(c2y + e.dy)} ${N(e.qx)} ${N(e.qy)}`); dx0 = e.dx; dy0 = e.dy
    } else if (C === 'A') {
      // 弦长变了半径不变，整圆（两段大弧）会鼓成柠檬形：半径按弦长的伸缩比例跟着缩放
      const sx0 = x, sy0 = y, qsx = x + dx0, qsy = y + dy0
      const [ex, ey] = P(a[5], a[6]); const e = end(ex, ey)
      const before = Math.hypot(ex - sx0, ey - sy0), after = Math.hypot(e.qx - qsx, e.qy - qsy)
      const k = before > 1e-6 ? after / before : 1
      out.push(`A${N(a[0] * k)} ${N(a[1] * k)} ${a[2]} ${a[3]} ${a[4]} ${N(e.qx)} ${N(e.qy)}`); dx0 = e.dx; dy0 = e.dy
    }
  }
  return out.join('')
}

const snapSpec = (p: IconPathSpec): IconPathSpec =>
  typeof p === 'string' ? snapPathToPixelGrid(p) : { ...p, d: snapPathToPixelGrid(p.d) }
const snapVariant = <V extends IconVariant>(v: V): V => {
  const o = { ...v }
  for (const k of ['s', 'f', 'k', 'o'] as const) if (v[k]) o[k] = v[k]!.map(snapSpec)
  return o
}

export const ICON_DEFS = Object.fromEntries(
  Object.entries(RAW_DEFS).map(([name, def]) => {
    const d = def as IconDef
    return [name, { ...snapVariant(d), ...(d.sel ? { sel: snapVariant(d.sel) } : {}) }]
  }),
) as { [K in keyof typeof RAW_DEFS]: IconDef }

export type IconName = keyof typeof ICON_DEFS

/**
 * 12px 专用字形（ADR 0158，用户 2026-11-01 在小图标演示页上选定）：24 网格的图形缩到 12px 后线只剩 0.75px、
 * 坐标落不到像素上，怎么吸附都糊。最常用的这几个小记号在 12 格上另画一份——为了与大图共用动作（角色、
 * 变换原点、位移量都按 24 单位写），坐标仍写在 24 单位里，但只用偶数 = 12px 上的整像素：线 2 单位 = 1px，
 * 线的中心落在奇数（半像素）上，横竖线两侧边缘都是整像素；能走横竖就不走斜线，斜线只用 45°。
 * 状态记号在这里也是实心底 + 挖空，挖空的符号是整像素的矩形，上下两段之间至少留 1px。
 *
 * 路径条数和顺序与大图一一对应（`motion.ts` 的角色按下标套用）。没有小号字形的图标不该用 `ICON_SIZE.xs`，
 * 门禁在 `iconography.test.tsx`。
 */
const SMALL_RING = circ(12, 12, 9)
export const SMALL_DEFS: Partial<Record<IconName, IconDef>> = {
  // 角标「停止」（构建中的图，S5）：12px 下画实心方块——描边方框在 12px 读不出「停止」；6→18 落在整像素 3→9
  Square: { f: [{ d: 'M6 6H18V18H6Z', w: 0 }] },
  ChevronRight: { s: ['M9 5L16 12L9 19'] },
  ChevronDown: { s: ['M5 9L12 16L19 9'] },
  X: { s: ['M6 6L18 18', 'M18 6L6 18'] },
  Check: { s: ['M5 13L10 18L19 7'] },
  Plus: { s: ['M12 5V19', 'M5 12H19'] },
  RotateCcw: { s: ['M5 13a7 7 0 1 0 2-6', 'M7 3V7H11'] },
  RefreshCw: { s: ['M19 13a7 7 0 1 1-2-6', 'M17 3V7H13'] },
  Download: { s: ['M5 20H19', 'M12 4V15', 'M7 10L12 15L17 10'] },
  ExternalLink: { s: ['M10 5H7a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V14', 'M14 5H19V10', 'M19 5L11 13'] },
  // 「跟回画布」（样式面板单图档）：横线都落在奇数上（7 / 11 / 15），12px 整像素
  Link2: { s: ['M10 7H8a4 4 0 0 0 0 8H10', 'M14 7H16a4 4 0 0 1 0 8H14', 'M9 11H15'] },
  Circle: { s: [SMALL_RING] },
  Lock: { s: ['M8 11V8a4 4 0 0 1 8 0v3'], f: [{ d: 'M7 11H17a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V13a2 2 0 0 1 2-2Z', w: 0 }] },
  TriangleAlert: { f: [{ d: 'M12 3.5L21 19H3Z', w: 2 }], k: [{ d: 'M11 8H13V13H11Z', w: 0 }, { d: 'M11 15H13V17H11Z', w: 0 }] },
  Info: { f: [{ d: SMALL_RING, w: 0 }], k: [{ d: 'M11 10H13V17H11Z', w: 0 }, { d: 'M11 6H13V8H11Z', w: 0 }] },
  CircleCheck: { f: [{ d: SMALL_RING, w: 0 }], k: ['M8 12.5L10.5 15L16 9.5'] },
}
