import type { Manifest } from '@/lib/api'
import type { ColorGroup, SeriesRef } from './colorKeys'

/**
 * 一批系列**此刻在图上**用着的颜色（去重、按出现顺序）。只读 manifest 里那一格现在的值，不参与配色计算。
 * 颜色不是一个字符串（逐点上色）的系列读不出来，跳过。逐柱分色的一条读它自己那几根柱。
 */
export function currentSeriesColors(
  series: readonly SeriesRef[],
  manifestOf: (panelId: string) => Manifest | null | undefined,
): string[] {
  const colors: string[] = []
  for (const s of series) {
    const elements = manifestOf(s.panelId)?.elements
    for (const gid of s.bars ?? [s.gid]) {
      const v = elements?.find((e) => e.gid === gid)?.editable.find((f) => f.prop === s.prop)?.value
      if (typeof v !== 'string') continue
      const c = v.toLowerCase()
      if (!colors.includes(c)) colors.push(c)
    }
  }
  return colors
}

/** 每一组此刻在图上用着的颜色 */
export function currentGroupColors(
  groups: readonly ColorGroup[],
  manifestOf: (panelId: string) => Manifest | null | undefined,
): Map<string, string[]> {
  return new Map(groups.map((g) => [g.key, currentSeriesColors(g.series, manifestOf)]))
}
