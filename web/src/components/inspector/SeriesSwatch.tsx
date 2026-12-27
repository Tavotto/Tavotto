import { memo } from 'react'

import type { GlyphFact, Manifest, ManifestElement } from '@/lib/api'
import type { PanelObject } from '@/types/document'
import { GLYPH_DASH, GlyphMark } from './GlyphMark'
import { pendingElementGlyph, sampleValues } from './pendingGlyph'

/** 16px 里中间被标记盖住，通用虚线只剩两小截实线；带标记时改用更密的节奏，左右各露出一个断口 */
const MARKED_DASH: Record<string, string> = { '--': '2.4 1.6', dashed: '2.4 1.6', dashdot: '2.4 1.2 1 1.2', dotted: '1 1.4', '-.': '2.4 1.2 1 1.2', ':': '1 1.4' }

/** 有小样的角色：图上画得出「一种颜色 + 一种线型 / 标记」的数据系列；其余角色照旧用角色图标 */
const SWATCH_ROLES = new Set(['line', 'scatter', 'bar_series', 'bar', 'errorbar', 'fill'])

const isPaint = (v: unknown): v is string => typeof v === 'string' && v !== '' && v !== 'none'
const firstPaint = (v: unknown): string | undefined => (Array.isArray(v) ? v.find(isPaint) : isPaint(v) ? v : undefined)

/**
 * 一个系列此刻的小样（含还没重画回来的修改），序列化成字符串：元素树的行按 prop 浅比较，
 * 字符串相同就不重画。说不出颜色时返回 undefined，由调用方退回角色图标。
 */
export function seriesSwatchKey(panel: PanelObject, el: ManifestElement, manifest: Manifest): string | undefined {
  if (!SWATCH_ROLES.has(el.role) || el.is_colorbar) return undefined
  const v = sampleValues(el.gid, manifest, panel)
  let g: GlyphFact | undefined = pendingElementGlyph(panel, el)
  if (!g) {
    const alpha = typeof v('alpha') === 'number' ? { alpha: v('alpha') as number } : {}
    const face = firstPaint(v('facecolor'))
    const edge = firstPaint(v('edgecolor'))
    const color = firstPaint(v('color'))
    if (el.role === 'errorbar' || el.role === 'line') {
      const c = color ?? edge
      g = c ? { line: { color: c, style: String(v('linestyle') ?? '-'), width: 1.5 }, ...alpha } : undefined
    } else {
      const f = face ?? color
      g = f || edge ? { patch: { face: f ?? 'none', edge: edge ?? 'none' }, ...alpha } : undefined
    }
  }
  return g && (g.line || g.marker || g.patch) ? JSON.stringify([el.role, g]) : undefined
}

/**
 * 元素树行首的系列小样：与角色图标同一个 16px 槽。画的是印在纸上的颜色，所以垫一小片纸色
 * （与图例卡色样同一做法），深色外观下深色的线才看得见。只是预览，名字仍由行文字说。
 */
export const SeriesSwatch = memo(function SeriesSwatch({ swatch }: { swatch: string }) {
  const [role, g] = JSON.parse(swatch) as [string, GlyphFact]
  return (
    <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-xs bg-paper/85" aria-hidden data-series-swatch={role}>
      <svg width={16} height={16} viewBox="0 0 16 16" fill="none">
        <g opacity={g.alpha}>
          {g.line && (
            <path
              d={role === 'errorbar' ? 'M8 3V13M5.5 3H10.5M5.5 13H10.5' : 'M0 8H16'}
              stroke={g.line.color}
              strokeWidth={Math.max(1.25, Math.min(2.25, g.line.width))}
              strokeDasharray={role === 'errorbar' ? undefined : ((g.marker && MARKED_DASH[g.line.style]) ?? GLYPH_DASH[g.line.style])}
            />
          )}
          {g.marker && (
            <g transform={g.line ? 'translate(4.4 4.4) scale(.6)' : 'translate(2 2)'}>
              <GlyphMark marker={g.marker} fallback={<circle cx={6} cy={6} r={3} fill={g.marker.paints[0]?.[0]} />} />
            </g>
          )}
          {g.patch &&
            (role === 'fill' ? (
              <path d="M2 10C5 9 8 5 14 3.5V9.5C9 10.5 6 13 2 13.5Z" fill={g.patch.face} stroke={g.patch.edge} strokeWidth={0.75} />
            ) : (
              <path d="M3 13V8H6.5V13ZM9.5 13V3H13V13Z" fill={g.patch.face} stroke={g.patch.edge} strokeWidth={0.75} />
            ))}
        </g>
      </svg>
    </span>
  )
})
