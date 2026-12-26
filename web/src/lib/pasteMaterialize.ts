import { remapGroupPath, setGroupPath } from '@/lib/groupTree'
import { announceAutoFit, applyMoves, planFigureAdd, type AutoFitPlan } from '@/lib/figureAutoFit'
import { msg, type UiMessage } from '@/i18n'
import { newId } from '@/lib/id'
import { markPageView } from '@/lib/figuresOf'
import { migrateFigureFrames } from '@/lib/figureFrameMigration'
import { clearAdoption } from '@/lib/artifactValidation'
import { remapAnchors } from '@/lib/anchorFollow'
import { remapLineIds } from '@/lib/pathText'
import { CLIPBOARD_FORMAT } from '@/lib/brand'
import { DUPLICATE_OFFSET_MM } from '@/lib/units'
import { modKey } from '@/lib/utils'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import type { CanvasObject, LayoutGroup, PanelObject } from '@/types/document'

/**
 * 剪贴板负载的「落盘」一半：把负载里的对象克隆进当前画布（`materializePaste`）与「把别的画布上的图带着改动加进来」
 * （`copyFigureToActiveCanvas`）。
 *
 * 为什么单独一个模块：`store/workspace` 要调克隆，而 `lib/clipboard` 经 `svgImportActions` / `canvasFileIntake`
 * 绕回 `store/workspace`——克隆放在 clipboard 里会让 workspace 一引入就成环。这里**只依赖 store / 纯 lib**，
 * 不 import `lib/clipboard`；剪贴板的读写与事件仍在 `lib/clipboard`，它再导出这里的东西，调用方不用改。
 */

const MAGIC = CLIPBOARD_FORMAT

/** 剪贴板的历史标签与提示都在 workspace 命名空间 */
const hist = (key: string, values?: Record<string, unknown>): UiMessage =>
  msg(`history.${key}`, values, 'workspace')
const note = (key: string, values?: Record<string, unknown>): UiMessage =>
  msg(`status.${key}`, values, 'workspace')

export interface ClipPayload {
  magic: string
  sourceDocId: string
  /** 复制发生时的画布；旧负载无此字段（单画布时代 doc 即 canvas） */
  sourceCanvasId?: string
  /** 数组序 = 原文档 z 序（底 → 顶） */
  objects: CanvasObject[]
  /** 完整包含在选区里的布局组约束 */
  layoutGroups: LayoutGroup[]
  /**
   * 图内编辑里复制的、**第一期能复制成图内副本**的元素（ADR 0207）：与 `objects` 里换算好的标注是**同一批东西的两种落法**——
   * 粘在同一份排版、同一张图的图内编辑里按它建图内副本，落在别处照旧用 `objects` 落成标注。旧负载 / 画布对象负载没有它。
   * 只记 gid：落点与文字在粘贴那一刻按当时的权威 manifest 现算（复制之后源可能被挪过、改过字）。
   */
  elements?: ClipElements
}

export interface ClipElements {
  /** 复制发生时的文档（`documentStore.documentId`）：只有同一份文档里的粘贴才建副本 */
  docId: string
  /** 复制发生时在图内编辑的那张图（面板 id） */
  panelId: string
  items: { gid: string }[]
}

export interface MissingAsset {
  fileId: string
  name: string
  /** 引用它的剪贴板面板数量 */
  count: number
  /** 这次检视确需重链接的面板；同 fileId 的自包含图表不在其中。 */
  panelIds?: string[]
  /** 用户选择：重新链接到哪个现有素材；undefined = 跳过 */
  relinkTo?: string
}

/**
 * 「把已经在别的画布上的那张图加到当前画布」（`workspace.addFigureToLayout` / 拖放）用的落法：
 * 克隆仍是下面这同一条路（新 id、overrides / 裁剪等改动原样带过来），只有三处不同——
 * 落点按「新加的图」算（`placePanelInPage`：缩进页面、避开已有对象，给了 `at` 就落在那一点），
 * 不是粘贴的「保持原坐标 / +4 mm 错开」；去掉来源画布上的组与隐藏记号（组不在这张画布上）；
 * 历史记「添加图」，不说「已粘贴」（说话的是调用方，复用「已加入」）。
 */
export interface PlaceAsNewFigure {
  at?: { x: number; y: number }
  /** false = 不重排已有的图（批量添加：重排会打乱本批的格子） */
  allowRetile?: boolean
  /** 见 `AddPanelOpts.page` */
  page?: boolean
}

/**
 * 把别的画布上的一张图作为「新加的图」复制到**当前**画布（带着那边的 overrides / 裁剪等改动，新 id；来源画布不动）。
 * 复用粘贴的克隆路径（`materializePaste` 的 `placeAsNew`），不另写第二条克隆；一条历史，一步撤销拿掉它。
 */
export function copyFigureToActiveCanvas(
  panel: PanelObject,
  sourceCanvasId: string,
  at?: { x: number; y: number },
  opts?: { allowRetile?: boolean; page?: boolean },
): PanelObject | null {
  return materializePaste(
    {
      magic: MAGIC,
      sourceDocId: useDocumentStore.getState().documentId,
      sourceCanvasId,
      objects: [panel],
      layoutGroups: [],
    },
    [],
    { at, allowRetile: opts?.allowRetile, page: opts?.page },
  )
}

/** 真正落盘：一条历史记录。resolved 为缺失素材的处置结果。`placeAsNew` 见 `PlaceAsNewFigure`。 */
export function materializePaste(
  payload: ClipPayload,
  resolved: MissingAsset[],
  placeAsNew?: PlaceAsNewFigure,
): PanelObject | null {
  const { doc, documentId, activeCanvasId, commit } = useDocumentStore.getState()
  const assets = useAssetStore.getState().byId
  // 「原位 +4mm 错开」只对**同一张画布**成立；跨画布粘贴保持原坐标。
  // 旧负载没有 sourceCanvasId（单画布时代），同文档即同画布。
  const sameDoc =
    payload.sourceDocId === documentId &&
    (payload.sourceCanvasId == null || payload.sourceCanvasId === activeCanvasId)
  const relink = new Map(resolved.map((m) => [m.fileId, m.relinkTo]))

  const idMap = new Map<string, string>()
  const groupMap = new Map<string, string>()
  const clones: CanvasObject[] = []
  let plan: AutoFitPlan | null = null
  let skipped = 0

  // 负载可能出自升级前的标签页 / 版本（面板没有 `figureFrame` 记号）：与读档同一道迁移（ADR 0098
  // §三），否则它先按新图幅出图、存盘重开时才补上 figsize 那条——版面在重开时变样
  for (const src of migrateFigureFrames(payload.objects)) {
    if (src.type === 'panel') {
      const missing = relink.has(src.fileId) ? relink.get(src.fileId) : undefined
      if (relink.has(src.fileId) && !missing) {
        skipped += 1
        continue // 用户选择跳过：不生成空面板
      }
    }
    const copy = structuredClone(src)
    const nid = newId(src.type[0])
    idMap.set(src.id, nid)
    copy.id = nid
    remapGroupPath(copy, (g) => {
      const next = groupMap.get(g) ?? newId('g')
      groupMap.set(g, next)
      return next
    })
    if (copy.type === 'panel') {
      const target = relink.get(copy.fileId)
      if (target) {
        const info = assets[target]
        if (info) {
          clearAdoption(copy)
          delete copy.figureOrigin
          delete copy.figureSnapshot
          copy.fileId = info.id
          copy.fileKind = info.kind
          copy.nativeW = info.native_w_mm
          copy.nativeH = info.native_h_mm
          copy.pxW = info.px_w
          copy.pxH = info.px_h
          delete copy.rasterKind // 换了链接的图，用户的图类确认不再适用（ADR 0227）
          copy.script = info.script ?? null
          copy.cost = info.cost
          copy.name = info.name
          // overrides 绑定在原脚本元素上，跨素材不可靠 → 换链接即清空
          copy.overrides = info.baked_overrides ? structuredClone(info.baked_overrides) : []
          delete copy.sourceOverrides
        }
      }
    }
    if (placeAsNew && copy.type === 'panel') {
      // 与「＋」同一套摆放 / 自动缩放（`planFigureAdd`）：不压已有的图，必要时缩新图、或把画布上的图重排（同一条历史）
      plan = planFigureAdd({ nativeW: copy.w, nativeH: copy.h, page: doc.page, objects: doc.objects, at: placeAsNew.at, allowRetile: placeAsNew.allowRetile })
      Object.assign(copy, plan.box)
      setGroupPath(copy, [])
      delete copy.hidden
    } else if (sameDoc) {
      copy.x += DUPLICATE_OFFSET_MM
      copy.y += DUPLICATE_OFFSET_MM
    } else {
      // 跨文档：保持原坐标，越界的钳回页面内
      copy.x = Math.min(Math.max(copy.x, -copy.w * 0.9), doc.page.w - copy.w * 0.1)
      copy.y = Math.min(Math.max(copy.y, -copy.h * 0.9), doc.page.h - copy.h * 0.1)
    }
    clones.push(copy)
  }
  remapLineIds(clones, idMap)
  remapAnchors(clones, idMap, groupMap)

  if (!clones.length) {
    useUiStore.getState().setStatus(note('pasteNothing'), 'error')
    return null
  }

  const carriedGroups = payload.layoutGroups
    .filter((g) => groupMap.has(g.id))
    .map((g) => ({
      ...structuredClone(g),
      id: groupMap.get(g.id)!,
      order: g.order.map((oid) => idMap.get(oid)).filter((x): x is string => !!x),
    }))

  const added = placeAsNew ? (clones[0] as PanelObject) : null
  const statusBefore = useUiStore.getState().status
  commit(added ? hist('addPanel', { name: added.name ?? added.fileId }) : hist('pasteObjects', { count: clones.length }), (d) => {
    if (placeAsNew) markPageView(d, placeAsNew.page)
    if (plan) applyMoves(d.objects, plan.moves)
    d.objects.push(...clones)
    if (carriedGroups.length) {
      d.layoutGroups = [...(d.layoutGroups ?? []), ...carriedGroups]
    }
  })
  // 在图内编辑里粘贴：新对象成了选区，回到画布层工作（与点中别的对象同一件事，`ObjectView.onPointerDown`）——
  // 编辑态不退的话属性页仍指着图内元素，看不到刚粘出来的标注
  if (useUiStore.getState().elementPanelId) useUiStore.getState().setElementPanel(null)
  useSelectionStore.getState().set(clones.map((o) => o.id))
  if (added) {
    if (plan) announceAutoFit(plan, added.id, statusBefore, added.nativeW)
    return added // 没缩放时说话的是调用方（复用「已加入」）
  }
  useUiStore
    .getState()
    .setStatus(
      skipped
        ? note('pastedWithSkips', { count: clones.length, skipped, undo: modKey('Z') })
        : note('pasted', { count: clones.length, undo: modKey('Z') }),
      // 全部贴上是成功（✓）；有跳过的是部分结果，只陈述（ⓘ）
      skipped ? 'info' : 'done',
    )
  return null
}

