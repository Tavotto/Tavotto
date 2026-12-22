import { usePreviewOwner } from './usePreviewOwner'
import { useStoredPreview, type StoredPreview } from './useStoredPreview'
import type { PreviewOwner } from '@/lib/previewOwner'
import type { FigureSnapshot } from '@/types/document'

/**
 * runtime 面板「还没有引擎图」时挂的预览：**按面板此刻的 overrides** 取（QA-WIN-21）。
 *
 * 老写法是 `<img src=/api/runtime/preview?id=…>`，后端回的是「最近一次渲染」。撤销回一个
 * 前端已经画过的变体时不会再发渲染请求（`useEngineSync` 见 `lastPatches === want` 就跳过），
 * 「最近一次」于是停在撤销前的状态上：重开文档的冷画布 / 导出预览显示撤销前的图，而文件里存的
 * 和导出的都是撤销后的。显示缓存必须按状态内容寻址——这里把 overrides 交给后端，命中才是
 * 「这个状态的图」，没命中 `exact === false`，调用方必须标「近似预览」。
 *
 * 取到之前 `url` 为 null（不借用另一个状态的图；调用方显示占位）。`nonce` 是重跑后的预览换代计数。
 * 失败（非 404）也回 `url: null` 且 `failed: true`，调用方可退回 GET 版（仍标近似）。
 */
export type RuntimePreview = StoredPreview

export function useRuntimePreview(
  fileId: string,
  overrides: readonly unknown[],
  enabled: boolean,
  nonce = 0,
  snapshot?: FigureSnapshot,
  captured?: PreviewOwner,
): RuntimePreview {
  const current = usePreviewOwner()
  return useStoredPreview(captured ?? current, enabled, fileId, overrides, snapshot, nonce)
}
