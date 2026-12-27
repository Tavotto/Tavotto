import { memo } from 'react'

import type { GlyphFact, Manifest, ManifestElement } from '@/lib/api'
import type { PanelObject } from '@/types/document'
import { effectiveOverride } from '@/lib/effectiveOverride'
import { GLYPH_DASH, GlyphMark, hasStroke } from './GlyphMark'
import { pendingElementGlyph, sampleValues } from './pendingGlyph'

/** 16px 里中间被标记盖住，通用虚线只剩两小截实线；带标记时改用更密的节奏，左右各露出一个断口 */
const MARKED_DASH: Record<string, string> = { '--': '2.4 1.6', dashed: '2.4 1.6', dashdot: '2.4 1.2 1 1.2', dotted: '1 1.4', '-.': '2.4 1.2 1 1.2', ':': '1 1.4' }

/** 有小样的角色：图上画得出「一种颜色 + 一种线型 / 标记」的数据系列；其余角色照旧用角色图标 */
const SWATCH_ROLES = new Set(['line', 'scatter', 'bar_series', 'bar', 'errorbar', 'fill'])

const isPaint = (v: unknown): v is string => typeof v === 'string' && v !== '' && v !== 'none'
const firstPaint = (v: unknown): string | undefined => (Array.isArray(v) ? v.find(isPaint) : isPaint(v) ? v : undefined)

type Read = (prop: string) => unknown

/** 这个元素整个看得见吗。多个值（`mixed`）且没被新值盖掉时，第一个成员说不了全体 */
function shown(panel: PanelObject, el: ManifestElement, read: Read): boolean {
  const all = (prop: string) =>
    !el.editable.find((f) => f.prop === prop)?.mixed || !!effectiveOverride(panel.overrides, el.gid, prop)
  return !((read('visible') === false && all('visible')) || (read('alpha') === 0 && all('alpha')))
}

/** 色块此刻真画出来的面与边；两样都没有返回 undefined */
function patchOf(read: Read): GlyphFact['patch'] {
  const faces = read('facecolor') ?? read('color')
  // 没有面色这一项（渐变、按数值上色）说不出面是什么色，不能当成空心
  if (faces === undefined) return undefined
  const face = read('fill') === false ? undefined : firstPaint(faces)
  const edge = read('linewidth') === 0 ? undefined : firstPaint(read('edgecolor'))
  return face || edge ? { face: face ?? 'none', edge: edge ?? 'none' } : undefined
}

/** 各点 / 各柱 / 各条颜色不一，且没有还没画回来的整组新值 */
function mixedColor(panel: PanelObject, el: ManifestElement, prop: string): boolean {
  const field = el.editable.find((f) => f.prop === prop)
  return !!field?.mixed && !effectiveOverride(panel.overrides, el.gid, prop)
}

/** 全组一样才返回那一个；不一样返回 undefined，拿第一种会让人以为整组都是它 */
function same<T>(all: T[]): T | undefined {
  return new Set(all.map((x) => JSON.stringify(x))).size === 1 ? all[0] : undefined
}

/** 从引擎给的样子里去掉图上其实没画的那几笔 */
function drawn(role: string, g: GlyphFact, read: Read): GlyphFact {
  const flat = read('linewidth') === 0
  if (g.line && ((role === 'line' && flat) || !(g.line.width > 0) || !hasStroke(g.line.style) || !isPaint(g.line.color))) delete g.line
  const m = g.marker
  if (m) {
    // 散点的 `linewidth` 是标记的描边
    if (role === 'scatter' && flat) m.paints = m.paints.map(([face]) => [face, 'none'])
    // 多种 / 太复杂的形状画不出来，不拿圆点顶替
    const known = m.shape.kind === 'named' || m.shape.kind === 'path'
    const paint = same(m.paints)
    if (!known || read('markersize') === 0 || read('size') === 0 || !paint?.some(isPaint)) delete g.marker
  }
  return g
}

/**
 * 一个系列此刻的小样（含还没重画回来的修改），序列化成字符串：元素树的行按 prop 浅比较，
 * 字符串相同就不重画。小样只画图上真有的东西；看不见或说不出时返回 undefined，由调用方退回角色图标。
 */
export function seriesSwatchKey(panel: PanelObject, el: ManifestElement, manifest: Manifest): string | undefined {
  if (!SWATCH_ROLES.has(el.role) || el.is_colorbar) return undefined
  const v = sampleValues(el.gid, manifest, panel)
  // 柱形系列的字段说的是第一根柱子，逐根看
  if (el.role !== 'bar_series' && !shown(panel, el, v)) return undefined
  const pending = pendingElementGlyph(panel, el)
  // 描边跟着填充走时，整组改了填充色、图还没回来，描边也一起是新色
  const face = el.role === 'scatter' && el.editable.find((f) => f.prop === 'edgecolor')?.follows === 'facecolor' && !effectiveOverride(panel.overrides, el.gid, 'edgecolor')
    ? effectiveOverride(panel.overrides, el.gid, 'facecolor')?.value
    : undefined
  if (pending?.marker && isPaint(face)) pending.marker.paints = pending.marker.paints.map(() => [face, face])
  let g: GlyphFact | undefined = pending && drawn(el.role, pending, v)
  if (!g) {
    const alpha = typeof v('alpha') === 'number' ? { alpha: v('alpha') as number } : {}
    if (el.role === 'line' || el.role === 'errorbar') {
      const over = (prop: string) => effectiveOverride(panel.overrides, el.gid, prop)?.value
      // 误差棒画的是误差线自己的颜色；整条改色（`color`）会把它一起改掉
      const paint = el.role === 'errorbar' ? (over('ecolor') ?? over('color') ?? v('ecolor') ?? v('color')) : (v('color') ?? v('edgecolor'))
      const color = firstPaint(paint)
      const style = String(v('linestyle') ?? '-')
      const stroked = v('linewidth') !== 0 && (el.role === 'errorbar' || hasStroke(style))
      g = color && stroked ? { line: { color, style, width: 1.5 }, ...alpha } : undefined
    } else if (el.role !== 'scatter') {
      const bars = el.role === 'bar_series' ? manifest.elements.filter((e) => e.gid.startsWith(`${el.gid}.bar_`)) : []
      const reads = bars.length
        ? bars.map((bar): Read => {
            const own = sampleValues(bar.gid, manifest, panel)
            // 整组改的值盖住没有单独改过的柱子
            const read: Read = (prop) => {
              const group = !effectiveOverride(panel.overrides, bar.gid, prop) && effectiveOverride(panel.overrides, el.gid, prop)
              return group ? group.value : own(prop)
            }
            return (prop) => (shown(panel, bar, read) ? read(prop) : undefined)
          })
        : shown(panel, el, v) && !mixedColor(panel, el, 'facecolor') && !(v('linewidth') !== 0 && mixedColor(panel, el, 'edgecolor')) ? [v] : []
      const patch = same(reads.map(patchOf).filter(Boolean))
      g = patch ? { patch, ...alpha } : undefined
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
              <GlyphMark marker={g.marker} />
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
