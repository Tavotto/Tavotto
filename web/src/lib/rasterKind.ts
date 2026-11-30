/**
 * 位图面板上「用户确认的图类」（ADR 0227 第 3 期）。
 *
 * 取值只从 `checkCatalog.VALUE_SETS.image_kind` 来，不另写一份。`PanelObject.rasterKind`
 * 缺席 = 「自动」（用后端 `raster_kind` 的识别结果，只当提示）；这一期没有任何判据读它。
 */
import type { CanvasObject, PanelObject } from '@/types/document'
import { VALUE_SETS } from '@/lib/checkCatalog'

export type RasterKind = (typeof VALUE_SETS.image_kind)[number]

/** 菜单里的顺序：照片、线条图、组合图 */
export const RASTER_KINDS: readonly RasterKind[] = VALUE_SETS.image_kind

export const isRasterKind = (v: unknown): v is RasterKind =>
  typeof v === 'string' && (RASTER_KINDS as readonly string[]).includes(v)

/**
 * 读档时把不认识的 `rasterKind` 丢掉（不补默认值）。纯函数：没有要改的返回原数组（引用不变）。
 */
export function sanitizeRasterKinds(objects: CanvasObject[]): CanvasObject[] {
  let changed = false
  const out = objects.map((o) => {
    if (o.type !== 'panel' || !('rasterKind' in o) || isRasterKind(o.rasterKind)) return o
    changed = true
    const { rasterKind: _drop, ...rest } = o as PanelObject
    return rest as PanelObject
  })
  return changed ? out : objects
}
