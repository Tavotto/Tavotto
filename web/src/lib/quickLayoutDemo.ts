/**
 * 「一键排版」预览动画的几何（ADR 0199 修订「示意预览」）：四张示例科研图（`scripts/gen_quick_layout_preview_assets.py`
 * 用 matplotlib 生成的静态 SVG，每张两版）。乱放版是各自的图幅 / 字体 / 字号 / 绘图框位置、水平放正、间距不均略有叠压；
 * 排好版的图幅、摆放、序号位置与坐标轴位置**都是我们自己的一键排版求解器真排出来的**，记在 manifest（单位 mm）。
 * 这里只把 mm 摆位换算成舞台上的像素位姿。纯函数：不碰 DOM、不读文档、不请求任何接口。
 */
import manifest from '@/components/hints/quickLayoutPreview/manifest.json'

export const SCENE_W = 320
export const SCENE_H = 244
export const SCENE_PAPER = { x: 12, y: 10, w: 296, h: 200 } as const
const MM_PT = 25.4 / 72

export type Pose = { x: number; y: number; w: number; h: number }
export type SceneFigure = { id: string; messyFile: string; tidyFile: string; messy: Pose; tidy: Pose; letter: { x: number; y: number } }
export type Scene = { figures: SceneFigure[]; letterPx: number }

export function buildScene(): Scene {
  const [mw, mh] = manifest.messy_canvas
  const [tw, th] = manifest.tidy_page
  // 乱放画布与排好的页面用同一个比例尺，各自在纸面里居中（求解器的页面随内容收紧，所以两者大小不同）
  const s = Math.min(SCENE_PAPER.w / Math.max(mw, tw), SCENE_PAPER.h / Math.max(mh, th)) * 0.97
  const at = (w: number, h: number) => ({ ox: SCENE_PAPER.x + (SCENE_PAPER.w - w * s) / 2, oy: SCENE_PAPER.y + (SCENE_PAPER.h - h * s) / 2 })
  const m = at(mw, mh)
  const t = at(tw, th)
  const figures = manifest.figures.map((f) => ({
    id: f.id,
    messyFile: f.messy.file,
    tidyFile: f.tidy.file,
    messy: { x: m.ox + f.messy.x * s, y: m.oy + f.messy.y * s, w: f.messy.w * s, h: f.messy.h * s },
    tidy: { x: t.ox + f.tidy.x * s, y: t.oy + f.tidy.y * s, w: f.tidy.w * s, h: f.tidy.h * s },
    letter: { x: t.ox + f.tidy.label[0] * s, y: t.oy + f.tidy.label[1] * s },
  }))
  return { figures, letterPx: manifest.label_pt * MM_PT * s * 1.3 }
}
