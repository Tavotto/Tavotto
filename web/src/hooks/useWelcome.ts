import { useEffect, useMemo, useState } from 'react'
import { welcomeItems, type WelcomeItem } from '@/lib/welcomeItems'
import { useAssetStore } from '@/store/assetStore'
import { useBatchPrepareStore } from '@/store/batchPrepareStore'
import { useDocumentStore } from '@/store/documentStore'
import { useProjectScanStore } from '@/store/projectScanStore'
import { useProjectStore } from '@/store/projectStore'
import { useWorkspaceStore } from '@/store/workspaceStore'

/** 欢迎状态要列出的全部图（`lib/welcomeItems`：已有的图 ∪ 尚未生成的脚本） */
export function useWelcomeItems(): WelcomeItem[] {
  const panels = useAssetStore((s) => s.panels)
  const viewScope = useAssetStore((s) => s.viewScope)
  const scan = useProjectScanStore((s) => s.scan)
  return useMemo(() => welcomeItems(panels, viewScope, scan), [panels, viewScope, scan])
}

/** 扫描迟迟没有结论（读不到 / 一直在跑）时，最多让欢迎状态等这么久；之后按手头有的清单说 */
export const WELCOME_SCAN_GRACE_MS = 6000

/**
 * 欢迎状态要不要等一等：清单的后半（尚未生成的脚本）来自项目扫描，扫描没出结论就先摆「3 张图」再跳成「9 张图」，
 * 标题数字会闪、点得快的人只加了一半。所以项目开着（非教程）时，扫描还没回来 / 还在跑就先不摆（画布先空着），
 * 回来了、失败了或等够了 `WELCOME_SCAN_GRACE_MS` 才摆。
 */
function useScanSettled(): boolean {
  const scan = useProjectScanStore((s) => s.scan)
  const failed = useProjectScanStore((s) => s.error !== null)
  const expects = useProjectStore((s) => s.project?.open === true && s.project.tutorial !== true)
  const waiting = expects && !failed && (scan === null || scan.state === 'running')
  const [graceOver, setGraceOver] = useState(false)
  useEffect(() => {
    if (!waiting) return
    const t = setTimeout(() => setGraceOver(true), WELCOME_SCAN_GRACE_MS)
    return () => clearTimeout(t)
  }, [waiting])
  return !waiting || graceOver
}

/**
 * 欢迎状态此刻是否在空画布中央可见——画布提示与右下角「准备」卡共用这一处判据（卡片在它可见时不自动弹出）。
 * `decided` = 判得出来了：素材清单已回来、扫描有了结论、上次排版的恢复已落定；没落定之前不下结论（否则恢复中的空画布会误吞自动弹出，
 * 或恢复出对象后欢迎状态根本没出现过）。`held` = 画布空着、但还在等扫描：画布中央先什么都不摆。
 */
export function useWelcomeState(): { visible: boolean; decided: boolean; held: boolean } {
  const items = useWelcomeItems()
  const loaded = useAssetStore((s) => s.loaded)
  const empty = useDocumentStore((s) => s.doc.objects.length === 0)
  const heldWindow = useDocumentStore((s) => s.windowHold !== null)
  const restore = useDocumentStore((s) => s.restoreGate.state)
  const fastEdit = useWorkspaceStore((s) => s.mode === 'fast_edit')
  const batching = useBatchPrepareStore((s) => s.active)
  const settled = useScanSettled()
  const decided = loaded && settled && restore !== 'restoring'
  const visible = decided && restore === 'ready' && empty && !heldWindow && !fastEdit && !batching && items.length > 0
  return { visible, decided, held: loaded && !settled }
}
