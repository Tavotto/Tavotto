import { isEdited } from '@/lib/overrideCounts'
import type { Manifest, ManifestElement } from '@/lib/api'
import { msg, t as translate } from '@/i18n'
import { pagePtLens } from '@/lib/stylePresets'
import { canPreviewStyle } from '@/lib/svgStyle'
import { clearOverride, setOverride } from '@/store/actions'
import { previewStyle } from '@/store/svgPreviewStore'
import type { PanelObject } from '@/types/document'
import { useFieldGesture } from './elementWrite'
import { fieldVisible } from './presentation/registry'
import { propLabel } from './roles/registry'
import type { TickAxisAdapter } from './controls/TickTaskCard'
import type { AxisTickState, TickDirection } from './controls/TickAndSpineDiagram'
import { effectiveOverride } from '@/lib/effectiveOverride'

/**
 * 刻度写入面的组装。
 *
 * 宿主由清单的 `tick_host` 声明，旧清单沿用 `axes_0.xticks` 这样的 gid。
 * 四边开关（`ticks_top` 等）住在 **axes 自己**
 * 身上，方向 / 长度 / 宽度 / 次刻度住在 **ticks 元素**身上——两组字段分属
 * 两个 manifest 元素，这就是「刻度这件事被拆散」的根因。界面把它们并到
 * 一张卡上，写入仍各回各的元素，一个字节的协议都没动。
 */

/** 子图 gid → 该轴的刻度元素 */
export function tickElementOf(
  manifest: Manifest | null | undefined,
  axesGid: string,
  axis: TickAxis,
): ManifestElement | undefined {
  const groups = manifest?.elements.filter((element) => {
    const host = tickHostOf(element)
    return host?.axesGid === axesGid && host.axis === axis
  })
  return groups?.length === 1 ? groups[0] : undefined
}

/** 三条轴：Z 只有 3D 图有（`manifest.py` 的 `tick_axes` 在 is3d 时多一条） */
export type TickAxis = 'x' | 'y' | 'z'

/** 刻度元素 gid → 它属于哪个轴、宿主子图是谁 */
export function tickHostOf(
  element: Pick<ManifestElement, 'gid' | 'role' | 'tick_host'> | null | undefined,
): { axesGid: string; axis: TickAxis } | null {
  if (element?.role !== 'ticks') return null
  const host = element.tick_host
  if (host) return { axesGid: host.axes_gid, axis: host.axis }
  const m = element.gid.match(/^(.*)\.([xyz])ticks$/)
  return m ? { axesGid: m[1], axis: m[2] as TickAxis } : null
}

/**
 * 一个轴的刻度写入器。`element` 为空（引擎没发这个轴的刻度元素）时回 null，
 * 但**hook 调用次数不变**——调用方可以无条件为 X / Y 各调一次。
 */
export function useTickAxisAdapter(
  panel: PanelObject,
  element: ManifestElement | undefined,
  axis: TickAxis,
): TickAxisAdapter | null {
  const gesture = useFieldGesture(panel, msg('element.editElement', undefined, 'inspector'))
  if (!element) return null
  const gid = element.gid
  const role = element.role
  // 刻度长宽是页面上的 pt（`pagePtLens`，与属性页其余各处、样式面板同一个换算）：
  // 读出来、字段上下界、收进来的值都在页面上，写 override 之前换回脚本值
  const lens = pagePtLens(panel)
  const rawField = (prop: string) => element.editable.find((f) => f.prop === prop)
  const fieldOf = (prop: string) => lens.field(rawField(prop))
  const read = (prop: string) => {
    const ov = effectiveOverride(panel.overrides, gid, prop)
    return lens.toPage(prop, ov ? ov.value : rawField(prop)?.value)
  }
  const write = (prop: string, pageValue: unknown, immediate = false) => {
    const value = lens.toScript(prop, pageValue)
    // 刻度是 manifest 的伪元素，gid 在 SVG 里不存在——预览必然失败，
    // 这里照旧问一次 canPreviewStyle 而不是写死 false：能力表是唯一权威，
    // 哪天引擎给刻度发了真 gid，这条路自动就通了
    const previewable = canPreviewStyle(role, prop)
    if (previewable && !gesture.isOpen()) {
      gesture.start(
        translate('element.editProp', { ns: 'inspector', label: propLabel(prop, role) }),
      )
    }
    const previewed = previewable && previewStyle(gid, role, prop, value)
    setOverride(panel.id, gid, prop, value, previewed ? 'none' : immediate)
    gesture.touch()
  }
  const isOverridden = (prop: string) => isEdited(panel, gid, prop)
  return {
    axis,
    gid,
    has: (prop) => !!rawField(prop),
    fieldOf,
    read,
    // 与通用列表同一条「开关 → 从属字段」判据（次刻度关着收起长宽）
    visible: (prop) => fieldVisible(role, prop, { read, isOverridden }),
    write: (prop, value) => write(prop, value),
    writeOnce: (prop, value) => {
      write(prop, value, true)
      gesture.end()
    },
    beginGesture: gesture.start,
    endGesture: gesture.end,
    isOverridden,
    reset: (prop) => clearOverride(panel.id, gid, prop),
  }
}

const DIRECTIONS = new Set<TickDirection>(['in', 'out', 'inout'])

/**
 * 状态图要画成什么样。**读的是真实字段**，不是画死的「朝外」——
 * 引擎没给 direction（3D 轴）时才回落到 matplotlib 默认 out。
 */
export function axisTickState(adapter: TickAxisAdapter | null): AxisTickState {
  if (!adapter) return { direction: 'out', minor: false }
  const raw = adapter.read('direction')
  const direction = DIRECTIONS.has(raw as TickDirection) ? (raw as TickDirection) : 'out'
  return { direction, minor: adapter.read('minor_visible') === true }
}
