/**
 * 「一键排版」预览动画的几何（ADR 0199 修订「示意预览」，stage view 版）：纯函数，只算两套摆法——
 * `messy`（随意乱放：大小不一、位置歪斜、绘图框错开、字号不一）和 `tidy`（排好：同行绘图框下边对齐、同列左边对齐、字号统一、序号落位）。
 * 排好的那套直接取 `lib/layoutSketch` 的真规则（只画 Pro 真会做的），乱放那套是由它**确定性地**搅出来的（同一个模板每次一样，测试好写）。
 * 不写文档、不调用 `/api/pro/*`，也不读授权字段；授权判断仍只在后端两处（ADR 0199 §九）。
 */
import { sketchLayout, type SketchTemplate } from './layoutSketch'

/** 舞台设计尺寸（px）：`components/hints/QuickLayoutScene` 与浮层的占位盒共用 */
export const SCENE_W = 320
export const SCENE_H = 204
/** 纸面（栏宽的那张纸）在舞台里的位置 */
export const SCENE_PAPER = { x: 12, y: 10, w: 296, h: 156 } as const
/** 示意图之间 / 到纸边的最小留边（px） */
const PAD = 8

/** 浮层里给的模板（与画布上有几张图无关）：每个模板用它自己的示例图张数 */
export const SCENE_TEMPLATES = ['side', 'row3', 'grid22', 'oneThree'] as const satisfies readonly SketchTemplate[]
export type SceneTemplate = (typeof SCENE_TEMPLATES)[number]
export const SCENE_DEFAULT: SceneTemplate = 'grid22'
const COUNT: Record<SceneTemplate, number> = { side: 2, row3: 3, grid22: 4, oneThree: 4 }
/** 示例图的宽高比（取期刊里常见的横向小图）：按模板取，让排好后的内容尽量铺满纸宽 */
const ASPECTS: Record<SceneTemplate, number[]> = {
  side: [1.6, 1.55],
  row3: [1.3, 1.25, 1.35],
  grid22: [2.2, 2.1, 2.25, 2.15],
  oneThree: [1.6, 2.4, 2.5, 2.45],
}

export interface Box {
  x: number
  y: number
  w: number
  h: number
}

/** 一张示意图在某个状态下的样子：绘图框、旋转、刻度占位的大小、序号的位置与字号 */
export interface Pose {
  axes: Box
  /** 度，顺时针；排好时恒为 0 */
  rot: number
  /** 刻度标签占位条：高、Y 轴那几条的宽（px） */
  tickH: number
  yTickW: number
  label: { x: number; y: number; size: number }
}

export interface SceneItem {
  id: string
  text: string
  messy: Pose
  tidy: Pose
  /** 0 / 1：曲线的两种示意走势 */
  tone: number
}

export interface Scene {
  template: SceneTemplate
  items: SceneItem[]
  /** 排好后至少两张图共用的行下边（y）/ 列左边（x），舞台 px */
  guides: { rows: number[]; cols: number[] }
}

/** 排好后全版统一的字号（px）：序号与刻度占位条的高 */
export const TIDY_LABEL_PX = 8.5
export const TIDY_TICK_H = 3

/** 确定性的「随机」：同一个下标永远得到同一个数（0–1） */
const jitter = (i: number, salt: number): number => {
  const v = Math.sin((i + 1) * 12.9898 + salt * 78.233) * 43758.5453
  return v - Math.floor(v)
}
const spread = (i: number, salt: number, lo: number, hi: number): number => lo + (hi - lo) * jitter(i, salt)

const EPS = 1e-6
const shared = (vals: number[]): number[] => {
  const out: number[] = []
  for (const v of vals) {
    if (out.some((o) => Math.abs(o - v) < EPS)) continue
    if (vals.filter((u) => Math.abs(u - v) < EPS).length >= 2) out.push(v)
  }
  return out.sort((a, b) => a - b)
}

export function buildScene(template: SceneTemplate = SCENE_DEFAULT): Scene {
  const n = COUNT[template]
  const sk = sketchLayout(
    template,
    Array.from({ length: n }, (_, i) => ({ id: `s${i}`, aspect: ASPECTS[template][i] })),
    100,
  )
  const k = Math.min((SCENE_PAPER.w - 2 * PAD) / sk.page.w, (SCENE_PAPER.h - 2 * PAD) / sk.page.h)
  const ox = SCENE_PAPER.x + (SCENE_PAPER.w - sk.page.w * k) / 2
  const oy = SCENE_PAPER.y + (SCENE_PAPER.h - sk.page.h * k) / 2
  const at = (r: { x: number; y: number; w: number; h: number }): Box => ({ x: ox + r.x * k, y: oy + r.y * k, w: r.w * k, h: r.h * k })

  const items: SceneItem[] = sk.items.map((it, i) => {
    const axes = at(it.axes)
    const box = at(it.image)
    const strip = sk.labelStrip * k
    const room = Math.max(axes.x - box.x - 3, 3)
    const tidyYw = Math.min(5 + (i % 3) * 3.5, room)
    const tidy: Pose = {
      axes,
      rot: 0,
      tickH: TIDY_TICK_H,
      yTickW: tidyYw,
      label: { x: box.x, y: box.y - strip - 0.5, size: TIDY_LABEL_PX },
    }
    // 乱放：中心偏离、大小不一（0.72–1.3 倍）、略微歪斜、刻度与序号字号各不相同；整体留在纸面内
    // 奇偶下标一小一大再加一点抖动：只有 2 张图时也一定「大小不一」
    const big = i % 2 === 1
    const sx = big ? spread(i, 1, 1.12, 1.3) : spread(i, 1, 0.72, 0.88)
    const sy = big ? spread(i, 2, 1.1, 1.26) : spread(i, 2, 0.74, 0.9)
    const w = axes.w * sx
    const h = axes.h * sy
    const cx = axes.x + axes.w / 2 + spread(i, 3, -16, 16)
    const cy = axes.y + axes.h / 2 + spread(i, 4, -14, 14)
    const clampTo = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), Math.max(lo, hi))
    const mx = clampTo(cx - w / 2, SCENE_PAPER.x + 14, SCENE_PAPER.x + SCENE_PAPER.w - 4 - w)
    const my = clampTo(cy - h / 2, SCENE_PAPER.y + 14, SCENE_PAPER.y + SCENE_PAPER.h - 10 - h)
    const size = big ? spread(i, 5, 10.5, 12.5) : spread(i, 5, 6, 7.5)
    const messy: Pose = {
      axes: { x: mx, y: my, w, h },
      rot: (big ? 1 : -1) * spread(i, 6, 1, 2.4),
      tickH: spread(i, 7, 1.7, 4),
      yTickW: spread(i, 8, 3, 9),
      label: {
        x: Math.max(mx - spread(i, 9, 2, 14), SCENE_PAPER.x + 2),
        y: Math.max(my - size - spread(i, 10, 3, 8), SCENE_PAPER.y + 2),
        size,
      },
    }
    return { id: it.id, text: it.label, messy, tidy, tone: i % 2 }
  })

  return {
    template,
    items,
    guides: {
      rows: shared(items.map((i) => i.tidy.axes.y + i.tidy.axes.h)),
      cols: shared(items.map((i) => i.tidy.axes.x)),
    },
  }
}
