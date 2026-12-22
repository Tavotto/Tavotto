import type { Manifest } from '@/lib/api'
import type { ColorGroup } from './colorKeys'

/**
 * 每一组**此刻在图上**用着的颜色（去重、按出现顺序）。只读 manifest 里那一格现在的值，不参与配色计算。
 * 颜色不是一个字符串（逐点上色、逐柱上色）的系列读不出来，跳过。
 */
export function currentGroupColors(
  groups: readonly ColorGroup[],
  manifestOf: (panelId: string) => Manifest | null | undefined,
): Map<string, string[]> {
  const out = new Map<string, string[]>()
  for (const g of groups) {
    const colors: string[] = []
    for (const s of g.series) {
      const v = manifestOf(s.panelId)
        ?.elements.find((e) => e.gid === s.gid)
        ?.editable.find((f) => f.prop === s.prop)?.value
      if (typeof v !== 'string') continue
      const c = v.toLowerCase()
      if (!colors.includes(c)) colors.push(c)
    }
    out.set(g.key, colors)
  }
  return out
}
