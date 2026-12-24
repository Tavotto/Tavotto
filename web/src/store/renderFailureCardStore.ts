import { create } from 'zustand'
import { useDocumentStore } from '@/store/documentStore'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { collectFailureGroups, type FailureGroup } from '@/lib/renderFailureCard'

/**
 * 右下角图渲染失败卡（`components/RenderFailureCard`）的本地状态。**只有三样**：
 *
 *  - `dismissed`：用户关掉的失败——原因组 key → 关掉那一刻该组最新一次失败的发生序号（`PanelRender.failSeq`）。
 *    之后同一次失败不重弹；重新触发同样的失败（序号变大）才再弹。成功后条目不再是 error，组本身消失，
 *    记着的序号留着无害（下一次失败的序号一定更大）。
 *  - `dialogGroup`：「准备环境」对话框此刻为哪一组开着（单包修复的一键修复入口，见 `RepairEnvironmentDialog`）。
 *  - `mounted`：这个应用里装没装这张卡。浏览器试用版与 MCP 内嵌画布复用同一个属性栏、同样会攒出失败组，却没有这张卡——
 *    属性栏据此决定要不要自己把失败说出来，不能只看「有没有失败组」。
 *
 * 失败本身不存这里：卡是渲染态与文档的一份投影（`lib/renderFailureCard`），所以图渲染成功 / 被删 / 切项目时
 * 卡自己没了，没有第二份账要同步。**项目代际**：`clear()` 由 `resetForNewProject` 调（换项目丢掉关闭记录，
 * A 项目关掉的失败不压住 B 项目的）。
 */
interface RenderFailureCardState {
  /** 此刻画布上所有失败的原因组（含已被关掉的），最新的在前；由下面的订阅从渲染态与文档推出，不手写 */
  groups: readonly FailureGroup[]
  dismissed: Readonly<Record<string, number>>
  dialogGroup: string | null
  mounted: boolean
  dismiss: (group: FailureGroup) => void
  openDialog: (groupKey: string) => void
  closeDialog: () => void
  clear: () => void
}

export const useRenderFailureCardStore = create<RenderFailureCardState>((set) => ({
  groups: [],
  dismissed: {},
  dialogGroup: null,
  mounted: false,
  dismiss: (group) => set((s) => ({ dismissed: { ...s.dismissed, [group.key]: group.seq } })),
  openDialog: (groupKey) => set({ dialogGroup: groupKey }),
  closeDialog: () => set({ dialogGroup: null }),
  clear: () => set({ dismissed: {}, dialogGroup: null }),
}))

/** 此刻画布上所有失败的原因组（含已被关掉的），最新的在前 */
export function currentFailureGroups(): FailureGroup[] {
  const doc = useDocumentStore.getState()
  const byKey = useRenderStore.getState().byKey
  return collectFailureGroups(
    doc.canvases.map((c) => ({
      id: c.id,
      // 激活画布的内容以 `doc` 为准，`canvases[]` 里那份是最后同步的快照
      objects: c.id === doc.activeCanvasId ? doc.doc.objects : c.objects,
    })),
    (panel) => byKey[renderKeyOf(panel)],
  )
}

/** 没被关掉的组：关掉之后又有更新的失败（序号更大）才算回来 */
export function visibleFailureGroups(
  groups: readonly FailureGroup[],
  dismissed: Readonly<Record<string, number>>,
): FailureGroup[] {
  return groups.filter((g) => dismissed[g.key] === undefined || g.seq > dismissed[g.key])
}

const signatureOf = (groups: readonly FailureGroup[]): string =>
  JSON.stringify(groups.map((g) => [g.key, g.seq, g.count, g.lead.panel.id, g.error]))

/** 从渲染态与文档重推 `groups`；没有变化就一个 set 都不发（渲染态每次落地都会来问一次，别让订阅者白白重绘） */
function refreshGroups(): void {
  const cur = useRenderFailureCardStore.getState().groups
  // 绝大多数时候渲染态里没有任何失败：这时不必为每个面板算一遍渲染键
  if (cur.length === 0 && !Object.values(useRenderStore.getState().byKey).some((r) => r.status === 'error')) return
  const next = currentFailureGroups()
  if (signatureOf(next) === signatureOf(cur)) return
  useRenderFailureCardStore.setState({ groups: next })
}

useRenderStore.subscribe((s, prev) => {
  if (s.byKey !== prev.byKey) refreshGroups()
})
useDocumentStore.subscribe((s, prev) => {
  if (s.doc !== prev.doc || s.canvases !== prev.canvases || s.activeCanvasId !== prev.activeCanvasId) refreshGroups()
})
