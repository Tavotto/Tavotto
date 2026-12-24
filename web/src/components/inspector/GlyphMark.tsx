import type { ReactNode } from 'react'

import type { GlyphFact } from '@/lib/api'
import { MarkerGlyph } from './controls/MarkerPicker'

/** 小图示的虚线节奏（曲线小样张与图例卡色样共用） */
export const GLYPH_DASH: Record<string, string> = {
  '--': '5 3', dashed: '5 3', ':': '1.2 2.6', dotted: '1.2 2.6', '-.': '6 2.5 1.2 2.5', dashdot: '6 2.5 1.2 2.5',
}

/** 图上有没有连线：`None` / 空串 = 只有标记 */
export const hasStroke = (style: unknown) => !/^(none|)$/i.test(String(style ?? '-').trim())

/**
 * 一颗标记，照引擎说的样子画（形状、空心 / 实心、边色、半填充）。12×12，中心在 (6, 6)。
 * `k` = 第几颗：散点的点有几种颜色时轮着用。`ink` 换算颜色（小样张要避开与底色相近的颜色）。
 */
export function GlyphMark({ marker, k = 0, ink = (c) => c, fallback }: {
  marker: NonNullable<GlyphFact['marker']>
  k?: number
  ink?: (c: string) => string
  fallback?: ReactNode
}) {
  const [raw, rim] = marker.paints[k % marker.paints.length] ?? ['none', 'none']
  // 有不同颜色的描边时填充照实画（白底彩边）；没有描边托着时才换算成看得见的颜色
  const face = raw === 'none' ? raw : rim !== 'none' && rim !== raw ? raw : ink(raw)
  const edge = rim === 'none' ? 'none' : ink(rim)
  const code = marker.shape.kind === 'named' ? marker.shape.name : ''
  return <MarkerGlyph code={code} fact={marker.shape} paint={{ face, edge }} fallback={fallback} />
}
