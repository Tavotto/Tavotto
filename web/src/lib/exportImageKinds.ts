/**
 * 这次导出里实际包含的图类（ADR 0227 §六）：导出分辨率**初值**按它取期刊门槛，只是初值，不是判据。
 *
 * 保守地「已定」才算：
 * - 位图素材面板：只认用户确认过的 `rasterKind`；只是自动识别的算未定；
 * - 脚本图 / PDF / SVG 面板：这一版的 manifest 精确（`exactPanelRender`）且里面**没有 `image` 元素** → 线条图；
 *   有 `image` 元素（imshow 热图不是照片）或 manifest 缺席 / 过期都算未定；
 * - 隐藏的面板不导出，不算；文字、形状、箭头不是面板，不算。
 *
 * 任何一张未定、或一张面板都没有（空集）→ `null`，调用方照旧走「期刊最高一档」。
 */
import type { RasterKind } from './rasterKind'
import { isRasterKind } from './rasterKind'
import { exactPanelRender, type RenderState } from '@/store/renderStore'
import type { CanvasObject } from '@/types/document'

export function exportImageKinds(
  objects: readonly CanvasObject[],
  render: Pick<RenderState, 'byKey'>,
): Set<RasterKind> | null {
  const kinds = new Set<RasterKind>()
  for (const o of objects) {
    if (o.type !== 'panel' || o.hidden) continue
    if (o.fileKind === 'raster') {
      if (!isRasterKind(o.rasterKind)) return null
      kinds.add(o.rasterKind)
      continue
    }
    const manifest = exactPanelRender(render, o)?.manifest
    if (!manifest || (manifest.elements ?? []).some((el) => el.role === 'image')) return null
    kinds.add('line_art')
  }
  return kinds.size ? kinds : null
}
