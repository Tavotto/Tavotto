/**
 * `/2` 计算框的精确配对帧：读取与 S ↔ F 的双向换算。
 *
 * 只读渲染态（`renderStore`），不写文档、不进历史；写入侧仍只走
 * `store/actions.chartFrameWrites` 那一个适配器。放在 lib 里是因为几何读取
 * （`lib/elementGeom`）与动作层（`store/actions`）都要用同一份判据——两边各写
 * 一份就会在「零位移」上分叉。
 */
import { figureOriginFor } from '@/lib/figureSnapshot'
import { sourceFrameOverride, sourceFrameValueFor, type PairedFrameAuthority } from '@/lib/chartFrame'
import { exactPanelRender, renderRequestIdentity, useRenderStore } from '@/store/renderStore'
import type { PanelObject, PanelOverride } from '@/types/document'

/** 以显示帧 F 为基准的分数 prop（引擎 `overrides._FRAC_ANCHORED` 加 axes
 * `position`；`size_mm` 是绝对 mm 不随帧换算）。读写两侧共用这一份清单。 */
export const FRAME_FRACTION_PROPS: ReadonlySet<string> = new Set([
  'pos_frac', 'loc_frac', 'size_frac', 'endpoints_frac', 'points_frac', 'position',
])

/**
 * /2 面板的**精确配对帧**；渲染还不是这一版时给 `undefined`。
 *
 * 判据：条目就是 `renderKeyOf(panel)`、真的配了帧、且这次渲染带回了
 * `chartRevision`——三者缺一，S ↔ F 换算就没有唯一答案。
 */
export function exactFrameAuthority(panel: PanelObject): PairedFrameAuthority | undefined {
  if (panel.chartFrame === undefined) return undefined
  const render = exactPanelRender(useRenderStore.getState(), panel)
  const frame = render?.renderFrame
  if (!render || !frame || !render.chartRevision) return undefined
  const identity = renderRequestIdentity(
    panel.overrides,
    panel.chart,
    panel.chartSource,
    figureOriginFor(panel),
    panel.chartFrame.renderProfile,
  )
  return { inputIdentity: identity, renderRevision: render.chartRevision, frame }
}

/**
 * 拖动基准的**读出侧**（`chartFrameWrites` 的反向）：文档里存的 S 值换成显示帧 F，
 * 与手势量出来的框 / 位移同一坐标系。缺精确配对帧时原样返回——写回侧会拒绝整批
 * 并给可见提示，绝不把两个坐标系混着算。
 */
export function chartFrameBaseline(panel: PanelObject, prop: string, value: unknown): unknown {
  if (panel.chartFrame === undefined || !FRAME_FRACTION_PROPS.has(prop)) return value
  const authority = exactFrameAuthority(panel)
  return authority === undefined ? value : sourceFrameValueFor(prop, value, authority, authority.inputIdentity)
}

/** 单条 F 值 → 落盘 S 值（补正这类「补进同一条历史」的写入走它；null = 缺配对帧）。 */
export function chartFrameWrite(panel: PanelObject, prop: string, value: unknown): unknown | null {
  if (panel.chartFrame === undefined || !FRAME_FRACTION_PROPS.has(prop)) return value
  const authority = exactFrameAuthority(panel)
  if (authority === undefined) return null
  return sourceFrameOverride({ gid: '', prop, value } as PanelOverride, authority, authority.inputIdentity).value
}
