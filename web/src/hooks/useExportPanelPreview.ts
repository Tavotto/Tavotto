import { adoptionGuardOf } from '@/lib/artifactValidation'
import { engineTransport } from '@/lib/engineTransport'
import { canvasSegmentOf } from '@/lib/exportRequest'
import { livePdfFrame } from '@/lib/exportSources'
import { hasFigureSnapshotPreview } from '@/lib/figureSnapshotPreview'
import { getOriginalOutputSpec } from '@/lib/originalSpec'
import type { PreviewOwner } from '@/lib/previewOwner'
import { exactPanelRender, panelRender, previewRenderForProject, useRenderStore } from '@/store/renderStore'
import { panelFullSize, type PanelObject } from '@/types/document'
import { useFigureSnapshotPreview } from './useFigureSnapshotPreview'
import { useRuntimePreview } from './useRuntimePreview'
import { useVariantPng, variantNeedsRender } from './useVariantPng'

/** 只取整张图的 RGBA。裁剪、镜像、旋转、透明度和组蒙版仍由预览外框应用一次。 */
function transparentPanelCanvas(panel: PanelObject, overrides: PanelObject['overrides']) {
  const spec = getOriginalOutputSpec(panel.fileId, panel)
  const page = spec && !spec.fallback ? { w: spec.widthMm, h: spec.heightMm } : panelFullSize(panel)
  return canvasSegmentOf({
    page,
    objects: [{
      ...panel, overrides, x: 0, y: 0, ...page, groupId: undefined,
      crop: undefined, rotation: 0, flipH: false, flipV: false, opacity: 1,
    }],
  })
}

/** 单图、整版和页签共用同一个来源。归档只读快照，历史输入带回执重放，runtime 缓存只收当前修改。 */
export function useExportPanelPreview(
  panel: PanelObject | null,
  owner: PreviewOwner,
  bucket: number,
  rev: number,
  { enabled, runtimeCached, transparent }: { enabled: boolean; runtimeCached: boolean; transparent: boolean },
) {
  const active = owner.still() && enabled && !!panel
  const archived = !!panel && hasFigureSnapshotPreview(panel)
  const historical = useFigureSnapshotPreview(panel ?? undefined, active && archived && !transparent, owner)
  const id = panel?.fileId ?? ''
  const frame = useRenderStore(s => active && panel ? livePdfFrame(panel, s, owner.pj) : null)
  const overrides = frame ? [frame] : panel?.overrides ?? []
  const guard = panel && panel.figureOrigin === undefined ? adoptionGuardOf(panel) : undefined
  // 重新构建脚本可以不改磁盘原件和 overrides。和画布一样，只用自己本轮的 manifest 认图。
  const draw = useRenderStore(s => active && !archived && panel
    ? previewRenderForProject(exactPanelRender(s, panel), owner.pj)?.manifest ?? null : null)
  // 源文件校验已经拒绝该版本时，保留与画布一致的磁盘图。发布仍由导出校验阻止。
  const rejected = useRenderStore(s => !!guard && !!panel && panelRender(s, panel, owner.pj)?.code === 'artifact_source_unavailable')
  const transparentCanvas = transparent && active && panel && !rejected ? transparentPanelCanvas(panel, overrides) : undefined
  const variant = useVariantPng(
    id, overrides, bucket, active && (!archived || transparent) && !rejected, rev,
    guard,
    {
      chart: panel?.chart, chart_source: panel?.chartSource, render_profile: panel?.chartFrame?.renderProfile,
      figure_origin: panel?.figureOrigin, showsRedraw: panel?.showsRedraw, draw, transparentCanvas,
    },
    owner,
  )
  const explicit = archived || panel?.figureOrigin !== undefined || !!panel?.chart || panel?.chartSource !== undefined
  const runtime = !explicit && panel?.fileKind === 'runtime' && !engineTransport()
  const cached = useRuntimePreview(id, overrides, active && runtime && runtimeCached && !transparent, rev, undefined, owner)
  const failed = variant.approximate && !variant.loading
  if (transparentCanvas) return { url: variant.url, allowDisk: false, pending: !variant.url && !failed }
  const needsRender = variantNeedsRender(overrides, guard, panel?.showsRedraw)
  // 在 effect 发请求之前就挡住旧图，不能等 loading 变成 true。
  const allowDisk = !explicit && !runtime && (rejected || (!variant.approximate && !(active && needsRender)))
  // runtime 的精确缓存和实时变体任一成功即可。缓存未命中也不能借用另一版图。
  const url = historical.url ?? variant.url ?? (cached.exact ? cached.url : null)
  const pending = active && !url && !allowDisk && (archived ? historical.loading
    : runtime ? cached.loading || (needsRender && !failed)
    : !failed)
  return { url, allowDisk, pending }
}
