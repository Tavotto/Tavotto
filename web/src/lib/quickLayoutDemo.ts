/**
 * 「一键排版」预览动画的几何（ADR 0199 修订「示意预览」）：四张示例科研图（`scripts/gen_quick_layout_preview_assets.py` 用 matplotlib 生成的
 * 静态 SVG，每张两版——乱放版用各自的图幅 / 字体 / 字号 / 绘图框位置，排好版用统一的图幅、字号与 axes.position）。
 * 这里只算每张图在舞台上的位姿：乱放版（各自原始图幅、散放、微微歪斜、略有叠压）与排好版（2 × 2 网格，同行绘图框下边、同列左边对齐）。
 * 纯函数：不碰 DOM、不读文档、不请求任何接口。
 */
import manifest from '@/components/hints/quickLayoutPreview/manifest.json'

export const SCENE_W = 320
export const SCENE_H = 196
export const SCENE_PAPER = { x: 12, y: 10, w: 296, h: 156 } as const
/** 把设计 px 缩到舞台上用的系数（两版共用，保持各图原有的相对大小） */
const K = 0.96

export type Pose = { x: number; y: number; w: number; h: number; rot: number }
export type SceneFigure = { id: string; messyFile: string; tidyFile: string; messy: Pose; tidy: Pose; letter: { x: number; y: number } }

/** 乱放版：每张图的左上角（相对纸面）与歪斜角度，手工排成「随手摆的」——挨得不齐、略有叠压 */
const MESSY_PLACE: Record<string, { x: number; y: number; rot: number }> = {
  a: { x: 6, y: 4, rot: -2.2 },
  b: { x: 134, y: 0, rot: 2.6 },
  c: { x: 18, y: 80, rot: 1.4 },
  d: { x: 194, y: 74, rot: -2.8 },
}
const COLS = 2
const GAP_X = 14
const GAP_Y = 10

export function buildScene(): SceneFigure[] {
  const cell = manifest.tidy.cell
  const cw = cell[0] * K
  const ch = cell[1] * K
  const x0 = SCENE_PAPER.x + (SCENE_PAPER.w - (COLS * cw + (COLS - 1) * GAP_X)) / 2
  const rows = Math.ceil(manifest.figures.length / COLS)
  const y0 = SCENE_PAPER.y + (SCENE_PAPER.h - (rows * ch + (rows - 1) * GAP_Y)) / 2 + 3 // 序号占在格子上方，整体略下移，纸面上下留白才匀
  return manifest.figures.map((f, i) => {
    const m = MESSY_PLACE[f.id]
    const tidy: Pose = { x: x0 + (i % COLS) * (cw + GAP_X), y: y0 + Math.floor(i / COLS) * (ch + GAP_Y), w: cw, h: ch, rot: 0 }
    const messy: Pose = { x: SCENE_PAPER.x + m.x, y: SCENE_PAPER.y + m.y, w: f.messy.w * K, h: f.messy.h * K, rot: m.rot }
    // 序号 (a)(b)… 落在排好版每格的左上角（绘图框左上外侧）
    const letter = { x: tidy.x + 1, y: tidy.y - 4 }
    return { id: f.id, messyFile: f.messy.file, tidyFile: f.tidy.file, messy, tidy, letter }
  })
}
