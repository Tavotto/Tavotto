import { useDocumentStore, writesBlocked, type CanvasSession } from './documentStore'
import { useSelectionStore } from './selectionStore'
import { type FitFrame, useViewportStore } from './viewportStore'
import { appliedUiScale } from '@/lib/uiScale'
import { fitStageNow } from '@/store/zoomToSelection'
import { finishActiveGesture } from './gestureCoordinator'
import { takeProjectCheckpoint, captureMoment } from '@/lib/timelineCheckpoint'
import { currentTimelineCtx } from '@/lib/timelineContext'
import { askConfirm, useUiStore } from './uiStore'
import { formatTime } from '@/i18n/format'
import { msg, t as translate } from '@/i18n'
import { useTimelineStore } from './timelineStore'
import { canvasToDoc, docToCanvas } from '@/types/document'

/**
 * 每画布的 UI 会话：selection / 视口 / 图内编辑上下文 / 左右栏。
 * undo/redo 由 documentStore.canvasSessions 随数据层换入换出；
 * 这里只管 UI 层，进程内存即可（刷新后回到「fit + 无选择」是合理默认）。
 */
interface UiSession {
  selection: string[]
  zoom: number
  panX: number
  panY: number
  /**
   * 离开时是否在适应模式（`viewportStore.fitted`）。是 → 回来时按**此刻**的舞台
   * 尺寸重新适配（模式的含义就是「视口显示的是适配落点」，中间舞台变过尺寸也对）；
   * 否 → 原样落回 zoom / pan，视口是用户的。
   */
  fitted: boolean
  /**
   * 适应模式取景的是一块非页面矩形（加了伸出页面的图之后取景「页面 ∪ 图」）时记下它，
   * 回来按它重新适配、之后舞台尺寸变化也按它算；取景页面时为 null，回来按此刻的页面算
   * （#706 评审 P2）。
   */
  fitFrame: FitFrame | null
  elementPanelId: string | null
  selectedGids: string[]
  leftOpen: boolean
  rightOpen: boolean
}

const sessions = new Map<string, UiSession>()

function capture(canvasId: string): void {
  const ui = useUiStore.getState()
  const vp = useViewportStore.getState()
  const k = appliedUiScale()
  sessions.set(canvasId, {
    selection: useSelectionStore.getState().ids,
    // 按屏幕上的大小记：离开期间换过界面大小，回来时图仍是原来那么大
    zoom: vp.zoom * k,
    panX: vp.panX * k,
    panY: vp.panY * k,
    fitted: vp.fitted,
    fitFrame: vp.fitFrame(),
    elementPanelId: ui.elementPanelId,
    selectedGids: ui.selectedGids,
    leftOpen: ui.leftOpen,
    rightOpen: ui.rightOpen,
  })
}

function restore(canvasId: string): void {
  const doc = useDocumentStore.getState().doc
  const ui = useUiStore.getState()
  const saved = sessions.get(canvasId)
  // 无论有无会话，先退出跨画布不成立的编辑态
  ui.setEditingText(null)
  ui.setCropTarget(null)
  if (!saved) {
    useSelectionStore.getState().clear()
    ui.setElementPanel(null)
    fitStageNow()
    return
  }
  const alive = new Set(doc.objects.map((o) => o.id))
  useSelectionStore.getState().set(saved.selection.filter((id) => alive.has(id)))
  ui.setElementPanel(saved.elementPanelId && alive.has(saved.elementPanelId)
    ? saved.elementPanelId
    : null)
  if (saved.elementPanelId && alive.has(saved.elementPanelId)) {
    useUiStore.setState({ selectedGids: saved.selectedGids })
  }
  // 适应模式是每张画布各自的：直写 zoom / pan 会把上一张画布的 `fitted` / `lastFit`
  // 原样留下，下一次侧栏开合就按别的画布的取景框把还原出来的视口重算掉
  const vp = useViewportStore.getState()
  if (saved.fitted && saved.fitFrame) vp.fitRect(saved.fitFrame, saved.fitFrame.padding)
  else if (saved.fitted) fitStageNow()
  else {
    const k = appliedUiScale()
    vp.setView({ zoom: saved.zoom / k, panX: saved.panX / k, panY: saved.panY / k })
  }
  useUiStore.setState({ leftOpen: saved.leftOpen, rightOpen: saved.rightOpen })
}

/**
 * 切换（或打开）画布的唯一 UI 入口：捕捉当前会话 → 切数据层 → 恢复目标会话。
 * open=true 时保证目标出现在标签行。
 */
export function activateCanvas(id: string, opts?: { open?: boolean }): void {
  const store = useDocumentStore.getState()
  if (id === store.activeCanvasId) {
    if (opts?.open) store.openCanvasTab(id)
    return
  }
  if (!store.canvases.some((c) => c.id === id)) return
  // 画到一半的钢笔草稿等进行中的手势先在原画布落定，免得落进切过去的那张
  finishActiveGesture()
  capture(store.activeCanvasId)
  if (opts?.open) store.openCanvasTab(id)
  else store.switchCanvas(id)
  restore(id)
}

/** 新建画布并切换过去（旧画布会话先捕捉） */
export function createCanvasAndActivate(name?: string): string {
  finishActiveGesture()
  const store = useDocumentStore.getState()
  capture(store.activeCanvasId)
  const id = store.addCanvas(name) // addCanvas 内部完成数据层切换
  restore(id)
  return id
}

/** 正在「先存节点、再删」的画布 id：等待期间同一张不许重复发起（删除按钮 / 右键菜单 / 快速连点） */
const pendingDeletes = new Set<string>()

/** 这张画布此刻的内容引用：激活画布看活文档，其余看 `canvases` 里那一条 */
function canvasContentRef(id: string): unknown {
  const s = useDocumentStore.getState()
  return id === s.activeCanvasId ? s.doc : s.canvases.find((c) => c.id === id)
}

/** 先存下要删的那张画布所在的整份项目（关键时刻 `before_delete_canvas`）。真存下（含服务端判重）才算数。 */
async function saveBeforeDelete(id: string): Promise<boolean> {
  const ctx = currentTimelineCtx()
  // 内容在等待期间又变了（用户在删除确认之后还在改这张画布）就重存，直到存下的就是删掉的：最多三轮
  for (let round = 0; round < 3; round++) {
    const ref = canvasContentRef(id)
    const s = useDocumentStore.getState()
    const target = s.canvases.find((c) => c.id === id)
    if (!ref || !target) return false
    const project = s.buildProject()
    // 节点记**被删的那张**画布的身份：时间线按画布分组、预览也画它；正文是整份项目（含其余画布）
    // 缩略图画的也是它：非激活画布按它自己的数据换算成文档再取图源
    const snapshot = captureMoment(id === s.activeCanvasId ? s.doc : canvasToDoc(target))
    snapshot.identity.canvasId = id
    snapshot.identity.canvasName = id === s.activeCanvasId ? s.doc.name : target.name
    try {
      const res = await takeProjectCheckpoint(
        {
          auto: true,
          moment: 'before_delete_canvas',
          name: translate('versions.beforeDeleteCanvas', { ns: 'dialogs', time: formatTime(Date.now()) }),
          programName: true,
          allowEmpty: true,
        },
        project,
        snapshot,
      )
      if (!res?.version) return false
    } catch {
      return false
    }
    if (currentTimelineCtx() !== ctx) return false // 等待期间换了项目 / 排版：那份节点说的不是现在这份
    // 先收掉开着的连续编辑再比：画布文字正在打的字只在输入框里，不收的话看着「没变」，删之前那次收尾才写进来，节点里就没有它
    finishActiveGesture()
    if (canvasContentRef(id) === ref) return true
  }
  return false
}

/**
 * 删除画布（数据层守卫最后一张）；删的是激活画布时恢复邻居会话。
 *
 * **先存、后删**：用户确认之后、真正删之前，把含这张画布的整份项目存成一个关键时刻节点
 * （`before_delete_canvas`），节点落定才删——新建不久的画布不必等自动节点的 15 秒停顿，
 * 删错了也能从版本时间线找回。存不下来（磁盘满、没有可写的时间线……）时不静默删，也不让人删不掉：
 * 再问一次「仍要删除吗」，用户明确点头才删。等待期间同一张画布不重复发起，
 * 且按 id 删：等待时用户切了画布、换了项目，都不会删到别的。
 */
export async function deleteCanvasWithSession(id: string): Promise<boolean> {
  if (pendingDeletes.has(id) || writesBlocked()) return false
  pendingDeletes.add(id)
  try {
    finishActiveGesture()
    const before = useDocumentStore.getState()
    const target = before.canvases.find((c) => c.id === id)
    if (!target || before.canvases.length <= 1) return false
    const ctx = currentTimelineCtx()
    if (!(await saveBeforeDelete(id))) {
      // 换了项目 / 排版：这次删除属于旧的那份，不继续
      if (currentTimelineCtx() !== ctx) return false
      const name = id === before.activeCanvasId ? before.doc.name : target.name
      const goOn = await askConfirm({
        title: msg('canvasList.deleteUnsavedTitle', { name }, 'workspace'),
        body: msg('canvasList.deleteUnsavedBody', undefined, 'workspace'),
        confirmLabel: msg('canvasList.deleteConfirm', undefined, 'workspace'),
        danger: true,
      })
      if (!goOn || currentTimelineCtx() !== ctx) return false
    }
    finishActiveGesture()
    const store = useDocumentStore.getState()
    const wasActive = id === store.activeCanvasId
    // 撤销要放回的内容：激活画布的最新内容在 doc 里（canvases 里那份是切走时才同步的）
    const index = store.canvases.findIndex((c) => c.id === id)
    const gone = wasActive ? docToCanvas(store.doc, id) : store.canvases[index]
    const goneSession: CanvasSession | undefined = wasActive
      ? { past: store.past, future: store.future }
      : store.canvasSessions[id]
    const loadSeq = store.loadSeq
    const documentId = store.documentId
    const ok = store.deleteCanvas(id)
    if (ok) {
      // 撤销只在「还是同一个项目 / 排版」时有效；换了项目（`loadSeq` / 排版 id 变）就什么都不做
      const undo = () => {
        const s = useDocumentStore.getState()
        if (s.loadSeq !== loadSeq || s.documentId !== documentId || ctx !== currentTimelineCtx()) return
        s.restoreCanvas(gone, index, goneSession)
      }
      useUiStore.getState().setStatus(msg('canvasList.deleted', { name: gone.name }, 'workspace'), 'info', {
        action: { label: msg('canvasList.undo', undefined, 'workspace'), run: undo },
      })
      // 「删除前」节点记的是被删的那张画布，它已不在当前画布的视图里：时间线切到「全部画布」才看得见
      useTimelineStore.setState((st) => ({ revealAll: st.revealAll + 1 }))
      sessions.delete(id)
      if (wasActive) restore(useDocumentStore.getState().activeCanvasId)
    }
    return ok
  } finally {
    pendingDeletes.delete(id)
  }
}

/** 画布被删除后丢弃它的会话 */
export function dropCanvasSession(id: string): void {
  sessions.delete(id)
}
