import type { PanelOverride } from '@/types/document'
import type { ManifestElement } from './api'
import type { MarkerFollows } from './svgStyle'

/**
 * 曲线标记的面色 / 描边跟不跟着曲线色走。依据是清单里引擎给的 `follows`；另设过（含还没画回来的
 * override）的不跟，半填充标记的另一半有自己的颜色、说不准，面色不跟。非曲线回 undefined。
 */
export function markerFollows(element: ManifestElement, overrides: readonly PanelOverride[]): MarkerFollows | undefined {
  if (element.role !== 'line') return undefined
  const follows = (prop: string) =>
    element.editable.some((f) => f.prop === prop && f.follows === 'color')
    && !overrides.some((o) => o.gid === element.gid && o.prop === prop)
  const half = element.editable.some((f) => f.prop === 'marker' && f.marker_current && 'half' in f.marker_current && !!f.marker_current.half)
  return { face: follows('markerfacecolor') && !half, edge: follows('markeredgecolor') }
}
