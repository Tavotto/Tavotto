import type { RasterKind } from '@/lib/rasterKind'
import { adoptionGuardOf, adoptionOf, clearAdoption, isAdoptedPanel, SCRIPT_BACKED_SOURCE_POLICY, sourceBackedGuard, verdictFromResponse, verifiedSource, type AdoptionGuard, type SourceBackedFigure, type SourceBackedVerdict, artifactBackgroundOriginal, artifactRequestFields, isUnadoptedPngSource, artifactValidationIssue, ArtifactValidationError, FIGSIZE_SOURCE_POLICY, validationFromSource, beginArtifactEntry, artifactEntryCurrent, artifactEntryPending, cancelArtifactEntry, deferArtifactEntry, refuseArtifactOperation, rememberArtifactEdit } from '@/lib/artifactValidation'
import { isRedrawFrameOverride, manifestLosesGlyphs, pdfFontProblem, pdfRedrawCandidate, REDRAW_FRAME_OVERRIDE, redrawOffered } from '@/lib/scriptedBitmaps'
import { withoutProjectCentering } from '@/lib/projectCenteringMarker'
import { currentProjectId } from '@/lib/session'
import { isCanvasCovered } from '@/store/canvasCover'
import { toCatalog, useProfileStore } from '@/store/profileStore'
import '@/store/figureSnapshotInvalidation'
import { applyRestoredPresentation } from '@/lib/chartPresentation'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { requestRender, type RenderPolicy } from '@/store/renderScheduler'
import { hasCurrentBakedBaseline, isJustBakedBaselineOf } from '@/lib/bakedBaseline'
import { engineTransport } from '@/lib/engineTransport'
import { msg, t, type UiMessage } from '@/i18n'
import { classifyArtifactFailure, classifyArtifactReason, isDefiniteRefusal, sourceBackedEligible, type ArtifactFailure } from '@/lib/artifactReason'
import { registerReconstructionNotifier, registerSourceBackedReviewRunner, runSourceBackedReview, sourceReviewOwner, useSourceBackedReview } from '@/store/sourceBackedReview'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { useScriptInputStore } from '@/store/scriptInputStore'
import { pngAdmitOwner, pngIdentityOf, pngRefusalOf, runPngRebuild, usePngAdmissionMemory } from '@/store/pngAdmissionMemory'
import { ENSURE_TIMEOUT_MS, pdfFontFactsOf, pdfRedrawHeld, pdfRedrawSettled, pdfFactsKey, usePdfFontFacts } from '@/store/pdfFontFacts'
import { watchUnqueuedTrial } from '@/store/previewQueue'
import { rescueFocus } from '@/lib/focusRescue'
import { confirmLoss } from './documentDeparture'
import { beginCloseRedraw, noteAutomaticPdfRedraw } from '@/lib/closeGuard'
import { newId } from '@/lib/id'
import { flipCapture } from '@/lib/motion'
import { emitActivity } from '@/lib/activity'
import { effectiveOverride, effectiveOverrideIndex } from '@/lib/effectiveOverride'
import { followedSource, isEdited, restoredOverrides, setSourceOverrides, sourceOverridesOf, userEditCount } from '@/lib/overrideCounts'
import { current } from 'immer'
import { changeFigureFont, figureFontChoice, figureFontPart } from '@/lib/figureFontChoice'
import { applyAlign, boundsOf, readingOrder, type AlignMode } from '@/lib/geometry'
import { clamp, DUPLICATE_OFFSET_MM } from '@/lib/units'
import { isSubLabel } from '@/lib/stylePresets'
import { panelLabelText, panelLabelWriting } from '@/lib/preflight'
import type { PublicationProfile } from '@/lib/profile'
import { nearAnyPanel, placeSubLabels } from '@/lib/subLabelPlacement'
import { PAGE_MM_MAX, PAGE_MM_MIN } from '@/lib/pageRange'
import { pickJournal } from '@/lib/journalPick'
import { bindingFor, builtinEntryById, resolveStyleSpec, type JournalPrev, type SpecBinding } from '@/lib/specBinding'
import { CHECK_PROFILE_ID } from '@/lib/profile'
import { useJournalCatalogStore } from './journalCatalogStore'
import { applyCanvasVersion } from './canvasVersionRecipe'
import { fitInCell, rectsOverlap, type Cell } from '@/lib/batchGrid'
import { markPageView, singleFigureOf } from '@/lib/figuresOf'
import { announceAutoFit, applyMoves, planFigureAdd, type AutoFitPlan } from '@/lib/figureAutoFit'
import {
  FIGURE_FRAME_VERSION,
  frameSwitchAvailable,
  frameSwitchPatch,
  LEGACY_FRAME_OVERRIDE,
} from '@/lib/figureFrame'
import { modKey } from '@/lib/utils'
import { rememberLayoutRevision } from '@/lib/layoutRevision'
import { captureTelemetry } from '@/lib/telemetry'
import {
  engineInvalidate,
  engineRender,
  fetchLayout,
  enginePreviewPngSnapshot,
  fetchScriptBackedEnabled,
  panelSrc,
  engineErrorMsg,
  EngineError,
  descriptorName,
  type CapturedFigureDescriptor,
  type ManifestElement,
  type PanelInfo,
} from '@/lib/api'
import { detachPlan, legendPlacementPlan, restoreFollowPlan, type LegendPlacement } from '@/lib/legendModel'
import type { SidePlan } from '@/lib/tickSides'
import type { StylePlan, StylePreset, StyleTextEntry } from '@/lib/stylePresets'
import { TEXT_EFFECTS } from '@/lib/textEffects'
import { CANVAS_TEXT_DEFAULT_FAMILY, canvasTextDefaults, writeCanvasText } from '@/lib/typography'
import { pageFitCols, reflowPatches, sizeSignature } from '@/lib/layoutGroups'
import { releaseOwned } from '@/lib/styleOwned'
import {
  switchKindLabel,
  switchObject,
  switchTargets,
  type SwitchKind,
} from '@/lib/shapeSwitch'
import type {
  ArrowObject,
  CanvasObject,
  FigureDocument,
  LayoutGroup,
  PanelObject,
  PanelOverride,
  PathObject,
  ShapeObject,
  TextObject,
} from '@/types/document'
import {
  arrowHeads, emptyProject, isKnownObject, legacyHead, migrateToProject, objectLabel, objectRotation,
  type ArrowHeadType, type PathTextObject, type ProjectDocument,
} from '@/types/document'
import { findDocumentsForProjectFile, bindingForReuse, type ProjectFileBinding } from '@/lib/projectFile'
import { isDocHeldElsewhere } from '@/lib/docPresence'
import { useAssetStore } from './assetStore'
import { vectorPrimaryFor } from '@/lib/figureGroup'
import { useEnvStore } from './envStore'
import {
  activeProjectFile,
  adoptSlotBaseline,
  dropRecentEntry,
  getWindowHold,
  markProjectFileDirty,
  probeExplicitOpen,
  reloadFromDisk,
  saveNowWithResult,
  isProjectConflictActive,
  externalChangeMark,
  externalChangeMergedSince,
  setProjectFile,
  useDocumentStore,
  withProjectCentering,
  writesBlocked,
  type CommitOptions,
  type HistoryEntry,
  type SaveState,
  type SwitchOptions,
} from './documentStore'
import { finishActiveGesture, finishFocusedRichText } from './gestureCoordinator'
import { writeBoundProjectFile } from './projectSave'
import { deferWhileWindowHeld } from './documentRestore'
import { alwaysSavedEnabled } from '@/lib/autosaveProject'
import { captureSaveContext, reportSaveSkipped, stillCurrent, type SaveContext } from './saveContext'
import { AUTOSAVE_FAILURE_OWNER, reloadLatestAction, reportAutosaveFailure, reportProjectRecovery, retrySaveAction } from './saveFailureActions'
import { gestureVersion, pendingElementTap, useInteractionStore } from './interactionStore'
import { aliasClearPlan, sharedOverrideAddresses } from '@/lib/aliasOverrides'
import { seriesRankWrites } from '@/lib/seriesRankWrites'
import { fitContentCrop, isContentFit } from '@/lib/panelEdgeCrop'
import { exactPanelManifest, rejectArtifactRenders, renderEpoch, renderKeyOf, structuralPanelManifest, trackDirectRender, tryPdfRedraw, useRenderStore } from './renderStore'
import { figureOriginFor } from '@/lib/figureSnapshot'
import { canEditPanel } from '@/lib/panelEditability'
import { sourceFrameOverride } from '@/lib/chartFrame'
import { useSelectionStore } from './selectionStore'
import { isolationScope } from './isolationStore'
import { useTransformPrefs } from './transformPrefs'
import { useArrangeStore } from './arrangeStore'
import {
  gatherContiguous,
  gidOfKey,
  groupPathOf,
  isGroupKey,
  orphanMasks,
  GROUP_NAME_MAX_CHARS,
  remapGroupPath,
  setGroupPath,
  unitKeyOf,
  unitMembers,
} from '@/lib/groupTree'
import { askConfirm, isTimelineOpen, useUiStore, type StatusAction, type StatusTone } from './uiStore'
import { feedbackStatusAction, retryOrFeedback, tooNewAction } from './failureExit'
import { useViewportStore } from './viewportStore'
import { alignOneVisual, visualBounds, type Rect } from '@/lib/geometry'
import type { CropRect, DocumentProfile, PanelDataOrigin, PanelRotation } from '@/types/document'
import {
  panelAspectLocked,
  panelContentSize,
  panelRotation,
  rotationSwaps,
} from '@/types/document'
import { contentToPageVec, panelContentTransform } from '@/lib/panelTransform'
import { emitLayoutSaved } from '@/lib/layoutSaved'
import { applyV2, pickV2OnlyJournal, type V2IndexEntry, type V2Patch } from '@/lib/journalV2'
import { useJournalV2Store } from './journalV2Store'
import { useTimelineStore } from './timelineStore'
import { hasPendingStyleWork } from './styleWork'
import { canConvertToPath, toPathObject } from '@/lib/convertToPath'
import { styleFamilyOf } from '@/lib/markStyle'
import { fitStageNow } from '@/store/zoomToSelection'
import { remapAnchors } from '@/lib/anchorFollow'
import { remapLineIds } from '@/lib/pathText'
import {
  carriedStyleOverrides,
  copyPlacementOf,
  COPY_PROP,
  isCopyGid,
  newCopyGid,
} from '@/lib/figureElementCopy'
import { selectCopiesWhenDrawn } from './figureCopySelect'

/** 本文件的历史标签与状态提示都在 workspace 命名空间下 */
const hist = (key: string, values?: Record<string, unknown>): UiMessage =>
  msg(`history.${key}`, values, 'workspace')
const note = (key: string, values?: Record<string, unknown>): UiMessage =>
  msg(`status.${key}`, values, 'workspace')

/**
 * 「移动对象」的历史标签。单数那句不带数量（「移动对象」），**不能交给复数
 * 规则**：中文只有 other 一档，写进 _one 的那句永远选不中，会退化成
 * 「移动 1 个对象」。鼠标拖动（canvas/interactions）与方向键微调共用这一个
 * 出处——两条路径落在历史里的标签必须一模一样。
 */
export const moveLabel = (count: number): UiMessage =>
  count === 1 ? hist('moveObject') : hist('moveObjects', { count })

const doc = () => useDocumentStore.getState().doc
const commit = (label: UiMessage, recipe: (d: FigureDocument) => void, opts?: CommitOptions) =>
  useDocumentStore.getState().commit(label, recipe, opts)
const select = (ids: string[]) => useSelectionStore.getState().set(ids)
/** 语气必填（Codex #821 P1）：可选会让包装层把 undefined 透传下去，静默落回 info */
const status = (message: UiMessage, tone: StatusTone, opts?: { owner?: string; action?: StatusAction; dismissMs?: number; background?: boolean }) =>
  useUiStore.getState().setStatus(message, tone, opts)

/** 失败提示上「再试一次」的次数（按动作 + 对象记）：重放途中又失败时，下一条提示据此换成「发给我们看看」；重放一结束就忘 */
const exitAttempts = new Map<string, number>()

/**
 * 「再试一次」重做同一个原动作：点的时候对象已变（`same()` 不再成立）就只收提示、不重放；
 * 第二次失败（`exitAttempts` 记着这一次是重试）换成「发给我们看看」。
 */
function replayOrFeedback(o: {
  key: string
  owner: string
  label?: UiMessage
  retryable?: boolean
  same: () => boolean
  replay: () => unknown
}): StatusAction | undefined {
  return retryOrFeedback({
    owner: o.owner,
    label: o.label,
    retryable: o.retryable,
    attempt: exitAttempts.get(o.key) ?? 0,
    run: async (next) => {
      if (!o.same()) return
      exitAttempts.set(o.key, next)
      try {
        await o.replay()
      } finally {
        exitAttempts.delete(o.key)
      }
    },
  })
}

/** 失败那一刻的「对象」：同一个项目、同一份排版（身份 + 载入代次 + 画布）、那张图一字未变 */
function sameTarget(panel: PanelObject): () => boolean {
  const s0 = useDocumentStore.getState()
  const pj = currentProjectId()
  const snapshot = JSON.stringify(panel)
  return () => {
    const s = useDocumentStore.getState()
    return currentProjectId() === pj && s.documentId === s0.documentId && s.loadSeq === s0.loadSeq &&
      s.activeCanvasId === s0.activeCanvasId && JSON.stringify(findObject(panel.id)) === snapshot
  }
}

export const findObject = (id: string): CanvasObject | undefined =>
  doc().objects.find((o) => o.id === id)

export const selectedObjects = (): CanvasObject[] => {
  const ids = useSelectionStore.getState().ids
  return doc().objects.filter((o) => ids.includes(o.id))
}

/* ------------------------------- 新增对象 --------------------------------- */

/*
 * `addPanel` / `addRuntimePanel` 只管文档：**不碰视口**。加完之后视口怎么取景看工作区
 * 模式与停放的排版视口，那是 `store/workspace` 的事——界面入口一律走
 * `addPanelToCanvas` / `addRuntimePanelToCanvas`（`addPanelEntry.test.ts` 钉住没有别的
 * 模块直接调这两个 action）。
 */

/**
 * 批量添加（「全部添加到画布」）的落点选项：`cell` = 这张图在本批网格里的格子（`lib/batchGrid`）——等比缩进格子、居中；
 * 格子里已经有用户自己的东西（生成途中用户加了图 / 挪了图）就不压它，退回常规摆放；`select: false` = 加完不选中它。
 * `page`：往页面上摆（`true`，加图入口的缺省）还是打开来改（`false`），见 `lib/figuresOf.markPageView`。
 */
export type AddPanelOpts = { cell?: Cell; select?: boolean; page?: boolean }

/**
 * 先按本批的格子放（批量自己的摆法，不经自动缩放）；格子被占了（用户动过）退回自动缩放的常规摆放。
 * 批量里退回时**不重排**：重排会把本批已放好的格子打乱，只允许缩新图 / 叠放。
 */
function planFor(w: number, h: number, at: { x: number; y: number } | undefined, cell: Cell | undefined): AutoFitPlan {
  if (cell) {
    const fit = fitInCell(w, h, cell)
    const occupied = doc().objects.filter((o) => !o.hidden).map(visualBounds)
    if (!occupied.some((o) => rectsOverlap(fit, o))) return { box: fit, moves: [], how: 'free', minScale: 1 }
  }
  return planFigureAdd({ nativeW: w, nativeH: h, page: doc().page, objects: doc().objects, at, allowRetile: !cell })
}

export function addPanel(info: PanelInfo, atX?: number, atY?: number, opts?: AddPanelOpts) {
  // 装得下按原始尺寸（100%，等效字号即原字号），比页面大就等比缩进页面（`lib/panelPlacement`）
  const at = atX != null && atY != null ? { x: atX, y: atY } : undefined
  const plan = planFor(info.native_w_mm, info.native_h_mm, at, opts?.cell)
  const { imported_chart: imported } = info
  const obj: PanelObject = {
    id: newId('p'),
    type: 'panel',
    fileId: info.id,
    fileKind: info.kind,
    nativeW: info.native_w_mm,
    nativeH: info.native_h_mm,
    pxW: info.px_w,
    pxH: info.px_h,
    script: info.script ?? null,
    cost: info.cost,
    // 继承「写回原始文件」的基线，这样编辑态看到的就是文件当前的样子
    ...(imported ? { chart: structuredClone(imported.chart) } : {}),
    ...(imported?.chart_source ? { chartSource: structuredClone(imported.chart_source) } : {}),
    ...(imported?.origin_source ? { originProject: structuredClone(imported.origin_source) } : {}),
    overrides: structuredClone(imported?.overrides ?? info.baked_overrides ?? []),
    name: info.name,
    figureFrame: FIGURE_FRAME_VERSION,
    ...plan.box,
  }
  const styles = imported?.from_origin ? imported.overrides : imported?.source_overrides
  if (styles) setSourceOverrides(obj, structuredClone(styles))
  const statusBefore = useUiStore.getState().status
  commit(hist('addPanel', { name: info.name }), (d) => {
    markPageView(d, opts?.page)
    applyMoves(d.objects, plan.moves) // 重排与加入同一条历史：一步撤销全部还原
    d.objects.push(obj)
    if (imported) applyRestoredPresentation(d, obj, imported.presentation, imported.computed_frame)
  })
  if (opts?.select !== false) select([obj.id])
  useAssetStore.getState().markUsed(info.id)
  announceAutoFit(plan, obj.id, statusBefore, obj.nativeW)
  return obj
}

/**
 * 把一张试运行捕获的 Figure 作为 RuntimeFigureAsset 面板放上画布
 * （ADR 0013）。fileId 是描述符里的稳定 asset id（不透明标识）；描述块
 * 持久化进文档，重开 / 项目搬移后据此恢复。overrides 从空开始——它没有
 * 「写回基线」可继承（没有原件就没有写回）。
 */
export function addRuntimePanel(desc: CapturedFigureDescriptor, atX?: number, atY?: number, opts?: AddPanelOpts) {
  const [w, h] = desc.size_mm
  const at = atX != null && atY != null ? { x: atX, y: atY } : undefined
  const plan = planFor(w, h, at, opts?.cell)
  const box = plan.box
  const obj: PanelObject = {
    id: newId('p'),
    type: 'panel',
    fileId: desc.asset_id,
    fileKind: 'runtime',
    nativeW: w,
    nativeH: h,
    script: desc.script,
    source: {
      script: desc.script,
      entry: desc.entry,
      stem: desc.stem,
      captureSource: desc.capture_source,
      fingerprint: desc.source_fingerprint,
      sizeMm: [w, h],
      ...(desc.run_config ? { runConfig: desc.run_config } : {}),
    },
    overrides: [],
    name: descriptorName(desc),
    figureFrame: FIGURE_FRAME_VERSION,
    ...box,
  }
  const statusBefore = useUiStore.getState().status
  commit(hist('addPanel', { name: descriptorName(desc) }), (d) => {
    markPageView(d, opts?.page)
    applyMoves(d.objects, plan.moves)
    d.objects.push(obj)
  })
  if (opts?.select !== false) select([obj.id])
  announceAutoFit(plan, obj.id, statusBefore, obj.nativeW)
  return obj
}

export function addText(partial: Partial<TextObject> = {}) {
  const page = doc().page
  const d = canvasTextDefaults()
  const obj: TextObject = {
    id: newId('t'),
    type: 'text',
    text: t('objectType.text'),
    x: page.w / 2 - 20,
    y: page.h / 2 - 4,
    w: 40,
    h: 5,
    // 排版默认值只有 `lib/typography.canvasTextDefaults()` 一处。
    // `fontFamily` 刻意不填：新建的文字「没设过字体」，跟着文档默认族走。
    sizePt: d.sizePt,
    bold: d.weight === 'bold',
    color: d.color,
    align: d.halign,
    ...partial,
  }
  commit(hist('addText'), (d) => {
    d.objects.push(obj)
  })
  select([obj.id])
  return obj
}

export function addArrow(partial: Partial<ArrowObject> = {}) {
  const page = doc().page
  const obj: ArrowObject = {
    id: newId('a'),
    type: 'arrow',
    x: page.w / 2 - 15,
    y: page.h / 2 - 5,
    w: 30,
    h: 10,
    start: { rx: 0, ry: 1 },
    end: { rx: 1, ry: 0 },
    strokePt: 1,
    color: '#1B1B18',
    head: 'end',
    ...partial,
  }
  commit(hist('addArrow'), (d) => {
    d.objects.push(obj)
  })
  select([obj.id])
  return obj
}

export function addShape(shape: ShapeObject['shape'], partial: Partial<ShapeObject> = {}) {
  const page = doc().page
  const obj: ShapeObject = {
    id: newId('s'),
    type: 'shape',
    shape,
    x: page.w / 2 - 15,
    y: page.h / 2 - 10,
    w: 30,
    h: 20,
    strokePt: 1,
    color: '#1B1B18',
    fill: null,
    ...partial,
  }
  commit(hist('addShape', { shape: t(`shape.${shape}`) }), (d) => {
    d.objects.push(obj)
  })
  select([obj.id])
  return obj
}

/**
 * 一个子图标签（字母 + 括号，无衬线，字号 / 颜色 / 对齐取画布文字默认值，10 × 5 mm；大小写与粗体按期刊写法，
 * 期刊没写 = 小写加粗，见 `preflight.panelLabelWriting`）。
 * `addSubLabels` 与一键排版（ADR 0199 §二，`quickLayoutActions`）共用这一处，两条路出来的标签长得一样；
 * 位置由调用方给（`addSubLabels` 按图的内容外框落位，见 `lib/subLabelPlacement`）。**免费能力的模块，不放任何权益判断。**
 */
export function makeSubLabel(index: number, x: number, y: number, binding: DocumentProfile | undefined = doc().profile): TextObject {
  const def = canvasTextDefaults()
  const spec = labelSpec(binding)
  return {
    id: newId('t'),
    type: 'text',
    text: panelLabelText(index, spec),
    x,
    y,
    w: 10,
    h: 5,
    sizePt: def.sizePt,
    color: def.color,
    align: def.halign,
    // 子图序号约定是无衬线加粗的（Nature / Cell / Science 都这么要求，matplotlib 图里的字默认也是无衬线）——
    // 这是这一个入口自己的取舍，不是另一套默认值，所以它叠在共用默认值**之上**；别的画布文字仍跟文档默认族。
    // 但当前规范限定了拉丁字体且不收无衬线（课题组规范只收衬线族）时，跟规范走，别一建出来就被预检判「字体被替换」
    ...subLabelFamily(spec),
    bold: panelLabelWriting(spec).bold,
  }
}

/**
 * 子图标签的字体族取舍：当前规范（`resolveStyleSpec`，样式默认；没绑规范时预检按「通用可读性」查，不限定字体族，两边都放行）没限定拉丁字体、或接受 `sans-serif` = 无衬线；
 * 只收衬线 = 不写 `fontFamily`（跟文档默认族，即 `serif`，预检视为已批准）；两者都不收（只收具体字体名）= 仍无衬线，
 * 画布族里没有对得上的，留给预检提示。规范库没载入时 `resolveStyleSpec` 退到内置清单，与预检一致。
 */
const labelSpec = (binding: DocumentProfile | undefined) =>
  resolveStyleSpec(binding, toCatalog(useProfileStore.getState().specs)).profile

function subLabelFamily(spec: PublicationProfile): { fontFamily?: 'sans-serif' } {
  const fam = spec.font_family
  const accepted = new Set((fam?.latin_accepted ?? []).map((s) => s.toLowerCase()))
  if (!accepted.size || accepted.has('sans-serif')) return { fontFamily: 'sans-serif' }
  if (accepted.has(CANVAS_TEXT_DEFAULT_FAMILY)) return {}
  return { fontFamily: 'sans-serif' }
}

/**
 * 按阅读顺序给所有面板添加 (a)(b)(c) 标签。
 * 落位只读精确 manifest 的内容外框（`lib/subLabelPlacement`，ADR 0017）：放在图的外侧，压不到刻度数字；
 * 没有权威几何的面板不猜，放可见框外侧左上，放不下就保持原位置并提示。
 * 重复点按先移除靠近面板的旧序号再放新的——移除与新增同一次 commit，⌘Z 一次回去。
 */
export function addSubLabels(): boolean {
  // 离散动作：先收掉还开着的手势（异步入口等渲染期间用户可能又开了新手势），否则 commit 会并进它的事务，取消手势连序号一起撤掉
  finishActiveGesture()
  const panels = readingOrder(doc().objects.filter((o): o is PanelObject => o.type === 'panel'))
  if (!panels.length) {
    status(note('noPanels'), 'info')
    return true
  }
  // 写入口的门关着（文档在恢复 / 另一个窗口占着）：`commit` 会静默丢掉这一笔，不能接着报「已添加」。
  // 用户动作被拒就让门自己说一句（`writesBlocked` 的通知）
  if (writesBlocked()) return false
  const render = useRenderStore.getState()
  const isStale = (o: CanvasObject): boolean =>
    o.type === 'text' && isSubLabel(o) && !o.hidden && nearAnyPanel(o, panels)
  const others = doc()
    .objects.filter((o) => o.type !== 'panel' && !o.hidden && !isStale(o))
    // 旋转过的文字 / 形状 / 箭头：x/y/w/h 是未旋转的盒，障碍要取旋转后的可见范围
    .map((o) => visualBounds(o))
  const sizePt = canvasTextDefaults().sizePt
  const places = placeSubLabels({
    panels: panels.map((panel) => ({ panel, manifest: exactPanelManifest(render, panel) })),
    page: doc().page,
    others,
    sizePt,
  })
  const created: string[] = []
  commit(hist('addSubLabels'), (d) => {
    d.objects = d.objects.filter((o) => !isStale(o))
    places.forEach((at, i) => {
      const label = makeSubLabel(i, at.x, at.y)
      created.push(label.id)
      d.objects.push(label)
    })
  })
  select(created)
  if (places.some((p) => p.kind === 'conflict')) status(note('subLabelsOverlap'), 'info')
  else if (places.some((p) => p.kind === 'fallback')) status(note('subLabelsNoExtent'), 'info')
  else status(note('subLabelsAdded', { count: panels.length }), 'done')
  return true
}

/* ------------------------------- 编辑操作 --------------------------------- */

/**
 * 这一次 recipe 里**被写过**的 override（新加的、换过值的、删掉的）。按条目身份比：`filter` + `push`、
 * `upsertOverrides` 的原地替换都会换一个新对象，没动过的那几条在草稿里还是同一个对象。
 */
function writtenOverrides(before: PanelOverride[], after: PanelOverride[]): { gid: string; prop: string }[] {
  // 比**生效的那条**（重复条目 last-wins，#587）：写入改的是最后一条，按第一条比会以为没动过
  const at = (list: PanelOverride[], x: PanelOverride) => effectiveOverride(list, x.gid, x.prop)
  return [...before, ...after].filter((x) => at(before, x) !== at(after, x))
}

/**
 * 用户对这张图的 override 动了手：动过的那几条从「样式写的」登记里注销（ADR 0081 §十三）——从此归用户，
 * 脚本重跑不让位。样式自己的写入不走这里（`styleBinding` 直接 commit 并登记）。
 */
function withOwnedRelease(d: FigureDocument, o: CanvasObject, patch: () => void) {
  if (o.type !== 'panel') {
    patch()
    return
  }
  const before = [...o.overrides]
  patch()
  releaseOwned(d, o, writtenOverrides(before, o.overrides))
}

export function updateObject<T extends CanvasObject>(
  id: string,
  label: UiMessage,
  patch: (o: T) => void,
  opts?: CommitOptions,
) {
  commit(
    label,
    (d) => {
      const o = d.objects.find((x) => x.id === id) as T | undefined
      if (o) withOwnedRelease(d, o, () => patch(o))
    },
    opts,
  )
}

/*
 * 「从存储原样读回来」的两种恢复（ADR 0083，#602 评审 P1）：写进文档的 override 带着
 * **它们写下那一刻**的目标身份，不许按此刻的 manifest 重抄——恢复的来源在这里显式
 * 说出口（`{ overrides: 'restored' }`），不靠「身份等不等」去猜。
 */

/** 写回历史恢复：面板的 overrides 整份换成那一版存下的（身份原样）。 */
export function restorePanelOverrides(panelId: string, label: UiMessage, patches: readonly PanelOverride[]) {
  const panel = findObject(panelId)
  if (panel?.type === 'panel') refuseArtifactOperation(panel)
  updateObject<PanelObject>(
    panelId,
    label,
    (o) => {
      o.overrides = structuredClone(patches) as PanelOverride[]
    },
    { overrides: 'restored' },
  )
}

/**
 * 布局版本恢复。按节点正文的 schema 分派（服务端从版本链里存的就是整份载荷）：
 *
 * - **schema 2**：单画布检查点，当前画布的内容整份换成那一版（面板 overrides 的身份
 *   原样）。这条路径逐字保留，⌘Z 一步退回。
 * - **schema 3 / 4**：整份项目节点（原地升级的备份原语产出）。经 `migrateToProject`
 *   拿到 `ProjectDocument` 后 `switchDocument` 换进**同一个 documentId**——项目节点
 *   的正文是多张画布，不能把 `version.objects` 当成当前画布的对象去 commit。
 *   返回 false = 正文读不出来 / 换文档被取消，调用方不得说「已恢复」。
 *
 * 返回值可能是 Promise：schema 2 的 commit 同步完成，schema 3 / 4 要等 `switchDocument`。
 */
export function restoreLayoutVersion(
  label: UiMessage,
  version: FigureDocument | ProjectDocument,
): boolean | Promise<boolean> {
  if (writesBlocked()) return false
  if (version.schema !== 2) {
    const pd = migrateToProject(version)
    if (!pd) return false
    // 恢复的是同一份排版：documentId 不变，时间线 / 最近文档 / 项目归属都跟着这份走
    const docId = useDocumentStore.getState().documentId
    const project = captureProjectEpoch()
    return useDocumentStore.getState().switchDocument(pd, docId, undefined, {
      editCurrent: true,
      beforeInstall: async () => project.still(),
    }).then(async (ok) => {
      // 换进来的正文与项目文件里那份不同了：绑定还在的话要标脏，否则 ⌘S 会以为
      // 「已经存过」——恢复后的内容只在自动保存槽位里，项目文件还是旧的。
      // 走 `markProjectFileDirty()`：它同时推进编辑代次，正在飞的项目文件保存
      // 回来时 `projectFileSnapshot()` 才看得见这次变化，不会把 dirty 洗回 false。
      // 等回来的这一下也可能已经换了排版：那就不碰新排版的绑定。
      if (ok && project.still() && useDocumentStore.getState().documentId === docId && !writesBlocked()) {
        if (activeProjectFile()) markProjectFileDirty()
        return (await saveNowWithResult(true)).wrote
      }
      return false
    })
  }
  // 配方唯一出处在 `canvasVersionRecipe`（从项目时间线找回的工作副本也用它，ADR 0211）
  commit(label, (d) => applyCanvasVersion(d, version), { overrides: 'restored' })
  return true
}

export function updateObjects(ids: string[], label: UiMessage, patch: (o: CanvasObject) => void) {
  commit(label, (d) => {
    for (const o of d.objects) if (ids.includes(o.id)) withOwnedRelease(d, o, () => patch(o))
  })
}

export function deleteSelected() {
  // 单图编辑与排版同一口径（2026-10-21）：这一屏画着这张画布上的全部对象，选区里的都看得见，删的就是选区
  // 更新的构建写进来的对象不许从这里删（`isKnownObject`）：它们本该原样留在文档里，哪条路径把它带进了选区都一样
  const ids = useSelectionStore
    .getState()
    .ids.filter((id) => {
      const o = findObject(id)
      return !o || isKnownObject(o)
    })
  if (!ids.length) return
  // 单选时把对象名（用户自己的内容，不翻译）插进去，多选才说数量——这是
  // **两句不同的话**，不是同一句的单复数：中文没有单数档（Intl.PluralRules
  // 只给 other），塞进 _one 的那句永远选不中，「删除 折线图.pdf」会变成
  // 「删除 1 个对象」。所以在这里按数量选 key，而不是交给复数规则。
  // 名字现算：对象已经不在文档里时退回类型名，别让历史标签把这条 commit 拖崩。
  const first = findObject(ids[0])
  const name = first ? objectLabel(first) : t('objectType.shape')
  const label =
    ids.length === 1 ? hist('deleteObject', { name }) : hist('deleteObjects', { count: ids.length })
  commit(label, (d) => {
    d.objects = d.objects.filter((o) => !ids.includes(o.id))
    // 剪切组里被裁的对象删光了：蒙版还原成普通可见对象，不留一个看不见的东西（ADR 0191）
    releaseOrphanMasks(d)
    // 成员不足 2 个的布局组失去意义，一并清掉（约束消失，剩余对象原地不动）
    if (d.layoutGroups?.length) {
      d.layoutGroups = d.layoutGroups.filter(
        (g) => d.objects.filter((o) => o.groupId === g.id).length >= 2,
      )
    }
  })
  useSelectionStore.getState().clear()
}

export function duplicateSelected() {
  if (isCanvasCovered()) return // 画布被「数据」临时标签盖住：不改看不见的文档
  // ⌘D、系统菜单「创建副本」、对象右键菜单、属性页「⋯」都到这里。单图编辑里也允许（2026-10-21）：副本是一张图 =
  // 第二张图，画布变两张，模式订阅切到多图排版；副本是标注就留在单图编辑
  const ids = useSelectionStore.getState().ids
  if (!ids.length) return
  // 克隆**必须**在 commit 的 recipe 外面做：recipe 里的 d 是 Immer 草稿，
  // d.objects.filter(...) 逐个取到的是元素的草稿 Proxy，而 structuredClone
  // 对任何 Proxy 都直接抛 DataCloneError（引擎级行为）——复制会 100% 静默失败。
  // 对已 finalize 的 plain object 克隆好再整体 push，与 clipboard.materializePaste 同一模式。
  const regroup = new Map<string, string>()
  const renamed = new Map<string, string>()
  const sources = doc().objects.filter((o) => ids.includes(o.id))
  const step = duplicateStep(sources)
  const scope = isolationScope()
  const clones: CanvasObject[] = sources
    .map((o) => {
      const copy = structuredClone(o)
      copy.id = newId(o.type[0])
      renamed.set(o.id, copy.id)
      copy.x += step.dx
      copy.y += step.dy
      // 重复复制（ADR 0185 M4 第二批）：副本上次被转过，这一份再转同样的角度（面板只走 90°，不跟）
      if (step.ddeg && copy.type !== 'panel') {
        const d = (((objectRotation(copy) + step.ddeg) % 360) + 540) % 360 - 180
        if (Math.abs(d) > 1e-9) copy.rotationDeg = d
        else delete copy.rotationDeg
      }
      // 组要跟着复制成新的一份，否则副本会和原件粘成同一组（嵌套组整条链一起换）
      // 组内编辑里复制：正在编辑的那一层及其外层祖先原样保留（副本仍留在这个组里），只换它下面的子组
      const keep = scope ? groupPathOf(copy).indexOf(scope) + 1 : 0
      remapGroupPath(copy, (g, i) => {
        if (i < keep) return g
        const next = regroup.get(g) ?? newId('g')
        regroup.set(g, next)
        return next
      })
      return copy
    })
  if (!clones.length) return
  remapLineIds(clones, renamed)
  remapAnchors(clones, renamed, regroup)
  commit(hist('duplicateObjects'), (d) => {
    d.objects.push(...clones)
  })
  useTransformPrefs.getState().rememberDup(sources.map((o) => o.id), clones.map((c) => c.id))
  select(clones.map((c) => c.id))
}

/**
 * ⌘D 这一次的位移与角度差（ADR 0185 M4 第二批「重复复制和位移」）：选区正好是上一次 ⌘D 的副本、而且副本之后被挪 / 转过，
 * 就按「副本 − 原件」再走一步（Figma / PPT 的做法，用来排一排）；否则照旧错开 `DUPLICATE_OFFSET_MM`。
 */
export function duplicateStep(sources: readonly CanvasObject[]): { dx: number; dy: number; ddeg: number } {
  const plain = { dx: DUPLICATE_OFFSET_MM, dy: DUPLICATE_OFFSET_MM, ddeg: 0 }
  const last = useTransformPrefs.getState().lastDup
  if (!last || last.to.length !== sources.length || !sources.every((o) => last.to.includes(o.id))) return plain
  const objs = doc().objects
  const a = objs.find((o) => o.id === last.from[0])
  const b = objs.find((o) => o.id === last.to[0])
  if (!a || !b) return plain
  return { dx: b.x - a.x, dy: b.y - a.y, ddeg: a.type === 'panel' ? 0 : objectRotation(b) - objectRotation(a) }
}

/**
 * 图内编辑里**创建副本**（ADR 0207）：⌘V（同一张图的图内编辑）、⌘D、右键「创建副本」都到这里，是图内副本的唯一创建点。
 * 只认权威（exact）manifest：取不到 = 「还不能复制」的既有胶囊，不拿旧清单算位置（ADR 0017）。
 *
 * 一次 `setOverrides`、一条历史：每个源写 `copy_of`（落点 = 源画出来的锚点向页面右下错开 `DUPLICATE_OFFSET_MM`，文字 = 此刻显示的字），
 * 再把源上已有的样式类 override 原样抄一份到副本 gid——粘出来与源此刻画出来的一模一样，此后两边各改各的。
 * **不退出图内编辑**；副本在下一份权威 manifest 里出现后被选中（`figureCopySelect`）。
 * 返回新副本的 gid（空 = 什么都没建，胶囊已经说明）。
 */
export function duplicateFigureElements(panelId: string, gids: readonly string[]): string[] {
  if (isCanvasCovered()) return [] // 画布被「数据」临时标签盖住：不改看不见的文档
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel' || !gids.length) return []
  const exact = exactPanelManifest(useRenderStore.getState(), panel)
  if (!exact) {
    status(note('elementNotCopyableGeneric'), 'info')
    return []
  }
  const taken = new Set<string>([
    ...exact.elements.map((e) => e.gid),
    ...panel.overrides.map((o) => o.gid),
  ])
  const patches: { gid: string; prop: string; value: unknown }[] = []
  const made: string[] = []
  let refused: ManifestElement | null = null
  for (const gid of gids) {
    const el = exact.elements.find((e) => e.gid === gid)
    if (!el) continue
    const place = copyPlacementOf(panel, exact, el)
    if (!place) {
      refused ??= el
      continue
    }
    const copy = newCopyGid(place.host, taken)
    taken.add(copy)
    made.push(copy)
    patches.push({ gid: copy, prop: COPY_PROP, value: { src: place.src, text: place.text, at: place.at } })
    patches.push(...carriedStyleOverrides(panel, place.styleFrom, copy))
  }
  if (!made.length) {
    if (refused) {
      const name = t(`role.${refused.role}`, { ns: 'inspector', defaultValue: '' })
      status(name ? note('elementNotCopyable', { name }) : note('elementNotCopyableGeneric'), 'info')
    }
    return []
  }
  setOverrides(panelId, hist('duplicateFigureElements', { count: made.length }), patches)
  selectCopiesWhenDrawn(panelId, made)
  return made
}

/**
 * ⌘D 与系统菜单「创建副本」的唯一出口：图内编辑里选着图内元素时，复制的是**元素**（原地建图内副本，不是整张图，ADR 0207）；
 * 其余照旧 `duplicateSelected`。选着的元素不能复制（曲线、色块、刻度组……）也消费这次按键、只出「还不能复制」的胶囊——
 * 放过去的话选区里那张整图会被复制走，与用户选中的东西不是一回事（与 ⌘C 同一个先例）。
 */
export function duplicateSelection(): void {
  const ui = useUiStore.getState()
  if (ui.elementPanelId && ui.selectedGids.length) {
    duplicateFigureElements(ui.elementPanelId, ui.selectedGids)
    return
  }
  duplicateSelected()
}

/**
 * 删除图内副本：副本只是 override 里的一条 `copy_of` 加它 gid 上的修改，删掉就是把这个 gid 的**全部**修改摘掉，
 * 一条历史、一次渲染；撤销把它整只请回来。不是写 `visible: false`（那样副本还在表里，「恢复图内修改」才能让它消失）。
 * 非副本的 gid 不理。返回实际删了几只。
 */
export function deleteFigureCopies(panelId: string, gids: readonly string[]): number {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return 0
  const doomed = new Set(gids.filter((g) => isCopyGid(g) && panel.overrides.some((o) => o.gid === g)))
  if (!doomed.size) return 0
  updateObject<PanelObject>(panelId, hist('deleteFigureCopies', { count: doomed.size }), (o) => {
    o.overrides = o.overrides.filter((p) => !doomed.has(p.gid))
  })
  const next = findObject(panelId)
  if (next?.type === 'panel') requestRender(next, true)
  const ui = useUiStore.getState()
  if (ui.elementPanelId === panelId && ui.selectedGids.some((g) => doomed.has(g))) {
    ui.setSelectedGids(ui.selectedGids.filter((g) => !doomed.has(g)))
  }
  status(note('copyDeleted'), 'done')
  return doomed.size
}

/**
 * 「恢复此元素修改」：清掉这个元素 gid 上的修改。**副本**上只清除 `copy_of` 以外的（回到刚粘出来的样子），不删副本——
 * 删副本是另一个动作（`deleteFigureCopies`，右键里叫「删除副本」）。一次 commit。
 */
export function restoreElementEdits(panelId: string, gid: string): void {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return
  const copy = isCopyGid(gid)
  clearOverrides(
    panelId,
    msg('element.resetElement', undefined, 'inspector'),
    [...panel.overrides, ...(sourceOverridesOf(panel) ?? [])]
      .filter((o) => o.gid === gid && !(copy && o.prop === COPY_PROP))
      .map((o) => ({ gid: o.gid, prop: o.prop })),
  )
}

export type ZMove = 'top' | 'bottom' | 'up' | 'down'

export function changeZOrder(move: ZMove) {
  const ids = useSelectionStore.getState().ids
  if (!ids.length) return
  const labels: Record<ZMove, string> = {
    top: 'zTop',
    bottom: 'zBottom',
    up: 'zUp',
    down: 'zDown',
  }
  commit(hist(labels[move]), (d) => {
    // 从后往前处理，避免同批移动时互相挤压
    const picked = d.objects.filter((o) => ids.includes(o.id))
    const rest = d.objects.filter((o) => !ids.includes(o.id))
    if (move === 'top') {
      d.objects = [...rest, ...picked]
      return
    }
    if (move === 'bottom') {
      d.objects = [...picked, ...rest]
      return
    }
    const step = move === 'up' ? 1 : -1
    const order = move === 'up' ? [...d.objects].reverse() : d.objects
    const next = [...d.objects]
    for (const o of order) {
      if (!ids.includes(o.id)) continue
      const i = next.indexOf(o)
      const j = i + step
      if (j < 0 || j >= next.length || ids.includes(next[j].id)) continue
      next.splice(i, 1)
      next.splice(j, 0, o)
    }
    d.objects = next
  })
}

export function alignSelected(mode: AlignMode) {
  const ids = useSelectionStore.getState().ids
  if (!ids.length) return
  if ((mode === 'hdist' || mode === 'vdist') && ids.length < 3) {
    status(note('needThreeForDistribute'), 'info')
    return
  }
  const primaryId = ids.at(-1)!
  commit(msg(`alignMode.${mode}`, undefined, 'inspector'), (d) => {
    const objs = d.objects.filter((o) => ids.includes(o.id))
    const primary = objs.find((o) => o.id === primaryId)
    applyAlign(objs, mode, d.page, primary)
  })
}

/** 选中这些对象并把它们挪进视野——导出预检的警告点击后用 */
export function revealObjects(ids: string[]) {
  const objs = doc().objects.filter((o) => ids.includes(o.id))
  if (!objs.length) return
  select(objs.map((o) => o.id))
  const bounds = boundsOf(objs.map(visualBounds))
  if (bounds) useViewportStore.getState().revealRect(bounds)
}

/** 「全选」收进来的对象：看得见、没锁。判据只有这一份——`selectAll` 与画布菜单「全选」可不可用都读它 */
export const isSelectAllTarget = (o: CanvasObject): boolean => !o.hidden && !o.locked && isKnownObject(o)

/**
 * 「全选」此刻收进来的 id：这张画布上看得见、没锁的对象（单图编辑与排版同一口径，2026-10-21 取消「快编只收那张图」）。⌘A、命令面板 `select-all`、任何菜单的「全选」都经 `selectAll`
 * 走这一处——快速编辑里曾经把整版看不见的对象全选上，接着 Delete 就把它们从版上删掉（Codex #833）。
 */
export function selectAllIds(objects: readonly CanvasObject[]): string[] {
  // 剪切组的蒙版是隐藏的（给旧构建的，ADR 0191），但它是组的一部分：组里有成员被全选，蒙版跟着进选区——
  // 否则 ⌘A + Delete 删掉内容、蒙版被当成孤立的还原出来，平白多出一个形状
  const base = objects.filter(isSelectAllTarget)
  const gids = new Set(base.flatMap((o) => groupPathOf(o)))
  return objects
    .filter((o) => isSelectAllTarget(o) || (!!o.clipMask && !o.locked && !!o.groupId && gids.has(o.groupId)))
    .map((o) => o.id)
}

export function selectAll() {
  select(selectAllIds(doc().objects))
}

/* ------------------------------- 文档切换 --------------------------------- */

/** 切换文档后视口重新适配，选中态清空——各入口共用，只经 `switchDocument` 的 `onInstalled` 调（不要等它返回后再调） */
function afterSwitch(): void {
  useSelectionStore.getState().clear()
  useUiStore.getState().setElementPanel(null)
  fitStageNow()
}

/**
 * ⌘S / Ctrl+S 的实际动作：**真的保存**，然后按结果说一句话。
 *
 * 改造前这个组合键打开的是「保存为画布文件」对话框，而快捷键帮助里写的就是
 * 「保存为画布文件」——两边一致，但用户按 ⌘S 想要的从来不是"另存一份"。
 * 现在 ⌘S 存当前排版（目标已知，直接写），⇧⌘S 才是另存为。
 *
 * **存到哪（ADR 0096）**：先存本机自动保存（崩溃恢复的那一份，与以前一样等到写完），
 * 再看这份排版和项目的关系——绑定了项目里的文件就原子写回它；开着项目但还没有
 * 项目文件，弹「存进项目」命名框；没开项目，就只存本机并说清「存在本机」。
 *
 * 保存是离散动作：先把还开着的那一轮连续编辑收干净，否则存下去的是一个
 * 事务开着、值还没落定的中间态（与 runUndoRedo 同一条理由，issue #131）。
 */
export async function runManualSave(): Promise<void> {
  // 应急回退（后端把「自动保存写进项目」关了、却开着项目）：保持改造前的 ⌘S（写回绑定的项目文件 / 弹「存进项目」）。
  // 其余一切情形——开关开着、没开项目、playground、内嵌画布、只读文件夹——⌘S 都是「给这一版起名字」
  if (currentProjectId() !== null && !alwaysSavedEnabled()) return runLegacyManualSave()
  return runNameVersion(true)
}

/**
 * 顶栏保存状态被点（「命名排版」（原「保留版本」）拆出去之后，状态只报告保存位置）：该写的先写完、没写成就把话说完
 * （冲突 / 失败 / 写进项目撞上外部修改，与 ⌘S 同一套出口），**不**再弹命名框——命名框归「命名排版」按钮。
 * 应急回退（后端关了「自动保存写进项目」）保持改造前的 ⌘S。
 */
export async function runStatusSave(): Promise<void> {
  if (currentProjectId() !== null && !alwaysSavedEnabled()) return runLegacyManualSave()
  return runNameVersion(false)
}

/**
 * ⌘S = **给这一版起名字**（ADR 0211 第二期 PR 3，维护者 2026-11-25 拍板 3）。工作副本本来就始终存着（自动保存写进项目 /
 * 写本机），所以 ⌘S 不再是「存」，而是留一个永不自动清理的命名节点（ADR 0101）：先把还没写的编辑冲刷写完
 * （本机槽位 + 项目里的 layout.json，一次 `saveNow`），再打开与 ⌥⌘S 同一个就地命名小框 `NamedNodeQuickBox`。
 *
 * 没写成就不开小框，把话说完：本机那份跟别的窗口撞了 → 先裁决；写失败 → 带重试；写进项目撞上外部修改 → 进 ⌘S 同一个
 * 冲突岔口（`writeBoundProjectFile`，用户按 ⌘S 就是在要这个裁决）。
 */
async function runNameVersion(openNaming: boolean): Promise<void> {
  if (deferWhileWindowHeld(() => void (openNaming ? runManualSave() : runStatusSave()))) return
  finishFocusedRichText()
  finishActiveGesture()
  const ctx = captureSaveContext()
  const mark = externalChangeMark()
  const { state } = await saveNowWithResult()
  // 冲刷撞上助手刚写的改动时，自动并入还在路上：等它有结论，再看冲突与「并完没写回」
  const merged = await externalChangeMergedSince(mark)
  // 「还是同一份排版、同一个项目」：**不比绑定的文件**——这一刻的冲刷本来就可能第一次把工作副本写进项目、建立绑定
  const cur = useDocumentStore.getState()
  if (!ctx.still()) {
    reportSaveSkipped(ctx)
    return
  }
  if (reportSaveTrouble(state, ctx)) return
  if (merged) {
    // ⌘S = 并进来接着保存：把并好的那份写回项目，不弹命名框
    const now = captureSaveContext()
    if (now.file && activeProjectFile()?.dirty) await writeBoundProjectFile(now)
    return
  }
  if (ctx.pj !== null && isProjectConflictActive(cur)) {
    if (cur.projectConflict?.recovery) {
      reportProjectRecovery(captureSaveContext())
      return
    }
    // 写进项目撞上的外部修改还悬着：用户按 ⌘S 就是在要这个裁决（用冲刷之后的绑定，不是按下那一刻的）
    const now = captureSaveContext()
    if (now.file) {
      await writeBoundProjectFile(now)
      return
    }
  }
  if (openNaming) startNamedNode()
}

/**
 * 写入脚本 / 恢复脚本样式之前，把还没落进项目文件的排版先存好（不弹命名框，不要用户先点一次保存）。
 * 与 ⌘S 同一条路：先 `saveNowWithResult()` 冲刷，再在项目文件仍落后时 `writeBoundProjectFile`（老数据 / 开关关着的路）。
 * 回 true = 此刻这份排版的项目文件已是最新；false = 没存成（冲突 / 失败 / 切走 / 只读窗口 / 还没有项目文件），
 * 状态条上已经把话说完（冲突与重试与 ⌘S 同一套出口），调用方只需停手。没有项目文件的新排版**不静默起名**——回 false。
 */
export async function saveLayoutForScriptWrite(): Promise<boolean> {
  if (getWindowHold()) return false
  finishFocusedRichText()
  finishActiveGesture()
  const ctx = captureSaveContext()
  if (!ctx.file) return false
  const mark = externalChangeMark()
  const { state } = await saveNowWithResult()
  await externalChangeMergedSince(mark)
  if (!stillCurrent(ctx)) return false
  if (reportSaveTrouble(state, ctx)) return false
  if (activeProjectFile()?.dirty && !(await writeBoundProjectFile(ctx))) return false
  const after = activeProjectFile()
  return stillCurrent(ctx) && !!after && !after.dirty
}

/** 保存没成时按结果说一句话（⌘S 的两条路共用）；回 true = 有事，调用方不再往下做 */
function reportSaveTrouble(state: SaveState, ctx: SaveContext): boolean {
  const ui = useUiStore.getState()
  if (state === 'conflict') {
    if (useDocumentStore.getState().saveIssue?.kind === 'recovery') {
      reportAutosaveFailure({ id: ctx.documentId, reason: 'recovery' })
      return true
    }
    // 先裁决哪一版是对的：「重新加载」取回磁盘那版（本窗口的编辑进恢复槽位，不丢）
    ui.setStatus(msg('save.conflict', undefined, 'workspace'), 'error', {
      owner: AUTOSAVE_FAILURE_OWNER,
      action: reloadLatestAction(ctx.documentId),
    })
    return true
  }
  if (state === 'save_error') {
    // 再按一次 ⌘S 的全部动作，不是只重写本机
    ui.setStatus(msg('save.failed', undefined, 'workspace'), 'error', {
      owner: AUTOSAVE_FAILURE_OWNER,
      action: retrySaveAction(() => (stillCurrent(ctx) ? runManualSave() : reportSaveSkipped(ctx))),
    })
    return true
  }
  return false
}

async function runLegacyManualSave(): Promise<void> {
  // 同一份排版在另一个窗口开着、这个窗口还没选「在这里编辑 / 存成副本」（ADR 0181）：保存是用户动手——
  // 记住、让卡提示先选，选完再做。不能在只读窗口里把过时的内容写进项目文件还说「写成了」
  if (deferWhileWindowHeld(() => void runLegacyManualSave())) return
  finishFocusedRichText()
  finishActiveGesture()
  const ui = useUiStore.getState()
  // 按下 ⌘S 那一刻的排版 / 项目 / 绑定：整条链只用它（`saveContext.ts`）
  const ctx = captureSaveContext()
  const mark = externalChangeMark()
  const { state, wrote } = await saveNowWithResult()
  await externalChangeMergedSince(mark)
  // 在绑定确认时就切走，可能连本机写入都还没开始。已写成的本机快照只记在原排版名下。
  if (!stillCurrent(ctx)) {
    if (ctx.pj === null && wrote) emitLayoutSaved('local', { moment: ctx.moment })
    reportSaveSkipped(ctx)
    return
  }
  // 本机那一份跟别的窗口撞了（docConflict）：先裁决哪一版是对的，再谈写项目文件
  if (state !== 'conflict' && ctx.pj !== null) {
    if (ctx.file) {
      await writeBoundProjectFile(ctx)
    } else {
      // 老数据（只在本机的排版）也走这里：按一次 ⌘S 问一次名字，不自动批量写进项目
      ui.setLayoutOpen(true, 'saveToProject')
    }
    return
  }
  // 「排版写成了」由保存侧发，时间线订阅它打「保存」点（ADR 0101 §7）；点属于按下 ⌘S 那一份。
  // 跟**这次写没写成**走，不跟最终的实时状态走：写的途中又改过的话状态照实是 dirty，
  // 但按下那一刻的内容已经在盘上了（Codex #679）
  if (wrote) emitLayoutSaved('local', { moment: ctx.moment })
  if (state === 'saved' || state === 'clean') {
    ui.setStatus(msg('save.doneLocal', undefined, 'workspace'), 'done')
  } else if (state === 'conflict') {
    reportSaveTrouble(state, ctx)
  } else if (state === 'save_error') {
    // 再按一次 ⌘S 的全部动作（本机 + 写项目），不是只重写本机
    ui.setStatus(msg('save.failed', undefined, 'workspace'), 'error', {
      owner: AUTOSAVE_FAILURE_OWNER,
      // 切走了就不对此刻开着的那份排版重跑 ⌘S：说「切换了排版，回到那份再保存」
      action: retrySaveAction(() => (stillCurrent(ctx) ? runManualSave() : reportSaveSkipped(ctx))),
    })
  }
  // dirty / saving：保存期间用户又改了，或又排了一次写。那不是失败，
  // 顶栏的状态会继续往下走，这里不再多说一句话。
}

/** 打开排版时间线 = 右栏切到「时间线」页签（顶栏、排版菜单、命令面板共用；ADR 0101 2026-10-21 修订） */
export function openTimeline(): void {
  // 「打开时间线」说的是历史版本：上次停在「修改」也回到版本
  useTimelineStore.getState().setView('versions')
  useUiStore.getState().setRightTab('timeline')
}

/** 收起时间线 = 右栏回到属性页（右栏本身不关） */
export function closeTimeline(): void {
  useUiStore.getState().setRightTab('properties')
}

/** 打开 / 关闭排版时间线（顶栏时钟钮、⇧⌘H 共用；ADR 0101） */
export function toggleTimeline(): void {
  if (isTimelineOpen(useUiStore.getState())) closeTimeline()
  else openTimeline()
}

/**
 * 「把现在存为命名节点」（⌥⌘S、命令面板；ADR 0101，2026-10-01 修订：顶栏书签钮移除）：
 * 在工作面板顶部就地弹一个小输入框（`NamedNodeQuickBox`），**不打开抽屉**。名字要用户自己起——命名节点的全部
 * 意义就是「这个名字是我起的」，所以不替他编一个。
 */
export function startNamedNode(): void {
  finishActiveGesture()
  useTimelineStore.getState().setNamingOpen(true)
}

export async function newBlankDocument(): Promise<void> {
  const next = emptyProject()
  if (!(await useDocumentStore.getState().switchDocument(next, newId('d'), confirmLoss, { onInstalled: afterSwitch }))) return
  status(note('blankCreated'), 'done')
}

export function reportLayoutOpenSkipped(name = ''): false {
  useUiStore.getState().setStatus(msg('layout.openSkipped', { name }, 'dialogs'), 'error')
  return false
}

/**
 * 载入画布文件：每次载入都是一个新的编辑会话，因此给一个新的文档身份。
 *
 * `projectFile`：从「项目里的排版」打开时，新会话绑定那个文件（ADR 0096）——之后
 * ⌘S 写回它。项目包之类不是项目文件的来源不传，打开后是一份还没存进项目的排版。
 */
export async function openLayoutDocument(
  doc: FigureDocument | ProjectDocument,
  projectFile?: ProjectFileBinding,
): Promise<boolean> {
  // 入口那一刻的上下文（调用方 `doLoad` 刚核过）：下面每个 await（探测占用、读槽位、丢失确认）之后、
  // 安装之前都要再核，项目或排版变了就不装（Codex #1734 P1：旧项目的排版不能装进新选的工作区）
  const ctx = captureSaveContext()
  const skipped = () => reportLayoutOpenSkipped(projectFile?.name)
  // 重开同一个项目文件沿用上次的身份：时间线按 documentId 分存，新建身份会看不到命名节点（QA-WIN-46）
  let reuse: string | null = null
  if (projectFile) {
    const cur = useDocumentStore.getState().documentId
    for (const id of findDocumentsForProjectFile(projectFile.projectId, projectFile.file)) {
      // 在别的窗口 / 标签开着的不沿用：同一个文件开两次仍是两个会话（ADR 0096）
      if (id === cur || !(await isDocHeldElsewhere(id))) {
        reuse = id
        break
      }
    }
    if (!stillCurrent(ctx)) return skipped()
  }
  if (reuse) {
    // 复核：探测期间别的窗口可能又改过这份（绑定被置 dirty），那就不盖它的槽位、给新身份
    if (bindingForReuse(reuse, projectFile!.projectId, projectFile!.file) === null) reuse = null
    else {
      await adoptSlotBaseline(reuse)
      if (!stillCurrent(ctx)) return skipped()
      if (bindingForReuse(reuse, projectFile!.projectId, projectFile!.file) === null) reuse = null
    }
  }
  let aborted = false
  const beforeInstall = async (): Promise<boolean> => {
    if (stillCurrent(ctx)) return true
    aborted = true
    return false
  }
  const installed = await useDocumentStore
    .getState()
    .switchDocument(doc, reuse ?? newId('d'), confirmLoss, {
      beforeInstall,
      projectFileOpen: projectFile,
      fromProjectFile: !!projectFile,
      onInstalled: afterSwitch,
    })
  if (!installed) return aborted ? skipped() : false
  const s = useDocumentStore.getState()
  status(note('documentLoaded', { name: s.projectMeta.name, count: s.canvases.length }), 'done')
  return true
}

/** Install the exact committed version while its original, clean binding is still current. */
export async function reloadEditedProjectLayout(
  ctx: SaveContext, name: string, expected: string, workingRevision: string | null,
): Promise<boolean> {
  if (!ctx.pj || !workingRevision) return false
  const { file, revision } = await fetchLayout(name, ctx.pj)
  const canInstall = () => stillCurrent(ctx) && activeProjectFile()?.dirty === false && !getWindowHold()
  if (file !== ctx.file || !file || revision !== expected || !canInstall()) return false
  // The commit already updated autosave. Reload it directly so switching layouts
  // cannot flush the previously open copy over that revision.
  if (!(await reloadFromDisk({ keepMine: false, expectedRevision: workingRevision, canInstall }))) return false
  rememberLayoutRevision(name, revision, ctx.pj)
  setProjectFile({ projectId: ctx.pj, name, file, revision, dirty: false }, ctx.documentId)
  return true
}

/**
 * 以给定的 documentId 打开一份已读到的文档（找回副本等用）：带丢失确认的 `switchDocument` + 清选区 / 重新取景 +
 * 说一句。返回是否真的换过去了。
 */
export async function openDocumentAs(
  pd: ProjectDocument,
  id: string,
  opts: Pick<SwitchOptions, 'beforeInstall' | 'autosaveOpen'> & { stillCurrent?: () => boolean } = {},
): Promise<boolean> {
  // 丢失确认与安装前归属复核都可能等待：调用方入口取的上下文要在等待之后再核，
  // 不再是同一个项目 / 排版就不装（Codex #936：A 的排版装进 B 并按 B 的名义自动保存）。
  const guardedConfirm = async () => (await confirmLoss()) && (opts.stillCurrent?.() ?? true)
  const install = { beforeInstall: opts.beforeInstall, autosaveOpen: opts.autosaveOpen, onInstalled: afterSwitch }
  if (!(await useDocumentStore.getState().switchDocument(pd, id, guardedConfirm, install))) return false
  status(note('documentReopened', { name: pd.project.name, count: pd.canvases.length }), 'done')
  return true
}

/** 切回本机自动保存过的文档；沿用它原来的身份，槽位因此不会分叉 */
export function openRecentDocument(id: string, attempt = 0): Promise<void> {
  return openRecentEntry({ id }, attempt)
}

let recentIntent = 0

/**
 * 「最近的排版」菜单点一行：别的项目的排版先问一句再开（QA-WIN-33）。
 * 沿用原 documentId（#773：允许显式打开别的项目的排版），只是装进当前项目后里面的
 * 运行时图（脚本产物）找不到脚本，所以先让用户知道。归属没记的旧条目是「不知道」，不弹。
 */
export async function openRecentEntry(entry: {
  id: string
  projectId?: string
  projectName?: string
}, attempt = 0): Promise<void> {
  // 点击就取代前一次，包括后来取消或读取失败的点击。项目切回同一 ID 也属于另一代。
  recentIntent++
  // 旧按钮也会先尝试清除自己的提示，不能连后来一次失败的提示一起清掉。
  const failureOwner = `recent.openFailure.${recentIntent}`
  const owner = captureProjectEpoch(() => recentIntent)
  const { id } = entry
  const { loadSeq, documentId } = useDocumentStore.getState()
  const ownsView = () => {
    const s = useDocumentStore.getState()
    return owner.still() && s.loadSeq === loadSeq && s.documentId === documentId
  }
  if (entry.projectId && entry.projectId !== currentProjectId()) {
    const ok = await askConfirm({
      title: msg('topbar.foreignOpen.title', undefined, 'workspace'),
      body: entry.projectName
        ? msg('topbar.foreignOpen.body', { name: entry.projectName }, 'workspace')
        : msg('topbar.foreignOpen.bodyUnnamed', undefined, 'workspace'),
      confirmLabel: msg('topbar.foreignOpen.confirm', undefined, 'workspace'),
    })
    if (!ok || !ownsView()) return
  }
  const probe = await probeExplicitOpen(id, owner.pj)
  if (!ownsView()) return
  const reportReadError = (corrupt = false) => {
    // 暂时读不到（文件多半还在）→「再试一次」；读到了但坏 → 重试没用，直接「发给我们看看」。都保留这一行
    const name = useDocumentStore.getState().recentDocs.find((e) => e.id === id)?.name
    const invalid = corrupt && !!name
    status(
      invalid ? msg('layout.recoverFailInvalid', { name }, 'dialogs') : msg('layout.recoverFailUnavailable', undefined, 'dialogs'),
      'error',
      {
        owner: failureOwner,
        action: retryOrFeedback({
          owner: failureOwner,
          attempt,
          retryable: !invalid,
          // 点的时候已换了项目：只收提示，不在别的项目里再去开它
          run: (next) => (ownsView() ? openRecentDocument(id, next) : undefined),
        }),
      },
    )
  }
  const { doc: pd, kind } = probe
  if (!pd) {
    // 「读不了」与「不见了」分开说：只有确认过不在（missing）才把这一行去掉
    if (kind === 'too_new') {
      // 桌面版「检查更新」，浏览器版「发给我们看看」
      status(note('recentTooNew'), 'error', { action: tooNewAction() })
    } else if (kind === 'missing') {
      // 副本已不在：把这一行从最近列表去掉并说一句（不动本机槽位里的数据）
      dropRecentEntry(id)
      status(note('recentMissing'), 'info')
    } else {
      reportReadError(kind === 'invalid')
    }
    return
  }
  const installed = await useDocumentStore.getState().switchDocument(pd, id, confirmLoss, {
    autosaveOpen: {
      probe, pj: owner.pj, stillCurrent: ownsView,
      onSourceChanged: reportReadError,
    },
    onInstalled: afterSwitch,
  })
  // 绑定请求可晚于另一次打开失败，不能把它的重试提示换掉。
  if (!installed || !owner.still() || useDocumentStore.getState().loadSeq !== loadSeq + 1) return
  status(note('documentReopened', { name: pd.project.name, count: pd.canvases.length }), 'done')
}

/* --------------------------------- 页面 ----------------------------------- */

export { PAGE_MM_MAX, PAGE_MM_MIN }

/**
 * 改页面尺寸的**唯一写法**（食谱）：属性栏的预设 / 宽高 / 横竖交换（`setPageSize`）与画布上拖页面四条边
 * （`startPageEdgeResize`，在手势事务里反复调它）都经这里，夹取规则只有一份。
 *
 * `shift` 是页面原点的平移（mm，页面坐标系里新原点相对旧原点的位置取反）：拖左 / 上边时页面向左 / 上长出去，
 * 原点跟着挪，所有对象与参考线的页面坐标反向补偿同样的量，图在屏幕上就纹丝不动。不给 = 原点不动
 * （属性栏改尺寸的既有行为）。`base` 给了就按它的绝对位置写（拖动每一帧从手势开始时的位置现算，
 * 不累加——夹取 / 吸附改变位移时不会漂）。
 */
export interface PageSizeBase {
  objects: Map<string, { x: number; y: number }>
  guides: number[]
}

export function applyPageSize(
  d: FigureDocument,
  w: number,
  h: number,
  shift?: { x: number; y: number; base: PageSizeBase },
) {
  d.page.w = clamp(w, PAGE_MM_MIN, PAGE_MM_MAX)
  d.page.h = clamp(h, PAGE_MM_MIN, PAGE_MM_MAX)
  if (!shift) return
  for (const o of d.objects) {
    const b = shift.base.objects.get(o.id)
    if (!b) continue
    o.x = b.x + shift.x
    o.y = b.y + shift.y
  }
  d.guides.forEach((g, i) => {
    const b = shift.base.guides[i]
    if (b != null) g.pos = b + (g.axis === 'x' ? shift.x : shift.y)
  })
}

/** 用户自己改页面尺寸（属性栏宽高 / 预设 / 横竖交换）：记下「这张画布的大小是用户定的」，一键排版的「画布：自动」据此保持画布大小 */
export function markPageUserSized(d: FigureDocument): void {
  d.page.userSized = true
}

export function setPageSize(w: number, h: number) {
  commit(hist('setPageSize'), (d) => {
    applyPageSize(d, w, h)
    markPageUserSized(d)
  })
}

/**
 * 选一本期刊（ADR 0155）：**一次提交**写绑定（中性底 + 该期刊的覆盖 + 出处）并把页宽跟到该期刊最近的一栏——
 * 撤销一步全回去。期刊没规定栏宽、或变窄会裁到已排好的内容，就只写绑定，页宽不动。确认只用胶囊 toast（不推挤版面）。
 */
export function selectJournal(journalId: string, v2: V2Patch | null = null): void {
  const d0 = doc()
  const prev = journalPrevOf(d0)
  const pick = pickJournal(journalId, useJournalCatalogStore.getState().catalog, {
    pageW: d0.page.w,
    follow: d0.profile?.follow,
    prev,
  })
  // v2 事实（取到了才有）按项叠上去，v2 优先；预检求值器不变（ADR 0155 §14）
  pick.binding = applyV2(pick.binding, v2)
  useJournalV2Store.getState().remember(journalId, v2)
  commitJournalPick(pick)
}

/**
 * 选一本只在 v2 里有的刊（v1 目录没有；2026-11-17 用户拍板进选刊列表）：绑定只含 v2 无条件事实折出的规则，
 * 其余一律不补。补丁必须已经在手（没有 v2 就没有内容可绑——调用方先判终态，取不到不调这里）。
 */
export function selectV2OnlyJournal(entry: Pick<V2IndexEntry, 'id' | 'label'>, v2: V2Patch): void {
  const d0 = doc()
  const pick = pickV2OnlyJournal(entry, v2, { pageW: d0.page.w, follow: d0.profile?.follow, prev: journalPrevOf(d0) })
  useJournalV2Store.getState().remember(entry.id, v2)
  commitJournalPick(pick)
}

/** 退路只记「选期刊之前」那一份：从一本期刊换到另一本时沿用最初的，不把上一本期刊当成「之前」 */
function journalPrevOf(d0: ReturnType<typeof doc>): JournalPrev | undefined {
  const p0 = d0.profile
  return p0?.journalRef
    ? p0.journalPrev
    : {
        profile: p0
          ? structuredClone({ id: p0.id, journal: p0.journal, snapshot: p0.snapshot, snapshotVersion: p0.snapshotVersion, follow: p0.follow })
          : null,
        pageW: d0.page.w,
      }
}

/** 页面变窄到 `w` 会不会裁掉现在完整在页面里的东西。单图编辑没有页面（导出是图本身），不会裁；原来就越界的不算这次裁的 */
function narrowingClips(d: ReturnType<typeof doc>, w: number): boolean {
  if (w >= d.page.w || singleFigureOf(d)) return false
  const eps = 0.05
  return d.objects.some((o) => {
    if (o.hidden) return false
    // 转过的标注看它实际占的外框，不看没转的那个框
    const box = visualBounds(o)
    const right = Math.max(box.x, box.x + box.w)
    return right <= d.page.w + eps && right > w + eps
  })
}

function commitJournalPick(picked: { binding: SpecBinding; pageW: number | null; label: string }): void {
  const d0 = doc()
  // 会裁到已排好的内容就不动页宽（维护者 2026-12-26 定）：宽度不合栏宽由「问题」栏照常提示
  const pick = picked.pageW != null && narrowingClips(d0, picked.pageW) ? { ...picked, pageW: null } : picked
  const p0 = d0.profile
  // 期刊把页宽设成了多少：「不按期刊」只在页宽仍是它时才退回原页宽
  // 新期刊没给页宽（pageW = null）时沿用已记的 setW：当前页宽可能是用户手改的，不能把它当成「期刊设的」
  if (pick.binding.journalPrev) {
    pick.binding.journalPrev.setW = pick.pageW ?? (p0?.journalRef ? (p0.journalPrev?.setW ?? d0.page.w) : d0.page.w)
  }
  commit(hist('setJournal'), (d) => {
    d.profile = pick.binding
    if (pick.pageW != null) applyPageSize(d, pick.pageW, d.page.h)
  })
  useUiStore
    .getState()
    .setStatus(
      pick.pageW != null && pick.pageW !== d0.page.w
        ? msg('journal.pickedWidth', { name: pick.label, w: pick.pageW }, 'dialogs')
        : msg('journal.picked', { name: pick.label }, 'dialogs'),
      'done',
    )
}

/**
 * 打开项目 / 切画布后，已按期刊检查的画布按该刊的 v2 事实自动更新（2026-11-17 用户拍板：自动，不要确认）。
 * 只叠 v2 那几项；v1 的部分原样不动（库更新不改已定稿项目的 v1 结论）。叠完没变化就什么都不写。
 * 取不到 v2（离线 / 被拒 / 开关关）= 什么都不做，预检照绑定里存着的判。
 */
export function refreshJournalV2(journalId: string, v2: V2Patch | null): void {
  useJournalV2Store.getState().remember(journalId, v2)
  const p = doc().profile
  if (!v2 || !p?.journalRef || p.journalRef.id !== journalId) return
  const next = applyV2(p, v2)
  if (next === p) return
  commit(hist('refreshJournalV2'), (d) => {
    d.profile = next
  })
  useUiStore.getState().setStatus(msg('journal.v2Updated', { name: p.journalRef.label }, 'dialogs'), 'done')
}

/**
 * 旧期刊 id 换绑到它现在的 id（目录里该刊把旧 id 记成了别名，`resolveJournalAlias`）：只改 `journalRef.id`，
 * 绑定里的规则快照、出处、版本号、label 原样不动（库更新不改已定稿项目的 v1 结论）。
 * 这是数据迁移不是用户编辑：走 `silent`，不进撤销栈、不清 future（否则撤销换绑会被 effect 立刻换回并吞掉重做历史）。
 * 静默：不弹胶囊、不报错；
 * 绑定已不是 `oldId`（用户换了刊 / 换了画布）就什么都不做。返回是否写了。
 */
export function rebindJournalId(oldId: string, newId: string): boolean {
  const p = doc().profile
  if (!p?.journalRef || p.journalRef.id !== oldId || oldId === newId) return false
  useDocumentStore.getState().silent((d) => {
    if (d.profile?.journalRef) d.profile.journalRef.id = newId
  })
  return true
}

/**
 * 「不按期刊」：一次提交退回选期刊之前的规范与页宽（撤销一步回到期刊）。
 * 没有记录（老项目 / 记录缺失）= 退回默认规范、页宽不动。没按期刊选过时什么都不做。
 */
export function clearJournal(): void {
  const p = doc().profile
  if (!p?.journalRef) return
  const prev = p.journalPrev
  const fallback = builtinEntryById(CHECK_PROFILE_ID)
  commit(hist('clearJournal'), (d) => {
    if (prev?.profile) d.profile = structuredClone(prev.profile)
    else if (fallback) d.profile = bindingFor(fallback)
    else delete d.profile
    // 用户在选期刊之后手改过页宽就保留他的值；没有 setW 的旧记录按原样退回
    if (prev && (prev.setW === undefined || d.page.w === prev.setW)) applyPageSize(d, prev.pageW, d.page.h)
  })
  useUiStore.getState().setStatus(msg('journal.cleared', undefined, 'dialogs'), 'done')
}

/** 页面的非尺寸设置（背景、页边距）；尺寸走 setPageSize */
export function setPageSetup(patch: Partial<FigureDocument['page']>, label: UiMessage) {
  commit(label, (d) => {
    Object.assign(d.page, patch)
  })
}

/** 画布上只有一张图时：按页面显示（`true`）还是单图编辑（`false`） */
export function setPageView(page: boolean) {
  commit(hist('setPageView'), (d) => {
    if (page) d.pageView = true
    else delete d.pageView
  })
}

/** 顶栏的「文档名」= 项目文档名；画布名走 renameCanvas（C2 画布管理） */
export function setDocumentName(name: string) {
  useDocumentStore.getState().renameProject(name)
}

/* -------------------------------- 参考线 ---------------------------------- */

export function addGuide(axis: 'x' | 'y', pos: number) {
  commit(hist('addGuide'), (d) => {
    d.guides.push({ axis, pos })
  })
}

export function moveGuide(index: number, pos: number) {
  commit(hist('moveGuide'), (d) => {
    if (d.guides[index]) d.guides[index].pos = pos
  })
}

export function removeGuide(index: number) {
  commit(hist('deleteGuide'), (d) => {
    d.guides.splice(index, 1)
  })
}

export function clearGuides() {
  commit(hist('clearGuides'), (d) => {
    d.guides = []
  })
}

/* -------------------------------- 图层 ------------------------------------ */

/**
 * 图层树拖放：把 fromId 放到 targetId 的上方或下方。
 * 「上方」= 视觉上更靠前 = 数组中更靠后。
 */
export function reorderObject(fromId: string, targetId: string, position: 'above' | 'below') {
  if (fromId === targetId) return
  commit(hist('reorderLayers'), (d) => {
    const from = d.objects.find((o) => o.id === fromId)
    if (!from) return
    const rest = d.objects.filter((o) => o.id !== fromId)
    const at = rest.findIndex((o) => o.id === targetId)
    if (at < 0) return
    rest.splice(position === 'above' ? at + 1 : at, 0, from)
    d.objects = rest
  })
}

export function toggleHidden(id: string) {
  const o = findObject(id)
  if (!o) return
  // 剪切路径（ADR 0191）：隐藏 / 显示的是「裁不裁」（`clipOff`），`hidden` 永远留给旧构建
  if (o.clipMask) {
    updateObject(id, hist(o.clipOff ? 'showObject' : 'hideObject'), (obj) => {
      if (obj.clipOff) delete obj.clipOff
      else obj.clipOff = true
    })
    return
  }
  updateObject(id, hist(o.hidden ? 'showObject' : 'hideObject'), (obj) => {
    obj.hidden = !obj.hidden
  })
}

export function toggleLocked(id: string) {
  const o = findObject(id)
  if (!o) return
  updateObject(id, hist(o.locked ? 'unlockObject' : 'lockObject'), (obj) => {
    obj.locked = !obj.locked
  })
}

/** 一批对象的锁定 / 隐藏态：全是 / 全不是 / 混合——菜单文案与下一步动作按它派生 */
export type TriState = 'all' | 'none' | 'mixed'

export function triStateOf(objs: readonly CanvasObject[], pick: (o: CanvasObject) => boolean): TriState {
  let yes = 0
  for (const o of objs) if (pick(o)) yes++
  return yes === 0 ? 'none' : yes === objs.length ? 'all' : 'mixed'
}

/**
 * 批量锁定 / 解锁（右键多选菜单，Prompt 18）：**一条历史、一次 commit**。
 * 循环调 `toggleLocked` 会留下 N 条撤销记录，而且混合状态下 toggle 会把一半锁上、
 * 一半解开——所以这里收的是**目标状态**，已经是那个状态的对象不动、不进 commit。
 * 选区一个字不动：锁定改的是「能不能被挪」，不是「选没选中」（拖动 / 对齐都按
 * `movableTargets` 跳过它，与单个对象的 `toggleLocked` 同一条产品语义）。
 */
export function setObjectsLocked(ids: string[], locked: boolean) {
  const targets = doc().objects.filter((o) => ids.includes(o.id) && !!o.locked !== locked)
  if (!targets.length) return
  finishActiveGesture()
  const tids = targets.map((o) => o.id)
  const label =
    tids.length === 1
      ? hist(locked ? 'lockObject' : 'unlockObject')
      : hist(locked ? 'lockObjects' : 'unlockObjects', { count: tids.length })
  updateObjects(tids, label, (o) => {
    o.locked = locked
  })
}

/** 批量隐藏 / 显示：同上，一条历史。隐藏后对象仍留在选区里（与 `toggleHidden` 一致，图层树里可恢复） */
export function setObjectsHidden(ids: string[], hidden: boolean) {
  // 剪切路径不跟着批量隐藏 / 显示走：它的 hidden 是给旧构建的，「裁不裁」只在图层树那一行上切（ADR 0191）
  const targets = doc().objects.filter((o) => ids.includes(o.id) && !o.clipMask && !!o.hidden !== hidden)
  if (!targets.length) return
  finishActiveGesture()
  const tids = targets.map((o) => o.id)
  const label =
    tids.length === 1
      ? hist(hidden ? 'hideObject' : 'showObject')
      : hist(hidden ? 'hideObjects' : 'showObjects', { count: tids.length })
  updateObjects(tids, label, (o) => {
    o.hidden = hidden
  })
}

/**
 * 换标注类型（矩形 ↔ 椭圆 ↔ …、直线 ↔ 箭头）：**一条 commit、一条历史**。
 *
 * 「切成什么样」整段在 `lib/shapeSwitch.switchObject` 里，这里只负责三件事——
 * 在**当前文档**上算出新对象、把它写回**原来的数组位置**、给这次修改一句话。
 *
 * 三条纪律：
 * * **不换 id**：选择、成组（`groupId`）、布局组（`layoutGroups.order` 记的就是
 *   id）、锁定、图层树全靠它。换 id 的话上面每一样都会在用户眼皮底下静默掉
 *   一份，而画面上只看得出「形状变了」。
 * * **就地替换而不是删了再 push**：数组序即 z 序，push 到末尾等于顺手把它提到
 *   最上层。
 * * **算在 draft 外面**：`switchObject` 是拿普通对象写的纯函数，喂 immer 的
 *   draft 会让它把 draft 子对象（`start` / `end`）塞进新对象里。所以先从当前
 *   state 取原对象算好，recipe 里只做赋值。
 */
export function switchObjectKind(ids: string[], target: SwitchKind) {
  const selected = doc().objects.filter((o) => ids.includes(o.id))
  // **与两个入口同一条判据**（`switchTargets`）：跨族、或选区里有不参与切换的
  // 对象，整个不做。少了这一句，`switchObjectKind(['矩形','箭头'], 'ellipse')`
  // 会把矩形切了、箭头留着——「点了一下只有一半变了」比什么都不发生更难理解，
  // 而界面上没有任何地方会说出这件事
  if (!switchTargets(selected).includes(target)) return
  const next = new Map<string, CanvasObject>()
  for (const o of selected) {
    const switched = switchObject(o, target)
    if (switched) next.set(o.id, switched)
  }
  // 一个都没变 = 选区里每个对象**已经**是这个类型（唯一能走到这里的成因）。
  // 「不进历史」这半其实下游也保证得了（`commit` 拿到空补丁集就早退），所以
  // 单独拿掉这一行，只看历史长度的用例是**杀不死的**；它自己那份职责是
  // **别为一次什么都没发生的点击去收掉用户正开着的那一轮连续编辑**
  // ——`shapeSwitchActions.test.ts` 的「空操作不打断进行中的手势」盯的正是这个。
  if (!next.size) return
  finishActiveGesture()
  const name = switchKindLabel(target)
  const label =
    next.size === 1
      ? hist('switchKind', { name })
      : hist('switchKindCount', { name, count: next.size })
  commit(label, (d) => {
    d.objects.forEach((o, i) => {
      const switched = next.get(o.id)
      if (switched) d.objects[i] = switched
    })
  })
}

/**
 * 「转为路径」（ADR 0185 §二）：形状 / 箭头 → 自由路径 `path`。**一条 commit、一条历史**。
 *
 * 与 `switchObjectKind` 同三条纪律：不换 id、就地替换（数组位置 = z 序不动）、在 draft 外面算
 * （`lib/convertToPath.toPathObject` 是纯函数，画面逐点不动）。选区里不能转的对象（文字 / 面板 / 已经是路径）
 * 原样不动、能转的照转；一个都转不了就什么都不做（不进历史、不打断手势）。单向——撤销负责回去。
 */
export function convertToPath(ids: string[]) {
  const next = new Map<string, CanvasObject>()
  for (const o of doc().objects) {
    if (!ids.includes(o.id) || !canConvertToPath(o)) continue
    const converted = toPathObject(o)
    if (converted) next.set(o.id, converted)
  }
  if (!next.size) return
  finishActiveGesture()
  const label =
    next.size === 1 ? hist('convertToPath') : hist('convertToPathCount', { count: next.size })
  commit(label, (d) => {
    d.objects.forEach((o, i) => {
      const converted = next.get(o.id)
      if (converted) d.objects[i] = converted
    })
  })
}

/**
 * 给组改名（图层树组行双击）：同组**全部成员**的 `groupNames[gid]` 一次写成同一个名字，一次 commit、⌘Z 一步撤回；
 * 空 = 去掉名字（回到「组 · N 个对象」）。同组成员名字本来不一致（旧构建回写 / 两处各改一半）时，这一下统一。
 */
export function renameGroup(gid: string, name: string) {
  const n = name.trim().slice(0, GROUP_NAME_MAX_CHARS)
  const members = doc().objects.filter((o) => groupPathOf(o).includes(gid))
  if (!members.length || members.every((o) => (o.groupNames?.[gid] ?? '') === n)) return
  finishActiveGesture()
  commit(hist('renameGroup'), (d) => {
    for (const o of d.objects) {
      if (!groupPathOf(o).includes(gid)) continue
      const names = { ...(o.groupNames ?? {}) }
      if (n) names[gid] = n
      else delete names[gid]
      if (Object.keys(names).length) o.groupNames = names
      else delete o.groupNames
    }
  })
}

export function renameObject(id: string, name: string) {
  updateObject(id, hist('renameObject'), (o) => {
    o.name = name.trim() || undefined
  })
}

/** 选区包围盒，状态栏与 Inspector 多选态用 */
export const selectionBounds = () => boundsOf(selectedObjects().map(visualBounds))

/* ---------------------------- 图内元素 override ---------------------------- */

/**
 * manifest 里 prop 的显示名。
 *
 * **matplotlib 的属性是开放集合**：脚本能暴露前端从没见过的 prop，所以查不到
 * 翻译时**原样回退到属性名本身**（`linewidth`），而不是显示一个空白标签或
 * 一串 `inspector.prop.foo`。前端不硬编码 matplotlib 属性表，这条回退就是
 * 「不认识也不能坏」的那道保险。
 */
export const propLabel = (prop: string): string =>
  t(`prop.${prop}`, { ns: 'inspector', defaultValue: prop })

/** `enum.fontfamily` 登记的通用族；看护用例核对它与两份语言文件一致。 */
export const GENERIC_FONT_FAMILIES: ReadonlySet<string> = new Set(['monospace', 'sans-serif', 'serif'])

/**
 * enum 选项的显示名，按属性分档——"center" 在水平/垂直对齐里含义不同，
 * "normal" 在字重/字形里也不同，所以不能只按值查表。
 * 查不到的原样显示：具体字体名（Times New Roman 等）不该被翻译，
 * 脚本自定义的枚举值也不该被吞掉。
 */
export const optionLabel = (prop: string, value: string): string => {
  // 字体下拉有几百个本机字体，选中文字时每项都走到这里；翻译表只登记通用族，其余本来就原样显示
  if (prop === 'fontfamily' && !GENERIC_FONT_FAMILIES.has(value)) return value
  // `nsSeparator: false`：**枚举值是开集，里面真的有 i18next 的分隔符**。
  // 默认 nsSeparator 是 `:`，于是 `enum.linestyle.:`（点线）被切成
  // 命名空间 `enum.linestyle.` + 空 key，查不到就原样回退成 `:`——界面上
  // 那一格的名字就是一个冒号（审计 T15 点名的「个别辅助标签显示 :」）。
  // keySeparator 的 `.` 不用关：i18next 的 deepFind 会把剩下的段拼回去，
  // `marker` 的 `.`（小点）与 `..` 实测都查得到。
  return t(`enum.${prop}.${value}`, { ns: 'inspector', nsSeparator: false, defaultValue: value })
}

/**
 * 写入一条图内元素 override 并触发重渲染。
 * override 存在 PanelObject 上，因此天然进 undo history；
 * immediate=true 用于颜色/开关/枚举/拖动结束这类不需要防抖的改动。
 *
 * 第五个参数也接受**渲染策略**（'immediate' / 'defer' / 'none'）。
 * 策略只管「什么时候麻烦 matplotlib」——文档改动**无论如何都经过
 * documentStore.commit**（updateObject → commit），历史一条不少。
 * 'none' 是给假实时手势用的：拖动 / scrub / 取色期间画面由 SVG 局部预览
 * 负责，手势结束由 flushRender 定稿。
 */
// 精确配对帧与 S ↔ F 双向换算的唯一出处；这里重导出给既有的 actions 消费方。
import { chartFrameBaseline, chartFrameWrite, exactFrameAuthority, FRAME_FRACTION_PROPS } from '@/lib/chartFrameAuthority'
import { textAnchorPoint } from '@/lib/dataAnchor'
export { chartFrameBaseline, chartFrameWrite, exactFrameAuthority }

/**
 * N5 第 4 步的**写入侧**（与 interactions.ts 的 `frameBaseline` 注释同一份合同）：
 * /2 面板新写的图内几何带的是显示帧 F 的分数，落盘语义是源分数 S——经唯一适配器
 * `sourceFrameOverride` 换回 S 一次。缺精确配对帧或位置无法换算为数据坐标时返回对应提示：
 * 调用方拒绝整批写入并给可见提示，绝不能把 F 分数冒充 S 落盘。
 * /1 面板（无 chartFrame）与非帧相对 prop 原样通过。
 */
function chartFrameWrites(
  panel: PanelObject,
  patches: { gid: string; prop: string; value: unknown }[],
): { gid: string; prop: string; value: unknown }[] | UiMessage {
  if (patches.some(p => p.prop === 'pos_data')) {
    const manifest = exactPanelManifest(useRenderStore.getState(), panel)
    if (!manifest) return note('chartFrameStale')
    const converted = []
    for (const patch of patches) {
      if (patch.prop !== 'pos_data') {
        converted.push(patch)
        continue
      }
      const target = manifest.elements.find(el => el.gid === patch.gid)
      const value = textAnchorPoint(target?.data_coordinates, patch.value, 'data')
      if (value === null) return note('chartPositionInvalid')
      converted.push({ ...patch, value })
    }
    patches = converted
  }
  if (panel.chartFrame === undefined) return patches
  if (!patches.some((p) => FRAME_FRACTION_PROPS.has(p.prop))) return patches
  const authority = exactFrameAuthority(panel)
  if (authority === undefined) return note('chartFrameStale')
  return patches.map((p) =>
    FRAME_FRACTION_PROPS.has(p.prop)
      ? sourceFrameOverride(p as PanelOverride, authority, authority.inputIdentity)
      : p,
  )
}

/** 无法换算时整批拒绝，正文不变，显示具体原因。 */
function rejectChartFrameWrite(reason: UiMessage): false {
  status(reason, 'error')
  return false
}

export function setOverride(
  panelId: string,
  gid: string,
  prop: string,
  value: unknown,
  immediate: boolean | RenderPolicy = false,
): boolean {
  const current = findObject(panelId)
  let writeValue = value
  if (current?.type === 'panel') {
    // /2 写入侧适配（先换算再判同值：no-op 看的是落盘语义 S 的那把尺子）
    const adapted = chartFrameWrites(current, [{ gid, prop, value }])
    if (!Array.isArray(adapted)) return rejectChartFrameWrite(adapted)
    writeValue = adapted[0]!.value
    // 同值写入是 no-op：不改数组、不进历史、不渲染（GEO-B6）。按 JSON 比——override
    // 数组的 JSON 就是变体键，这里与键同一把尺子
    // 比的是**生效的那条**：载入的旧文档可能带重复的 (gid, prop)，引擎按 last-wins 取值
    // （engine/patchspec.py），前面的重复条目同值不代表这次写入是 no-op
    const i = effectiveOverrideIndex(current.overrides, gid, prop)
    // 同值但另一个地址上还留着旧 override（旧文档里两条并存）时不算 no-op：这次写要把它清掉
    if (
      i >= 0 &&
      JSON.stringify(current.overrides[i].value) === JSON.stringify(writeValue) &&
      !pendingAliasClears(current, [{ gid, prop }]).length
    ) {
      return true
    }
  }
  // 原地 upsert（与批量 setOverrides 同一个 upsertOverrides）：filter + push 会把命中的
  // 那条挪到数组末尾，顺序一变变体键就变
  updateObject<PanelObject>(panelId, hist('setProp', { prop: propLabel(prop) }), (o) => {
    upsertOverrides(o, [{ gid, prop, value: writeValue }])
  })
  const panel = findObject(panelId)
  if (panel?.type === 'panel') requestRender(panel, immediate)
  // 本地信号只带属性名（matplotlib 的 prop，不是用户内容），不带 gid 与值
  emitActivity({ kind: 'element.property_changed', prop })
  return true
}

/**
 * 改图幅（`figure.size_mm` override，与属性栏「图幅」W / H 同一条 override）并可选地挪面板的 x / y：
 * **一条历史、一次渲染**。画布上拖图的四条边（`figureEdgeDrag`）松手时调用：拖左 / 上边时对侧边要不动，
 * 渲染回来之后 `useEngineSync` 按缩放比不变静默校正 w / h（锚点 = 左上角，所以 x / y 要在这里先挪好）。
 */
export function setFigureFrame(
  panelId: string,
  sizeMm: [number, number],
  pos?: { x: number; y: number },
) {
  finishActiveGesture()
  updateObject<PanelObject>(panelId, hist('setProp', { prop: propLabel('size_mm') }), (o) => {
    upsertOverrides(o, [{ gid: 'figure', prop: 'size_mm', value: sizeMm }])
    if (pos) {
      o.x = pos.x
      o.y = pos.y
    }
  })
  const panel = findObject(panelId)
  if (panel?.type === 'panel') requestRender(panel, true)
  emitActivity({ kind: 'element.property_changed', prop: 'size_mm' })
}

/**
 * 改图幅但**页面上的框保持 `box`**（排版拖边缩小后的「等比缩小文字」，ADR 0161 修订 2026-11-09）：
 * 图按 `sizeMm` 出，整体等比缩进 `box`，文字 pt 随缩放比一起变小。一条历史、一次渲染。
 *
 * 渲染回来时 `useEngineSync` 按缩放比不变把 w / h 乘以「新图幅 / 旧原生图幅」（`syncPanelNativeSize`），
 * 所以这里先按旧原生图幅把 w / h 摆成「乘完正好是 box」的值——缩放比只在这一步变，换算仍只有那一处。
 */
export function setFigureFrameScaled(
  panelId: string,
  sizeMm: [number, number],
  box: { x: number; y: number; w: number; h: number },
) {
  finishActiveGesture()
  updateObject<PanelObject>(panelId, hist('setProp', { prop: propLabel('size_mm') }), (o) => {
    upsertOverrides(o, [{ gid: 'figure', prop: 'size_mm', value: sizeMm }])
    o.x = box.x
    o.y = box.y
    if (o.nativeW > 0 && o.nativeH > 0) {
      o.w = (box.w * o.nativeW) / sizeMm[0]
      o.h = (box.h * o.nativeH) / sizeMm[1]
    }
  })
  const panel = findObject(panelId)
  if (panel?.type === 'panel') requestRender(panel, true)
  emitActivity({ kind: 'element.property_changed', prop: 'size_mm' })
}

/**
 * 关掉图内文字的一种效果（背景 / 描边）：写开关 `false`，**并把从属字段的
 * override 一并清掉**——一条历史、一次渲染。
 *
 * 为什么不是普通的 `setOverride(prop, false)`：展示注册表有一条「用户改过的
 * 字段永远显示」，留着从属字段的 override 的话，效果关了、参数还摆在那里
 * ——而它们此刻对画面没有任何作用（审计 T14「关闭效果后收起参数」）。
 * 表在 `lib/textEffects`；不认识的 prop 退化成一条普通开关写入。
 */
export function disableTextEffect(panelId: string, gid: string, prop: string) {
  const dependents = TEXT_EFFECTS[prop] ?? []
  // 开关是离散动作：先收掉开着的手势，不让它并进上一条历史
  finishActiveGesture()
  updateObject<PanelObject>(panelId, hist('setProp', { prop: propLabel(prop) }), (o) => {
    o.overrides = o.overrides.filter(
      (p) => !(p.gid === gid && (p.prop === prop || dependents.includes(p.prop))),
    )
    o.overrides.push({ gid, prop, value: false })
  })
  const panel = findObject(panelId)
  if (panel?.type === 'panel') requestRender(panel, true)
  emitActivity({ kind: 'element.property_changed', prop })
}

/**
 * 「删除」图内元素 = 写 visible:false override。
 * 非破坏、进撤销、导出与写回原始文件都生效，随时可从「已隐藏元素」恢复。
 */
export function hideElement(panelId: string, gid: string, label: string) {
  // 图内副本没有「隐藏」：删除 = 摘掉它的全部修改（ADR 0207），Delete 键、属性页、元素树、右键同走这里
  if (isCopyGid(gid)) {
    deleteFigureCopies(panelId, [gid])
    return
  }
  setOverride(panelId, gid, 'visible', false, true)
  status(note('elementHidden', { label }), 'done')
}

/** 多选一起隐藏：一次撤销、一次渲染（键盘 Delete 走这条） */
export function hideElements(panelId: string, targets: { gid: string; label: string }[]) {
  if (!targets.length) return
  if (targets.some((x) => isCopyGid(x.gid))) {
    // 副本整只删、其余照旧隐藏：各一条历史（两种动作的撤销语义不同）
    deleteFigureCopies(
      panelId,
      targets.map((x) => x.gid),
    )
    targets = targets.filter((x) => !isCopyGid(x.gid))
    if (!targets.length) return
  }
  if (targets.length === 1) {
    hideElement(panelId, targets[0].gid, targets[0].label)
    return
  }
  setOverrides(
    panelId,
    hist('hideElements', { count: targets.length }),
    targets.map((x) => ({ gid: x.gid, prop: 'visible', value: false })),
  )
  status(note('elementsHidden', { count: targets.length }), 'done')
}

/** 锁定/解锁图内元素：命中测试跳过锁定元素，元素树是唯一的解锁入口 */
export function toggleElementLocked(panelId: string, gid: string, label?: string) {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return
  const locked = panel.lockedGids?.includes(gid) ?? false
  updateObject<PanelObject>(panelId, hist(locked ? 'unlockElement' : 'lockElement'), (o) => {
    const cur = o.lockedGids ?? []
    const next = locked ? cur.filter((g) => g !== gid) : [...cur, gid]
    o.lockedGids = next.length ? next : undefined
  })
  if (!locked) {
    // 锁定的元素不该继续是选中目标（属性页会继续改它）
    const ui = useUiStore.getState()
    if (ui.selectedGids.includes(gid)) {
      ui.setSelectedGid(null)
    }
    status(note('elementLocked', { label: label ?? gid }), 'done')
  }
}

/** 显示源图中已隐藏的对象需要显式打开，普通隐藏仍通过撤掉覆盖恢复。 */
export function unhideElement(panelId: string, gid: string) {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return
  const target = { gid, prop: 'visible' }
  const override = readPanelOverride(panel, gid, target.prop)
  const manifest = exactPanelManifest(useRenderStore.getState(), panel)
  const visibility = manifest?.elements.find(el => el.gid === (override?.gid ?? gid))
    ?.editable.find(field => field.prop === target.prop)
  // 原图本来就隐藏着：「取消隐藏」要写 true，恢复来源值等于没动
  if (
    sourceOverridesOf(panel)?.findLast((o) => o.gid === (override?.gid ?? gid) && o.prop === target.prop)?.value === false ||
    (override ? visibility?.value_original : visibility?.value) === false
  ) {
    setOverride(panelId, gid, target.prop, true, true)
    return
  }
  clearOverrides(panelId, hist('unhideElement'), [target])
}

/**
 * 清掉单个 prop 的 override —— 「自动范围」「恢复脚本原始尺寸」这类动作
 * 本质就是移除覆盖、让引擎回到脚本自己算的值，不是写一个新值。
 */
export function clearOverride(panelId: string, gid: string, prop: string) {
  clearOverrides(panelId, hist('clearProp', { prop: propLabel(prop) }), [{ gid, prop }])
}

/**
 * 批量移除 override：多选同类元素时「回到脚本值」要一次撤销、一次渲染，
 * 逐个调 clearOverride 会留下一串撤销记录。
 *
 * 带来源样式的面板默认是「恢复」：回到来源值而不是删掉。`mode: 'remove'` 是写入的一部分
 * （联动写法先腾掉逐边的值），照旧删掉；`mode: 'discard'` 清理认不出主人的修改，来源里一并删。
 */
export function clearOverrides(
  panelId: string,
  label: UiMessage,
  targets: { gid: string; prop: string }[],
  mode: 'restore' | 'remove' | 'discard' = 'restore',
) {
  // 「清理孤儿 override」「批量回到脚本值」都是点一下完成的结构性操作：
  // 不先收掉开着的手势，它们会被并进上一条历史（issue #131）
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return
  const manifest = structuralPanelManifest(useRenderStore.getState(), panel)
  const source = mode === 'restore' ? sourceOverridesOf(panel) : undefined
  const at = (t: { gid: string; prop: string }) => (p: PanelOverride) => p.gid === t.gid && p.prop === t.prop
  const hit = sharedOverrideAddresses(manifest, targets).filter((t) =>
    !(isAdoptedPanel(panel) && t.gid === 'figure' && t.prop === 'frame') &&
    (source ? isEdited(panel, t.gid, t.prop) : panel.overrides.some(at(t))),
  )
  if (!hit.length) return
  const remaining = restoredOverrides(panel.overrides, source, hit)
  const original = !source && hit.some(t => t.gid === 'figure' && t.prop === 'transparent')
    ? artifactBackgroundOriginal({ ...panel, overrides: remaining }, exactPanelManifest(useRenderStore.getState(), panel)) : undefined
  if (original !== undefined) {
    const i = effectiveOverrideIndex(panel.overrides, 'figure', 'transparent')
    // Preserve order so resetting an already-original visibility is a true no-op.
    remaining.splice(Math.min(i, remaining.length), 0, { gid: 'figure', prop: 'transparent', value: original })
  }
  if (JSON.stringify(remaining) === JSON.stringify(panel.overrides)) return
  updateObject<PanelObject>(panelId, label, (o) => {
    // Keep the draft identities of independent edits for style ownership release.
    o.overrides = restoredOverrides(o.overrides, source, hit)
    if (original !== undefined) o.overrides.splice(
      Math.min(effectiveOverrideIndex(panel.overrides, 'figure', 'transparent'), o.overrides.length),
      0, { gid: 'figure', prop: 'transparent', value: original })
    const styles = mode === 'discard' ? sourceOverridesOf(o) : undefined
    if (styles) setSourceOverrides(o, restoredOverrides(current(styles), undefined, hit))
  })
  const next = findObject(panelId)
  if (next?.type === 'panel') requestRender(next, true)
}

/**
 * 图例项「恢复跟随图中对象」（ADR 0034）：删掉示意线的全部 handle_* override，
 * 脚本原样是 custom 的项再写一条 `binding = follow_source`。**一次 commit**：
 * 一条撤销、一次渲染——拆成几步的话中间态会渲染出一帧半跟随半自定义的图例。
 */
export function restoreLegendEntryFollow(panelId: string, element: ManifestElement) {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return
  const plan = restoreFollowPlan(element)
  const touches =
    plan.set.length > 0 ||
    plan.remove.some((t) => panel.overrides.some((p) => p.gid === t.gid && p.prop === t.prop))
  if (!touches) return
  updateObject<PanelObject>(panelId, hist('legendFollowSource'), (o) => {
    o.overrides = o.overrides.filter(
      (p) => !plan.remove.some((t) => t.gid === p.gid && t.prop === p.prop),
    )
    upsertOverrides(o, plan.set)
  })
  const next = findObject(panelId)
  if (next?.type === 'panel') requestRender(next, true)
}

/**
 * 图例项「断开」（#414）：`binding = custom` 连同此刻的五条示意线样式**一次 commit**
 * 写进文档（`detachPlan`）。引擎那边脱开 = 脚本原样 + 文档里的 handle_*，所以「定格此刻
 * 的样子」靠这五条 override 兑现——一条撤销、一次渲染，撤销就回到跟随。
 */
export function detachLegendEntry(panelId: string, element: ManifestElement) {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return
  const plan = detachPlan(element)
  updateObject<PanelObject>(panelId, hist('legendDetach'), (o) => {
    upsertOverrides(o, plan)
  })
  const next = findObject(panelId)
  if (next?.type === 'panel') requestRender(next, true)
}

/**
 * 图例卡「字号」的恢复：图例整体的 `fontsize` 与每条图例项上的 `fontsize` 一起删，
 * **一条撤销、一次渲染**。后者是旧版图例卡逐条写下的（那时卡片批量写的是图例项，
 * 不是图例；见 `inspector/legendTypography.ts`）——只删图例那条的话，引擎重放时窄的
 * 后应用（`overrides.ALIAS_GROUPS`），文字仍停在旧字号。
 */
export function clearLegendFontSize(panelId: string, legendGid: string, entryGids: readonly string[]) {
  clearOverrides(
    panelId,
    hist('clearProp', { prop: propLabel('fontsize') }),
    [legendGid, ...entryGids].map((gid) => ({ gid, prop: 'fontsize' })),
  )
}

/**
 * 图例位置的一次点击（属性页 / 快捷编辑 / 画布浮动栏共用）：内 / 外两带写的
 * 是同一件事，落进**同一次 commit**——一条撤销、一次渲染。
 *
 * 计划由 `legendPlacementPlan` 算（三条规则连同它们的现场都写在那里）；
 * 这里只负责把 set 与 remove 放进一次修改，并在真的什么都不动时**不留历史**
 * ——点一个已经选中的档位不该在撤销栈里多一条。
 */
export function setLegendPlacement(
  panelId: string,
  legends: ManifestElement[],
  next: LegendPlacement,
) {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel' || !legends.length) return
  const plan = legendPlacementPlan(panel, legends, next)
  const removes = plan.remove.filter((t) =>
    panel.overrides.some((p) => p.gid === t.gid && p.prop === t.prop),
  )
  const changes = plan.set.filter((t) => {
    const cur = effectiveOverride(panel.overrides, t.gid, t.prop)
    return !cur || JSON.stringify(cur.value) !== JSON.stringify(t.value)
  })
  if (!removes.length && !changes.length) return
  updateObject<PanelObject>(panelId, hist('setProp', { prop: propLabel('loc') }), (o) => {
    o.overrides = o.overrides.filter(
      (p) => !removes.some((t) => t.gid === p.gid && t.prop === p.prop),
    )
    upsertOverrides(o, plan.set)
  })
  const after = findObject(panelId)
  if (after?.type === 'panel') requestRender(after, true)
  emitActivity({ kind: 'element.property_changed', prop: 'loc' })
}

/**
 * 四边刻度的一次点击（画布命中区 / 示意图 / 刻度卡共用，Prompt 16）：
 * 计划里的 set 与 remove 进**同一次 commit**——一条撤销、一次渲染。方向落在
 * 刻度元素、显隐落在子图元素，两条 override 分属两个 gid，拆成两步的话中间
 * 那一帧会渲染出「边打开了、方向还是旧的」的图，撤销栈里也多一条。
 */
export function applyTickSidePlan(panelId: string, plan: SidePlan | null) {
  if (!plan) return
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return
  const remove = plan.remove.filter((t) =>
    panel.overrides.some((p) => p.gid === t.gid && p.prop === t.prop),
  )
  if (!plan.set.length && !remove.length) return
  const e = plan.effect
  const label = hist(e.hides ? 'tickSideHide' : e.on ? 'tickSideOn' : 'tickSideOff', {
    side: t(`tick.side.${e.side}`, { ns: 'inspector' }),
    dir: t(`tick.dir.${e.dir}`, { ns: 'inspector' }),
  })
  updateObject<PanelObject>(panelId, label, (o) => {
    o.overrides = o.overrides.filter(
      (p) => !remove.some((r) => r.gid === p.gid && r.prop === p.prop),
    )
    upsertOverrides(o, plan.set)
  })
  const next = findObject(panelId)
  if (next?.type === 'panel') requestRender(next, true)
}

/** Resolve only the still-current refusal; independent edits remain in the same document. */
export function resolveArtifactBackground(panelId: string, key: string, transparent: boolean) {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel' || renderKeyOf(panel) !== key ||
      useRenderStore.getState().byKey[key]?.error?.key !== 'artifact.backgroundVisibilityRequired') return
  setOverride(panelId, 'figure', 'transparent', transparent, true)
}

/** 「恢复整张图」有没有事可做：有用户修改（带来源样式的面板只看与来源的差别），或清得掉采用状态 */
const canReset = (panel: PanelObject) => {
  const source = sourceOverridesOf(panel)
  return isAdoptedPanel(panel) ||
    (source ? userEditCount(panel.overrides, source) > 0 : panel.overrides.length > 0)
}

export function resetOverrides(panelId: string) {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel' || !canReset(panel)) return
  updateObject<PanelObject>(panelId, hist('resetOverrides'), (o) => {
    const source = sourceOverridesOf(o)
    o.overrides = source ? structuredClone(current(source)) : []
    clearAdoption(o)
  })
  const at = useDocumentStore.getState()
  const entry = at.past.at(-1)
  const sourceDoc = at.documentId
  if (isAdoptedPanel(panel)) {
    useUiStore.getState().setElementPanel(null)
    announceReset(panel, entry, sourceDoc)
    return
  }
  // 清空之后的那个面板才是要渲染的变体（overrides 已经是空表）
  const cleared = findObject(panelId)
  if (cleared?.type === 'panel') requestRender(cleared, true)
  announceReset(panel, entry, sourceDoc)
}

/**
 * 「已还原 Fig1 · 撤销」：撤销走唯一入口 `runUndoRedo`（手势进行中的守卫在那里，由 `useKeyboard` 交进来），
 * 只在同一份文档、栈顶仍是这一步时才撤——之后又改了别的，撤的就是别的了，这时点了只收起提示。
 */
function announceReset(panel: PanelObject, entry: HistoryEntry | undefined, sourceDoc: string | null | undefined) {
  // 同时清掉了「用脚本重画」记号（PDF / 位图回到原件）：另说一句，不让用户以为只是还原了修改
  const key = panel.overrides.some(isRedrawFrameOverride) ? 'overridesClearedRedraw' : 'overridesCleared'
  status(note(key, { name: objectLabel(panel) }), 'done', {
    dismissMs: 10_000,
    action: {
      label: msg('topbar.undo', undefined, 'workspace'),
      run: () => {
        const now = useDocumentStore.getState()
        if (now.documentId !== sourceDoc || entry === undefined || now.past.at(-1) !== entry) return
        redrawUndoRunner?.()
      },
    },
  })
}

/**
 * 「还原为脚本效果」（右键菜单，Prompt 18；界面精简提案 5971 第 7 条）：普通可撤销操作，**直接执行**，
 * 状态行给「已还原 X · 撤销」；只有写回过的面板才先确认一句「仅还原画布？」。
 *
 * 语义与属性页那颗「重置到脚本原始」按钮**完全相同**（同一个 `resetOverrides`）：
 * 清掉**这个面板实例**的全部 override → 回到源脚本**当前**生成的状态。源脚本不动、
 * 原始文件不动、同一文件的其他面板不动；进一条历史，⌘Z 整份回来。
 *
 * 写回过的面板要分开说：那份 override 已经烙在磁盘文件上（`isJustBakedBaseline`），
 * 清掉之后画布上这个面板显示的是脚本原样，而文件仍是写回后的样子——两者从此不同，
 * 确认框必须把这一句说出来，否则用户会以为文件被改回去了。
 * 数量不在界面上出现：菜单与属性页的数字统一取 `lib/overrideCounts`（用户修改数，不数重画记号）。
 */
export async function resetOverridesConfirmed(panelId: string): Promise<boolean> {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel' || !canReset(panel)) return false
  // 文件里有写回的修改（写回后又改了几笔也算）就先确认：只看文件事实，不要求 overrides 与基线逐字相等
  if (hasCurrentBakedBaseline(useAssetStore.getState().byId[panel.fileId])) {
    const ok = await askConfirm({
      title: msg('confirm.resetOverridesTitle', undefined, 'workspace'),
      body: msg('confirm.resetOverridesBodyBaked', undefined, 'workspace'),
      confirmLabel: msg('confirm.resetOverridesConfirm', undefined, 'workspace'),
      danger: true,
    })
    if (!ok) return false
  }
  // 等用户点头的这段时间里面板可能已经没了 / 已经空了：以那一刻为准
  resetOverrides(panelId)
  return true
}

export type RebuildOutcome = 'rebuilt' | 'rerendered' | 'failed' | 'skipped'

/**
 * 这一版画完（成功或失败）之前不回来；`render()` 在同键忙时只排队就返回。
 *
 * **要循环等**：在飞的那次结束时 `renderStore` 会先写一次它的结果（`ready`），
 * 紧接着**同步**把排队的那次置回 `rendering`——订阅回调看到的那个 `ready`
 * 只存在于两次 `patch` 之间，等 Promise 的消费者真正恢复时，键已经又在渲染了。
 * 只等一次的话「重新构建」在上一次渲染还在飞的时候点下去（慢机器、刚打开的图）
 * 会拿着 `rendering` 判成 failed，一声不吭（Windows 桌面腿的 e2e 抓到的）。
 */
async function settledRender(key: string): Promise<void> {
  for (;;) {
    if (useRenderStore.getState().get(key).status !== 'rendering') return
    await new Promise<void>((resolve) => {
      const off = useRenderStore.subscribe((s) => {
        if (s.get(key).status !== 'rendering') {
          off()
          resolve()
        }
      })
    })
  }
}

/**
 * 「重新构建」（右键菜单，Prompt 18）：作废这张图的热会话，按**当前 overrides**
 * 从头跑一遍源脚本再画。
 *
 * 它是用户明确触发的一次脚本执行（00_SHARED_RULES §4 允许的形态），做的事与
 * 「脚本文件变了」那条路**逐字相同**：后端 `pool.invalidate`（同一个原语）+
 * 前端 `markStale`（清掉该文件全部变体的权威，画布留着上一张不闪白）+ 一次
 * immediate 渲染。**不改源脚本、不写回原始文件、不清 override**，
 * **不进历史**（撤销撤的是编辑，不是一次重画）。成功重跑退役源的旧快照引用，
 * 这项变化须自动保存，并将已绑定的项目排版标为有未保存改动。
 *
 * 同一文件的多个实例共享一条会话：会话作废对它们一视同仁，其余实例由
 * `useEngineSync` 的跟踪位（`markStale` 置的）按各自 overrides 重画。
 *
 * 结果分四档：`rebuilt`（脚本真的重跑了）/ `rerendered`（会话作废不了——native
 * 会话是用户自己终端里的进程，或内嵌画布 / playground 没有作废通道——只按当前
 * overrides 重画了，**要说出来**）/ `failed`（渲染错误已落在该变体上：画布角标 +
 * 属性页的错误块显示，这里**不叠一条 toast**）/ `skipped`（不是可编辑面板）。
 */
export async function rebuildPanel(panelId: string, detached?: PanelObject): Promise<RebuildOutcome> {
  // `detached`：目标图不在文档里（「同步并写回」的临时面板，id 形如 `sync:…`）——按它自己的文件 / 脚本身份重画
  const stand = detached && detached.id === panelId ? detached : undefined
  const panel = findObject(panelId) ?? stand
  if (panel?.type !== 'panel' || (!panel.script && !panel.chart && figureOriginFor(panel) === undefined)) return 'skipped'
  try {
    if (figureOriginFor(panel) === undefined) refuseArtifactOperation(panel)
  } catch (e) {
    // 这张图的采用记录 / 图幅标记对不上，或这类图不支持重新构建：重试必然还是同一句，真做不了 →「发给我们看看」
    status(engineErrorMsg(e), 'error', { action: feedbackStatusAction() })
    return 'failed'
  }
  // 字号还在安静计时里时点「重新构建」：先把那次编辑收进历史，重画的才是定稿的 overrides
  finishActiveGesture()
  const fileId = panel.fileId
  const owner = captureProjectEpoch(() => useDocumentStore.getState().documentId)
  let invalidated = false
  if (figureOriginFor(panel) === undefined && !panel.chart && !engineTransport()) {
    try {
      invalidated = (await engineInvalidate(fileId)).invalidated
    } catch (err) {
      if (!owner.still()) return 'skipped'
      status(
        note('rebuildFailed', { error: err instanceof Error ? err.message : String(err) }),
        'error',
      )
      return 'failed'
    }
  }
  // 等后端这一趟的时间里面板可能被删了：以此刻文档里的那份为准
  if (!owner.still()) return 'skipped'
  const fresh = findObject(panelId) ?? stand
  if (fresh?.type !== 'panel' || fresh.fileId !== fileId) return 'skipped'
  const store = useRenderStore.getState()
  store.markStale([fileId])
  // 登记 wantPatches、清掉挂着的防抖计时器；真正的发送在下一行，要等它的结果
  requestRender(fresh, 'none')
  const key = renderKeyOf(fresh)
  if (figureOriginFor(fresh) !== undefined) await store.render(fileId, fresh.overrides, undefined, 'immediate', undefined, undefined, 'foreground', undefined, undefined, figureOriginFor(fresh))
  else if (fresh.chartSource !== undefined) await store.render(fileId, fresh.overrides, undefined, 'immediate', undefined, adoptionGuardOf(fresh), 'foreground', fresh.chart, fresh.chartSource, undefined, fresh.chartFrame?.renderProfile)
  else if (fresh.chart) await store.render(fileId, fresh.overrides, undefined, 'immediate', undefined, adoptionGuardOf(fresh), 'foreground', fresh.chart, undefined, undefined, fresh.chartFrame?.renderProfile)
  else await store.render(fileId, fresh.overrides, undefined, 'immediate', undefined, adoptionGuardOf(fresh))
  await settledRender(key)
  const succeeded = useRenderStore.getState().get(key).status === 'ready'
  // renderStore consumes trusted execution evidence even for failed/zero-output runs.
  // Render readiness and cache invalidation alone do not prove that user code executed.
  if (!owner.still()) return 'skipped'
  if (!succeeded) return 'failed'
  status(note(invalidated ? 'panelRebuilt' : 'panelRerenderedNoRerun'), 'done')
  return invalidated ? 'rebuilt' : 'rerendered'
}

/**
 * 色阶组整组换色的写入口（用户裁决 2026-10-18，ADR 0135 修订）：色阶组里任一成员（图元 / 色条）
 * 改 cmap = 整组改。引擎对文档里同组的多条 cmap override 是**文档序靠后的赢**；而 `upsertOverrides`
 * 原地改值、不挪位置，用户先改色条、再改曲面、回头又改色条时，色条那条仍排在前面，新选的色图会被
 * 曲面那条盖掉。所以写这一条的**同一次 commit** 里把同组其它成员上的 cmap override 清掉——文档里
 * 始终只有一条，谁赢与顺序无关。同组 = `colormapAliasGids`（调用方传入）。
 */
export function setColormapOverride(
  panelId: string,
  gid: string,
  value: unknown,
  aliasGids: string[],
  immediate: boolean | RenderPolicy = false,
) {
  const current = findObject(panelId)
  if (current?.type === 'panel') {
    const drop = aliasGids.filter((g) => g !== gid)
    const i = effectiveOverrideIndex(current.overrides, gid, 'cmap')
    const sameValue = i >= 0 && JSON.stringify(current.overrides[i].value) === JSON.stringify(value)
    const others = current.overrides.some((p) => p.prop === 'cmap' && drop.includes(p.gid))
    if (sameValue && !others) return
  }
  setColormapOverrides(
    panelId,
    hist('setProp', { prop: propLabel('cmap') }),
    [{ gid, value, aliasGids }],
    immediate,
  )
}

/**
 * `setColormapOverride` 的多元素版（多选批量改 cmap，#1159 评审）：每个被写的元素各自清掉**它所在
 * 色阶组**里其它成员的 cmap override，再 upsert 新值——全部进同一次 commit（一条撤销、一次渲染）。
 * 不清的话，组里一个没被选中的成员若在文档里排在后面，重放时会把被选中那条盖回旧色图。
 * 被写的 gid 自己不会被清（多选里同组的两个成员都要留下各自的新值）。
 */
export function setColormapOverrides(
  panelId: string,
  label: UiMessage,
  entries: { gid: string; value: unknown; aliasGids: string[] }[],
  render: boolean | RenderPolicy = false,
) {
  if (!entries.length) return
  const written = new Set(entries.map((e) => e.gid))
  const drop = new Set(entries.flatMap((e) => e.aliasGids).filter((g) => !written.has(g)))
  updateObject<PanelObject>(panelId, label, (o) => {
    o.overrides = o.overrides.filter((p) => !(p.prop === 'cmap' && drop.has(p.gid)))
    upsertOverrides(
      o,
      entries.map((e) => ({ gid: e.gid, prop: 'cmap', value: e.value })),
    )
  })
  const panel = findObject(panelId)
  if (panel?.type === 'panel') requestRender(panel, render)
  emitActivity({ kind: 'element.property_changed', prop: 'cmap' })
}

/**
 * 批量 upsert：**已经存在的那条原地改值，新的才追加**。
 *
 * 旧写法是 `filter(...)` 再 `push(...)`，等于把命中的那条挪到数组末尾。
 * override 数组的 JSON 就是变体键（`renderKeyOf`），顺序一变键就变，于是
 * 「改回同一个值」也会触发一次完全没必要的重渲染，撤销栈里还多一条看不出
 * 差别的历史。issue #131 里对齐一次能挪好几条，键churn 尤其明显。
 */
function pendingAliasClears(panel: PanelObject, patches: { gid: string; prop: string }[]) {
  const clears = aliasClearPlan(panel.overrides, structuralPanelManifest(useRenderStore.getState(), panel), patches)
  for (const { gid, prop } of patches) {
    // Moving a data-bound text replaces any earlier pin in the other coordinate system.
    if (prop !== 'pos_data' && prop !== 'pos_frac') continue
    const other = prop === 'pos_data' ? 'pos_frac' : 'pos_data'
    if (effectiveOverride(panel.overrides, gid, other)) clears.push({ gid, prop: other })
  }
  return clears
}

export function readPanelOverride(panel: PanelObject, gid: string, prop: string) {
  const local = effectiveOverride(panel.overrides, gid, prop)
  if (local || !panel.overrides.some((override) => override.prop === prop)) return local
  const manifest = structuralPanelManifest(useRenderStore.getState(), panel)
  const addresses = sharedOverrideAddresses(manifest, [{ gid, prop }])
  return panel.overrides.findLast((override) =>
    override.prop === prop && addresses.some((address) => address.gid === override.gid),
  )
}

/** 这个量是不是用户改过，连同与它共用一个值的地址（共享坐标轴只在其中一格留记录） */
export function isSharedValueEdited(panel: PanelObject, gid: string, prop: string): boolean {
  if (!sourceOverridesOf(panel)) return !!readPanelOverride(panel, gid, prop)
  const manifest = structuralPanelManifest(useRenderStore.getState(), panel)
  return sharedOverrideAddresses(manifest, [{ gid, prop }]).some((at) => isEdited(panel, at.gid, at.prop))
}

export function upsertOverrides(
  panel: PanelObject,
  patches: { gid: string; prop: string; value: unknown }[],
  preserveFontFallback = true,
) {
  // 一个量只留一个 override 地址：同一次写入里把另一个地址上的旧 override 清掉（`lib/aliasOverrides.ts`）。
  // 事实来自引擎 manifest 的 `alias_covers`；拿不到 manifest / 旧引擎没发 = 什么都不清，行为同从前
  if (patches.some(p => p.prop === 'zorder')) {
    const orders = structuralPanelManifest(useRenderStore.getState(), panel)?.series_orders
    if (orders) patches = seriesRankWrites(orders, panel.overrides, patches)
  }
  // 用户自己写的绘图区比例归用户：下次一键排版不许把它当自己放开过的那条撤掉
  if (panel.layoutAspects) {
    const own = new Set(patches.filter((p) => p.prop === 'aspect').map((p) => p.gid))
    if (own.size) panel.layoutAspects = panel.layoutAspects.filter((gid) => !own.has(gid))
  }
  const clears = pendingAliasClears(panel, patches)
  if (clears.length) {
    panel.overrides = panel.overrides.filter((o) => !clears.some((c) => c.gid === o.gid && c.prop === o.prop))
  }
  for (const p of patches) {
    // 改生效的那条（重复条目时是最后一条，引擎 last-wins）；改第一条会被后面的遮住
    const i = effectiveOverrideIndex(panel.overrides, p.gid, p.prop)
    const prior = i >= 0 ? panel.overrides[i].value : undefined
    const value = preserveFontFallback && p.prop === 'fontfamily' && typeof p.value === 'string' && figureFontChoice(prior)
      ? changeFigureFont(prior, 'primary', p.value)
      : p.value
    if (i >= 0) panel.overrides[i] = { ...panel.overrides[i], ...p, value }
    else panel.overrides.push({ ...p, value })
  }
}

/**
 * 推荐配色写颜色（ADR 0210，`store/paletteActions.ts` 在自己那次 commit 的 recipe 里调）：
 * 与其它写入同一个 `upsertOverrides`，原地改值、只追加真正新的。
 */
export function writePaletteOverrides(
  panel: PanelObject,
  patches: { gid: string; prop: string; value: unknown }[],
  removals: readonly { gid: string; prop: string }[] = [],
): void {
  if (removals.length) {
    panel.overrides = panel.overrides.filter((o) => !removals.some((r) => r.gid === o.gid && r.prop === o.prop))
  }
  upsertOverrides(panel, patches)
}

/**
 * 把几条 override **补进 `entry` 那条历史**并立即重渲染（`documentStore.amendLast`
 * 的面板版）。`entry` 已不是最后一条 / 有进行中的事务时什么都不写、返回 false。
 */
export function amendOverrides(
  panelId: string,
  entry: HistoryEntry,
  patches: { gid: string; prop: string; value: unknown }[],
): boolean {
  const ok = useDocumentStore.getState().amendLast(entry, (d) => {
    const o = d.objects.find((x) => x.id === panelId)
    if (o?.type === 'panel') upsertOverrides(o, patches)
  })
  if (!ok) return false
  const panel = findObject(panelId)
  if (panel?.type === 'panel') requestRender(panel, true)
  return true
}

/**
 * 一次写入多条 override（子图对齐等批量操作）：一条历史、一次渲染。
 * render 同 setOverride 的第五参：'none' 交给手势结束时的 flushRender 定稿。
 */
export function setOverrides(
  panelId: string,
  label: UiMessage,
  patches: { gid: string; prop: string; value: unknown }[],
  render: boolean | RenderPolicy = true,
  /** 这批值来自存工程副本前的预览时给：其中哪些地址是原图读出来的值（`followedSource`） */
  original?: readonly { gid: string; prop: string }[],
): boolean {
  if (!patches.length) return true
  // /2 写入侧适配（同 setOverride：先换算再落盘；缺配对帧整批拒绝）
  const snapshot = findObject(panelId)
  let write = patches
  if (snapshot?.type === 'panel') {
    const adapted = chartFrameWrites(snapshot, patches)
    if (!Array.isArray(adapted)) return rejectChartFrameWrite(adapted)
    write = adapted
  }
  updateObject<PanelObject>(panelId, label, (o) => {
    const source = original && sourceOverridesOf(o)
    const before = source ? [...current(o.overrides)] : null
    upsertOverrides(o, write)
    if (before) setSourceOverrides(o, followedSource(current(source!), before, o.overrides, original!))
  })
  const panel = findObject(panelId)
  if (panel?.type === 'panel') requestRender(panel, render)
  for (const prop of new Set(write.map((p) => p.prop))) {
    emitActivity({ kind: 'element.property_changed', prop })
  }
  return true
}

/**
 * 给一块画布上的几张图各写一批 override，**合成那块画布的一条历史**（样式刷批量套用，ADR 0250）。画布不必是激活的那块。
 * 与 `setOverrides` 同一个写入器；只用于样式类 override（没有要按外框换算的位置量）。改到的图请求重画。
 */
export function setOverridesOnCanvas(
  canvasId: string,
  label: UiMessage,
  writes: readonly { panelId: string; patches: { gid: string; prop: string; value: unknown }[] }[],
): boolean {
  const byId = new Map(writes.filter((w) => w.patches.length).map((w) => [w.panelId, w.patches]))
  if (!byId.size) return false
  const store = useDocumentStore.getState()
  const wrote = store.commitCanvas(canvasId, label, (d) => {
    for (const o of d.objects) {
      const patches = o.type === 'panel' ? byId.get(o.id) : undefined
      if (o.type === 'panel' && patches) withOwnedRelease(d, o, () => upsertOverrides(o, patches))
    }
  })
  if (!wrote) return false
  const now = useDocumentStore.getState()
  const objects = canvasId === now.activeCanvasId ? now.doc.objects : now.canvases.find((c) => c.id === canvasId)?.objects
  for (const o of objects ?? []) if (o.type === 'panel' && byId.has(o.id)) requestRender(o, true)
  for (const prop of new Set([...byId.values()].flat().map((p) => p.prop))) emitActivity({ kind: 'element.property_changed', prop })
  return true
}

/** Update one component of a figure's font choice in a single undo step. */
export function setFigureFontChoice(
  panelId: string,
  gids: string[],
  part: 'primary' | 'fallback',
  /** `undefined` = 恢复这一半：有来源样式回到来源那一半，没有就等于 null */
  next: string | null | undefined,
  label: UiMessage,
) {
  if (!gids.length) return
  updateObject<PanelObject>(panelId, label, (panel) => {
    const patches: { gid: string; prop: string; value: unknown }[] = []
    for (const gid of gids) {
      const existing = effectiveOverride(panel.overrides, gid, 'fontfamily')?.value
      const from = next === undefined ? effectiveOverride(sourceOverridesOf(panel) ?? [], gid, 'fontfamily')?.value : undefined
      let value = changeFigureFont(existing, part, next === undefined ? figureFontPart(from, part) as string | null : next)
      // 另一半也和来源一样：整条用来源那一条（写法不同、含义相同时不留下差异）
      const other = part === 'primary' ? 'fallback' : 'primary'
      if (from !== undefined &&
        JSON.stringify(figureFontPart(value, other)) === JSON.stringify(figureFontPart(from, other)))
        value = JSON.parse(JSON.stringify(from)) as unknown
      if (value === null) {
        panel.overrides = panel.overrides.filter((o) => !(o.gid === gid && o.prop === 'fontfamily'))
      } else patches.push({ gid, prop: 'fontfamily', value })
    }
    upsertOverrides(panel, patches, false)
  })
  const panel = findObject(panelId)
  if (panel?.type === 'panel') requestRender(panel, true)
  emitActivity({ kind: 'element.property_changed', prop: 'fontfamily' })
}

/**
 * 混排对齐（图内元素 + 画布标注）：元素落 override、标注改画布位置，
 * 全部进**同一次 commit**——一条撤销、一次渲染。
 *
 * **几何权威由调用方把关**：图内多选对齐走 `alignSelectedPanelElements`
 * （点击那一刻现取几何 + `exactPanelRender`），这里只负责把一批已经算好的
 * patch 与位移落进同一次 commit。
 */
export function applyMixedAlign(
  panelId: string,
  label: UiMessage,
  patches: { gid: string; prop: string; value: unknown }[],
  moves: { id: string; x: number; y: number }[],
) {
  if (!patches.length && !moves.length) return
  useDocumentStore.getState().commit(label, (d) => {
    const p = d.objects.find((o) => o.id === panelId)
    if (p?.type === 'panel') withOwnedRelease(d, p, () => upsertOverrides(p, patches))
    for (const mv of moves) {
      const o = d.objects.find((x) => x.id === mv.id)
      if (o && !o.locked) {
        o.x = mv.x
        o.y = mv.y
      }
    }
  })
  if (patches.length) {
    const panel = findObject(panelId)
    if (panel?.type === 'panel') requestRender(panel, true)
  }
}

/* ------------------------ 「写回原始文件」基线的继承 --------------------------- */

/**
 * 该面板的 overrides 是否恰好等于资产基线（即文件上已经烙好、没再动过）。
 *
 * 两个条件（逐字相等 **且** `baked_current !== false`）与三档语义的全文在
 * `lib/bakedBaseline.ts`。消费点（renderTargets 跳过渲染、PanelView 显示走
 * /api/render、写回候选熄灭）全部经由那一份判据，别在消费点各补一刀。
 */
export function isJustBakedBaseline(panel: PanelObject): boolean {
  // 判据本体在 lib/bakedBaseline.isJustBakedBaselineOf（纯函数）；这里只负责去素材表取事实
  return isJustBakedBaselineOf(panel.overrides, useAssetStore.getState().byId[panel.fileId])
}

/**
 * 给还没有任何 override 的老面板补播种基线。
 * 已经有自己修改的面板不碰——那是用户的编辑，不能被基线覆盖。
 */
export function seedBakedOverrides(panelId: string): number {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel' || panel.overrides.length) return 0
  const baked = useAssetStore.getState().byId[panel.fileId]?.baked_overrides
  if (!baked?.length) return 0
  // 写回基线是存下来的 patches：身份原样（ADR 0083）
  updateObject<PanelObject>(
    panelId,
    hist('seedBaked'),
    (o) => {
      o.overrides = structuredClone(baked)
    },
    { overrides: 'restored' },
  )
  return baked.length
}

const isArtifactFailure = (error: unknown): boolean =>
  error instanceof ArtifactValidationError || (error instanceof EngineError && error.code === 'artifact_source_unavailable')

/**
 * PNG 采用失败的**唯一出口**（ADR 0139 PR1）。脚本真故障（`script_error` / `worker_timeout` / 渲染失败……）
 * 不是「采用被拒」，保持原来的错误 toast；采用被拒按 `classifyArtifactFailure` 分类：
 * - 明确拒绝（permanent / source_mismatch）：一句话 + 至多一个主按钮「重建为可编辑图」（有脚本时），`info` 色调——
 *   这不是意外错误；带 action 的 toast 常驻到用户处理；
 * - 可重试（retry）：一句话 + 「再试一次」，只有这一类才出现「再试」；
 * - 已采用面板的保存数据冲突 / 等用户选的背景：原文案原规则，`error` 色调，不加按钮。
 * toast 挂 `png.admit:<panelId>` 主人：采用成功 / 面板删除 / 切项目时撤掉。提醒只走浮动 toast，不往页面加横条。
 */
function reportAdmissionFailure(panel: PanelObject, error: unknown): void {
  if (!isArtifactFailure(error)) {
    // 脚本 / 渲染这一次没成：「再试一次」重做同一次进入编辑；后端明说重试没用（`retryable === false`）直接「发给我们看看」。
    // 点的时候那张图 / 排版 / 项目已不是当时的，就只收提示不重放
    const owner = pngAdmitOwner(panel.id)
    status(engineErrorMsg(error), 'error', {
      owner,
      action: replayOrFeedback({
        key: `admit:${panel.id}`,
        owner,
        label: msg('artifact.retryAdmission', undefined, 'errors'),
        retryable: !(error instanceof EngineError && error.retryable === false),
        same: sameTarget(panel),
        replay: () => enterElementEdit(panel.id),
      }),
    })
    return
  }
  showAdmissionFailure(panel, classifyArtifactFailure(error))
}

/** 采用请求被明确拒绝，而 `current()` 因文档无关变动失效时，这句拒绝说明是否仍该给用户 */
function refusalStillWorthShowing(attempt: number, panel: PanelObject, error: unknown, ownsContext: boolean): boolean {
  if (!ownsContext || !artifactEntryCurrent(attempt) || isAdoptedPanel(panel)) return false
  if (!(error instanceof EngineError) || error.code !== 'artifact_source_unavailable') return false
  if (!isDefiniteRefusal(classifyArtifactFailure(error).recoverability)) return false
  const now = findObject(panel.id)
  return now?.type === 'panel' && now.fileId === panel.fileId && !isAdoptedPanel(now)
}

function showAdmissionFailure(panel: PanelObject, failure: ArtifactFailure): void {
  const ui = useUiStore.getState()
  const owner = pngAdmitOwner(panel.id)
  const message = msg(failure.messageKey, undefined, 'errors')
  if (failure.recoverability === 'retry') {
    ui.setStatus(message, 'error', {
      owner,
      action: {
        label: msg('artifact.retryAdmission', undefined, 'errors'),
        run: () => {
          useUiStore.getState().clearStatusOwnedBy(owner)
          void enterElementEdit(panel.id)
        },
      },
    })
  } else if (isDefiniteRefusal(failure.recoverability)) {
    // `not_untouched` 是本地前置判定（已有编辑 / 写回基线），不是采用能力问题：重画一张新图不是它的出路
    const rebuild = panel.script && failure.reason !== 'not_untouched'
    ui.setStatus(message, 'info', {
      owner,
      ...(rebuild
        ? {
            action: {
              label: msg('artifact.rebuildEditable', undefined, 'errors'),
              // 只发意图：执行者由 `pngRebuild` 登记（直接 import 会让重建链路经 workspace 回到本模块成环）
              run: () => runPngRebuild(panel.id),
            },
          }
        : {}),
    })
  } else if (failure.recoverability === 'needs_review') {
    // 来源驱动面板的确认失效：编辑保留、不自动换基，出路只有「重新对照确认」
    const reviewOwner = sourceReviewOwner(panel.id)
    ui.setStatus(message, 'info', {
      owner: reviewOwner,
      action: {
        label: msg('artifact.reviewReconstruction', undefined, 'errors'),
        run: () => {
          useUiStore.getState().clearStatusOwnedBy(reviewOwner)
          void reviewSourceBackedPanel(panel.id)
        },
      },
    })
  } else {
    status(message, 'error')
  }
}

/**
 * 进入图内编辑的统一入口：先补基线再进编辑态，避免双击回到脚本原始状态。
 *
 * `leftTab`：宽屏下左栏默认顺手切到元素树（`'elements'`）；从问题面板定位
 * 进来时传 `'keep'`——那份清单就是用户此刻的导航，切走它等于每定位一条都要
 * 重新打开问题面板（审计 T09）。
 */
/**
 * 准入一张 PNG 源图（ADR 0139）。`redraw`：用户点的是「用脚本重画」（T-005）而不是进图内编辑——
 * 准入与对照确认完全相同，成功后不进编辑，来源驱动采用的面板记 `showsRedraw`（零编辑也显示重画）。
 */
/**
 * 同一张 PNG、同一时刻的「进图内编辑」只发一次准入（QA-WIN-22）。
 *
 * 一次按键可能经两条入口各调一次 `enterElementEdit`（Windows 桌面上实测两次请求相隔 4 ms）。两路并发准入时，
 * 第一路被拒会关掉 workerd 会话，第二路在同一会话上拿到 `unknown_session`，被换成可重试的 `source_changed`——
 * 而后一路又让前一路的尝试作废，于是界面只剩一句没有出路的「源文件已变化」，丢了「重建为可编辑图」。
 * 这里在**状态完全没变**（项目、渲染纪元、文档 / 撤销栈、画布、选区、这块面板）时复用在飞的那一次；
 * 任何一项变了就照旧新开一次，不把过时的结果交给用户的新动作。
 */
const inflightPngEntry = new Map<string, { promise: Promise<boolean>; leftTab: 'elements' | 'keep'; same: () => boolean }>()

function admitPngEntrySingleFlight(panel: PanelObject, leftTab: 'elements' | 'keep'): Promise<boolean> {
  const prev = inflightPngEntry.get(panel.id)
  if (prev && prev.leftTab === leftTab && prev.same()) return prev.promise
  const promise = admitPngEntry(panel, leftTab).finally(() => {
    if (inflightPngEntry.get(panel.id)?.promise === promise) inflightPngEntry.delete(panel.id)
  })
  // 在 admitPngEntry 同步段（收尾手势等）跑完之后取状态：第二次调用比的是第一次真正发请求时的那一刻
  const started = useDocumentStore.getState()
  const epoch = renderEpoch()
  const pj = currentProjectId()
  const selection = useSelectionStore.getState().ids
  const snapshot = JSON.stringify(findObject(panel.id))
  const same = () => {
    const now = useDocumentStore.getState()
    // 在飞的那次尝试被别处撤销（如问题面板跳到页面级问题时 `cancelArtifactEntry`）就不复用：它会返回 false 而什么都不做
    return artifactEntryPending(panel.id) && renderEpoch() === epoch && currentProjectId() === pj && useSelectionStore.getState().ids === selection &&
      now.documentId === started.documentId && now.loadSeq === started.loadSeq &&
      now.activeCanvasId === started.activeCanvasId && now.doc === started.doc &&
      now.past === started.past && now.future === started.future && !now.txn &&
      JSON.stringify(findObject(panel.id)) === snapshot
  }
  inflightPngEntry.set(panel.id, { promise, leftTab, same })
  return promise
}

/** 这块面板重画时跑的脚本（与 `script.input_requested` 的 `script` 同一口径） */
const renderedScript = (panel: PanelObject) => panel.script ?? useAssetStore.getState().byId[panel.fileId]?.script

/**
 * 后台 PNG 准入 / 重画核对等待期间监听新打开的模态对话框（如导出、设置、样式）。
 * 一旦用户在异步渲染完成前打开了新模态，本次尝试按上下文失效静默让位：
 * 不把对照确认框压到当前对话框之上，也不因为让位而弹出误导性的拒绝提示。
 * 自身即将打开对照框或环境确认框前调用 `enterOwnDialog()` 豁免。
 * 本次渲染的脚本 `input()` / `getpass()` 弹出的输入框（ADR 0099，经 SSE 打开）也是自己的框；
 * 别的脚本（或 native 会话）的问照样让位，包括同一个框里队首换成了它。
 */
function watchDialogInterruption(script: string | null | undefined, onInterrupt?: () => void) {
  let prevOpen = useDialogLayerStore.getState().open
  let ownDialog = false
  let interrupted = false
  const askedBefore = new Set(useScriptInputStore.getState().queue.map((q) => q.id))
  const ownQuestion = () => {
    const head = useScriptInputStore.getState().queue[0]
    return !!head && !head.native && head.script === script
  }
  const interrupt = () => {
    if (ownDialog || interrupted) return
    interrupted = true
    onInterrupt?.()
  }
  const check = () => {
    const { open, tag } = useDialogLayerStore.getState()
    if (open > prevOpen && !(tag === 'script-input' && ownQuestion())) interrupt()
    prevOpen = open
  }
  const unsubscribeDialogs = useDialogLayerStore.subscribe(check)
  // 输入框开着时队首换人不会重新登记模态，另看队列
  const unsubscribeQuestions = useScriptInputStore.subscribe(({ queue, presenters }) => {
    if (queue[0] && !presenters.length && !askedBefore.has(queue[0].id) && !ownQuestion()) interrupt()
  })
  return {
    ok: () => {
      check()
      return !interrupted
    },
    enterOwnDialog: () => { ownDialog = true },
    dispose: () => { unsubscribeDialogs(); unsubscribeQuestions() },
  }
}

async function admitPngEntry(panel: PanelObject, leftTab: 'elements' | 'keep', redraw = false): Promise<boolean> {
  finishActiveGesture()
  const initial = useDocumentStore.getState()
  let epoch = renderEpoch()
  const pj = currentProjectId()
  const snapshot = JSON.stringify(panel)
  const selection = useSelectionStore.getState().ids
  const attempt = beginArtifactEntry(panel)
  let awaitingEnvironment = false
  const dialogGuard = watchDialogInterruption(renderedScript(panel), () => {
    if (artifactEntryCurrent(attempt)) cancelArtifactEntry()
  })
  const ownsRenderContext = () => renderEpoch() === epoch && currentProjectId() === pj
  const current = () => {
    const now = useDocumentStore.getState()
    return artifactEntryCurrent(attempt) && dialogGuard.ok() && ownsRenderContext() && useSelectionStore.getState().ids === selection &&
      now.documentId === initial.documentId && now.loadSeq === initial.loadSeq &&
      now.activeCanvasId === initial.activeCanvasId && now.doc === initial.doc &&
      now.past === initial.past && now.future === initial.future && !now.txn &&
      JSON.stringify(findObject(panel.id)) === snapshot
  }
  try {
    const eligible = () => {
      const style = useDocumentStore.getState().doc.style
      // 只在用户明确要求重新生成时核对更新过的脚本。进编辑、自动补画、导出前
      // 的精确采用仍不能把已跟踪的文件当成原件。途中再变更由 markStale 撤销这次核对。
      return (!style || style.detached) && !hasPendingStyleWork(panel) &&
        (redraw || !useRenderStore.getState().tracked[panel.fileId]) &&
        !(useAssetStore.getState().byId[panel.fileId]?.baked_overrides?.length) && !engineTransport()
    }
    if (!current()) return false
    const adopted = isAdoptedPanel(panel)
    const fields = artifactRequestFields(panel)
    if (!adopted && (!eligible() || panel.overrides.length)) {
      throw new ArtifactValidationError('not_untouched')
    }
    if (engineTransport()) throw new ArtifactValidationError('unsupported_render_state')
    // 严格策略（精确）永远先试；只有它被拒、且原因是「像素证据拿不到」时才转来源驱动（ADR 0139 §四）
    let strictRefusal: unknown = null
    const res = await trackDirectRender(panel.fileId, async () => {
      if (adopted) return engineRender(panel.fileId, [], fields)
      try {
        return await engineRender(panel.fileId, [], { source_policy: FIGSIZE_SOURCE_POLICY })
      } catch (refusal) {
        if (!(refusal instanceof EngineError) || refusal.code !== 'artifact_source_unavailable' ||
            !sourceBackedEligible(classifyArtifactFailure(refusal).reason)) throw refusal
        strictRefusal = refusal
        // 开关关着（默认）：不尝试新策略，原样走 PR1 的失败出路
        if (!(await fetchScriptBackedEnabled())) throw refusal
        if (!current()) return null
        try {
          // 开关刚被关掉的竞态：后端在执行任何东西之前就回 `policy_disabled`，同样当作没有这条路
          return await engineRender(panel.fileId, [], { source_policy: SCRIPT_BACKED_SOURCE_POLICY })
        } catch (second) {
          if (classifyArtifactFailure(second).reason === 'policy_disabled') throw refusal
          throw second
        }
      }
    })
    if (!res) return false
    if (!current()) return false
    if (!adopted && !eligible()) return false
    const [w, h] = res.manifest.size_mm
    if (![w, h].every(n => Number.isFinite(n) && n > 0)) throw new ArtifactValidationError('unsupported_response')
    const guardNow = adoptionGuardOf(panel)
    if (strictRefusal || (guardNow && 'policy' in guardNow)) {
      const verdict = verdictFromResponse(res.source_backed)
      const source = verifiedSource(res.artifact_source, panel.fileId, SCRIPT_BACKED_SOURCE_POLICY, guardNow ?? undefined)
      if (!adopted) {
        let confirmedAt: string | undefined
        let shownVerdict = verdict
        if (verdict.status === 'needs_confirmation') {
          // 差异要用户亲眼对照过才算数；取消 = 什么都不写，回到 PR1 的失败出路
          const review = await reviewReconstruction({
            mode: 'adopt', panel, fileId: panel.fileId, source, verdict, still: current,
            onBeforeAsk: dialogGuard.enterOwnDialog,
          })
          if (!current() || !eligible()) return false
          if (!review.confirmed) {
            reportAdmissionFailure(panel, strictRefusal)
            return false
          }
          confirmedAt = new Date().toISOString()
          shownVerdict = review.verdict // 写的是用户亲眼看到的那一份，不是第一次 render 的
        }
        const guard = sourceBackedGuard(source, shownVerdict, confirmedAt)
        commit(msg(confirmedAt ? 'artifact.adoptReconstructed' : 'artifact.adoptFrame', undefined, 'errors'), d => {
          const p = d.objects.find(o => o.id === panel.id) as PanelObject
          p.overrides = [structuredClone(LEGACY_FRAME_OVERRIDE)]
          p.sourceBackedFigure = guard
          if (redraw) p.showsRedraw = true
          p.nativeW = w
          p.nativeH = h
        })
      } else {
        // 重开 / 再次进入：重画摘要若与确认过的不同，确认作废——不自动换基，重新对照
        const settled = await settleReconstruction(panel, source, verdict, current, dialogGuard.enterOwnDialog)
        if (settled === 'cancelled') {
          if (current()) notifyReconstructionPanel(panel.fileId, guardNow as SourceBackedFigure, 'reconstruction_changed')
          return false
        }
        if (settled === 'stale') return false
        const now = findObject(panel.id)
        if (redraw && now?.type === 'panel' && !now.showsRedraw) {
          commit(msg('artifact.showRedraw', undefined, 'errors'), d => {
            const p = d.objects.find(o => o.id === panel.id) as PanelObject
            p.showsRedraw = true
          })
        }
      }
    } else {
      const guard = validationFromSource(res.artifact_source, panel.fileId, panel.artifactValidation)
      if (!adopted) {
        commit(msg('artifact.adoptFrame', undefined, 'errors'), d => {
          const p = d.objects.find(o => o.id === panel.id) as PanelObject
          p.overrides = [structuredClone(LEGACY_FRAME_OVERRIDE)]
          p.artifactValidation = guard
          p.nativeW = w
          p.nativeH = h
        })
      }
    }
    // 采用成功：这张图之前被拒的 toast 与会话记忆都不再成立
    useUiStore.getState().clearStatusOwnedBy(pngAdmitOwner(panel.id))
    usePngAdmissionMemory.getState().forget(panel.fileId)
    if (redraw) {
      status(msg('artifact.redrawn', undefined, 'errors'), 'done')
      return true
    }
    return finishElementEntry(panel.id, leftTab)
  } catch (error) {
    if (current() && error instanceof EngineError &&
        (error.confirmation || error.dependencyPreparation || error.missingInput)) {
      // PNG admission runs before there is a render-store error entry. Hand its gates to the
      // same dialogs, then revalidate the source after the answer without tracking a legacy render.
      awaitingEnvironment = true
      dialogGuard.enterOwnDialog()
      deferArtifactEntry(attempt, (renderEpochChange) => {
        // Remapping data invalidates existing renders before retrying. Accept only that exact
        // transition; a prior project/render change must still discard this edit intent.
        if (renderEpochChange?.from === epoch) epoch = renderEpochChange.to
        if (current()) {
          // An SSE may arrive before pointAtData returns. Retire only this answered gate so
          // validation can ask about another missing file without its offer being dropped.
          const env = useEnvStore.getState()
          if (error.missingInput && env.missingInput === error.missingInput) env.dismissMissingInput()
          void admitPngEntry(panel, leftTab, redraw)
        }
      })
      const env = useEnvStore.getState()
      if (error.confirmation) env.requestWorkdirConfirmation(error.confirmation, pj)
      if (error.dependencyPreparation) env.requestDependencyPreparation(error.dependencyPreparation, pj)
      if (error.missingInput) env.requestMissingInput(error.missingInput, pj)
      return false
    }
    const adoptedGuard = adoptionGuardOf(panel)
    if (ownsRenderContext() && adoptedGuard &&
        (error instanceof ArtifactValidationError || (error instanceof EngineError && error.code === 'artifact_source_unavailable'))) {
      rejectArtifactRenders(panel.fileId, adoptedGuard, error, renderKeyOf(panel))
    }
    if (ownsRenderContext() && !isAdoptedPanel(panel) && error instanceof EngineError &&
        error.code === 'artifact_source_unavailable') {
      // 后端明确拒绝（脚本已经为此跑过一遍）：记下，同一张 PNG 再点「进入编辑」不再重跑
      usePngAdmissionMemory.getState().remember(panel.fileId, classifyArtifactFailure(error))
    }
    if (current()) reportAdmissionFailure(panel, error)
    else if (refusalStillWorthShowing(attempt, panel, error, ownsRenderContext())) {
      // 等回应期间文档发生了与这次进入无关的变动（冷重开后的补渲染、派生更新等）：采用本身不能再提交，
      // 但「被明确拒绝」这句话和出路仍然成立。记忆已写，不补这一句就是第一次点只剩 SSE 的通用报错、
      // 第二次点才见到原因与「重建为可编辑图」（QA-WIN-53）
      showAdmissionFailure(panel, classifyArtifactFailure(error))
    }
    return false
  } finally {
    dialogGuard.dispose()
    if (artifactEntryCurrent(attempt) && !awaitingEnvironment) cancelArtifactEntry()
  }
}

/* ------------------------- 来源驱动采用：对照确认 -------------------------- */

const REVIEW_BUCKET = 1600

interface ReviewArgs {
  mode: 'adopt' | 'changed'
  panel: PanelObject
  fileId: string
  source: { bytesSha256: string; sizeBytes: number }
  verdict: SourceBackedVerdict
  /** 取到图之后、打开对话框之前再核一次：发起时的上下文还在不在 */
  still: () => boolean
  /** 即将打开对照确认框前的回调（通知模态让位守卫豁免自身弹窗） */
  onBeforeAsk?: () => void
}

/**
 * 打开「对照确认」：左原 PNG（磁盘原像素）、右重画。返回用户是否确认。
 * 任何一步失败（取不到重画图、上下文已变）都按「没确认」处理——**不写任何东西**。
 */
async function reviewReconstruction(a: ReviewArgs): Promise<{ confirmed: boolean; verdict: SourceBackedVerdict }> {
  const no = { confirmed: false, verdict: a.verdict }
  let reconstructionSrc: string
  let shown: SourceBackedVerdict
  try {
    const snap = await enginePreviewPngSnapshot(a.fileId, [], REVIEW_BUCKET, undefined, {
      source_policy: SCRIPT_BACKED_SOURCE_POLICY,
      expected_source: { bytes_sha256: a.source.bytesSha256, size_bytes: a.source.sizeBytes },
    })
    reconstructionSrc = snap.url
    // 确认绑定的是**显示给用户的这一份**：摘要 / 状态 / 度量都取这次响应的，不沿用第一次 render 的
    shown = verdictFromResponse(snap.sourceBacked)
  } catch {
    if (a.still()) {
      // 对照图没取到：「再试一次」重新进同一个核对（采用 = 重新进图内编辑；换基 = 重新对照确认）。
      // 点的时候这张图 / 排版已不是当时的就只收提示；重试又失败换成「发给我们看看」
      const owner = a.mode === 'adopt' ? pngAdmitOwner(a.panel.id) : sourceReviewOwner(a.panel.id)
      status(msg('artifact.rebuildFailed', undefined, 'errors'), 'error', {
        owner,
        action: replayOrFeedback({
          key: `review:${a.mode}:${a.panel.id}`,
          owner,
          label: msg('artifact.retryAdmission', undefined, 'errors'),
          same: sameTarget(a.panel),
          replay: () => (a.mode === 'adopt' ? enterElementEdit(a.panel.id) : reviewSourceBackedPanel(a.panel.id)),
        }),
      })
    }
    return no
  }
  if (!a.still()) return no
  const originalSrc = panelSrc(a.fileId, 'raster', REVIEW_BUCKET, useAssetStore.getState().byId[a.fileId]?.mtime)
  if (!originalSrc) return no
  a.onBeforeAsk?.()
  const confirmed = await useSourceBackedReview.getState().ask({
    mode: a.mode, panelId: a.panel.id, fileId: a.fileId, verdict: shown, originalSrc, reconstructionSrc,
  })
  return { confirmed, verdict: shown }
}

type Settled = 'unchanged' | 'updated' | 'cancelled' | 'stale'

/**
 * 已采用的来源驱动面板重新核对重画摘要（进入编辑 / 「重新对照确认」）：
 * - 与确认过的相同：什么都不做；
 * - 都是 `exact`（逐像素等于原件，字节摘要因元数据不同而变）：无可对照的差异，静默更新摘要；
 * - 其余：确认作废，**不自动换基**——打开对照，确认才更新 guard（一次提交，编辑原样保留），取消什么都不写。
 */
async function settleReconstruction(
  panel: PanelObject,
  source: { sourceId: string; bytesSha256: string; sizeBytes: number },
  verdict: SourceBackedVerdict,
  still: () => boolean,
  onBeforeAsk?: () => void,
): Promise<Settled> {
  const old = panel.sourceBackedFigure
  if (!old) return 'stale'
  if (old.reconstructionSha256 === verdict.reconstructionSha256) return 'unchanged'
  let confirmedAt: string | undefined
  if (!(old.status === 'exact' && verdict.status === 'exact')) {
    const review = await reviewReconstruction({ mode: 'changed', panel, fileId: panel.fileId, source, verdict, still, onBeforeAsk })
    if (!review.confirmed) return still() ? 'cancelled' : 'stale'
    confirmedAt = new Date().toISOString()
    verdict = review.verdict // 确认绑定显示给用户的那一份
  }
  if (!still()) return 'stale'
  const guard = sourceBackedGuard(source, verdict, confirmedAt)
  commit(msg(confirmedAt ? 'artifact.adoptReconstructed' : 'artifact.refreshReconstruction', undefined, 'errors'), d => {
    const p = d.objects.find(o => o.id === panel.id) as PanelObject
    p.sourceBackedFigure = guard
  })
  useUiStore.getState().clearStatusOwnedBy(sourceReviewOwner(panel.id))
  return 'updated'
}

/**
 * 「重新对照确认」（渲染被 `reconstruction_changed` 拒绝后的唯一出路）：零编辑重画一次拿到新摘要，
 * 走同一个对照；确认后更新 guard 并重发渲染。编辑始终保留。
 */
export async function reviewSourceBackedPanel(panelId: string): Promise<boolean> {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel' || adoptionOf(panel).kind !== 'source' || artifactValidationIssue(panel)) return false
  finishActiveGesture()
  const initial = useDocumentStore.getState()
  const epoch = renderEpoch()
  const pj = currentProjectId()
  const snapshot = JSON.stringify(panel)
  const dialogGuard = watchDialogInterruption(renderedScript(panel))
  const still = () => {
    const now = useDocumentStore.getState()
    return dialogGuard.ok() && renderEpoch() === epoch && currentProjectId() === pj && now.documentId === initial.documentId &&
      now.loadSeq === initial.loadSeq && now.activeCanvasId === initial.activeCanvasId && !now.txn &&
      JSON.stringify(findObject(panelId)) === snapshot
  }
  try {
    // 零编辑的重画只为拿摘要与差异度量：patches [] 不需要确认摘要，也不会带着编辑跑
    const res = await trackDirectRender(
      panel.fileId,
      () => engineRender(panel.fileId, [], artifactRequestFields({ ...panel, overrides: [structuredClone(LEGACY_FRAME_OVERRIDE)] })),
    )
    if (!still()) return false
    const guard = panel.sourceBackedFigure!
    const source = verifiedSource(res.artifact_source, panel.fileId, SCRIPT_BACKED_SOURCE_POLICY, guard)
    const verdict = verdictFromResponse(res.source_backed)
    // 点到的实例若摘要已经是最新的（同一 PNG 的另一个实例已重新确认过），真正过期的是同源的另一个实例：对准它
    let target = panel
    if (guard.reconstructionSha256 === verdict.reconstructionSha256) {
      const st = useDocumentStore.getState()
      for (const objects of [st.doc.objects, ...st.canvases.map((c) => c.objects)]) {
        const stale = objects.find((o): o is PanelObject => o.type === 'panel' && o.id !== panelId && o.fileId === panel.fileId &&
          o.sourceBackedFigure?.bytesSha256 === guard.bytesSha256 && !artifactValidationIssue(o) &&
          o.sourceBackedFigure.reconstructionSha256 !== verdict.reconstructionSha256)
        if (stale) { target = stale; break }
      }
    }
    const settled = await settleReconstruction(target, source, verdict, still, dialogGuard.enterOwnDialog)
    if (settled === 'updated') {
      const fresh = findObject(target.id)
      if (fresh?.type === 'panel') requestRender(fresh, true)
    }
    return settled === 'updated' || settled === 'unchanged'
  } catch (error) {
    if (still()) reportAdmissionFailure(panel, error)
    return false
  } finally {
    dialogGuard.dispose()
  }
}
registerSourceBackedReviewRunner(reviewSourceBackedPanel)

/**
 * 确认失效的一句话 + 「重新对照确认」：命中的是同一文件、同一份来源身份的来源驱动面板。
 * 渲染被拒（`renderStore.rejectArtifactRenders`）经 `sourceBackedReview` 登记的通道来到这里。
 */
function notifyReconstructionPanel(fileId: string, guard: AdoptionGuard, reason: unknown): void {
  if (!('policy' in guard)) return
  const failure = classifyArtifactReason(reason)
  if (failure.recoverability !== 'needs_review') return
  const s = useDocumentStore.getState()
  for (const objects of [s.doc.objects, ...s.canvases.map((c) => c.objects)]) {
    // 失败的那份 guard 对得上的实例优先（渲染路径带的就是它自己的 guard）；导出一类整批失败时退到同源的任一实例，
    // 真正过期的那个由「重新对照确认」比对当前重画后再选（见 reviewSourceBackedPanel）
    const same = objects.filter((o) => o.type === 'panel' && o.fileId === fileId && o.sourceBackedFigure?.bytesSha256 === guard.bytesSha256)
    const hit = same.find((o) => o.type === 'panel' && o.sourceBackedFigure?.reconstructionSha256 === guard.reconstructionSha256) ?? same[0]
    if (!hit) continue
    if (hit?.type !== 'panel') continue
    const owner = sourceReviewOwner(hit.id)
    useUiStore.getState().setStatus(msg(failure.messageKey, undefined, 'errors'), 'info', {
      owner,
      action: {
        label: msg('artifact.reviewReconstruction', undefined, 'errors'),
        run: () => {
          useUiStore.getState().clearStatusOwnedBy(owner)
          runSourceBackedReview(hit.id)
        },
      },
    })
    return
  }
}
registerReconstructionNotifier(notifyReconstructionPanel)

/**
 * 没动过的 PNG 面板 → 换成同一张图的矢量主文件（ADR 0184 §二）。只在不会挪动画面的情形换：
 * 没裁剪、没旋转、没翻转；外框左上角与宽度不变，高度按主文件的宽高比（差 ≤1% 时原样保留）。
 * 换了回 true；任何一条不满足回 false，调用方照旧走位图采用。
 */
function swapToVectorPrimary(panel: PanelObject): boolean {
  if (panel.crop || panel.rotation || panel.flipH || panel.flipV) return false
  const primary = vectorPrimaryFor(panel.fileId, useAssetStore.getState().panels)
  if (!primary || !(primary.native_w_mm > 0) || !(primary.native_h_mm > 0)) return false
  const ratio = primary.native_h_mm / primary.native_w_mm
  const h = Math.abs(panel.h / panel.w - ratio) <= 0.01 * ratio ? panel.h : panel.w * ratio
  commit(hist('useVectorPrimary', { name: panel.name ?? primary.name }), (d) => {
    const o = d.objects.find((x) => x.id === panel.id)
    if (o?.type !== 'panel') return
    o.fileId = primary.id
    o.fileKind = primary.kind
    o.nativeW = primary.native_w_mm
    o.nativeH = primary.native_h_mm
    delete o.pxW
    delete o.pxH
    delete o.rasterKind // 换了图，用户的图类确认不再适用（ADR 0227）
    if (primary.px_w) o.pxW = primary.px_w
    if (primary.px_h) o.pxH = primary.px_h
    o.script = primary.script ?? o.script ?? null
    o.figureFrame = FIGURE_FRAME_VERSION
    o.h = h
  })
  useAssetStore.getState().markUsed(primary.id)
  return true
}

/**
 * 画布角标「用脚本重画」（T-005，ADR 0139 修订 2026-11-24）：有脚本、零编辑的位图原件，由用户点了才重画。
 *
 * 与进图内编辑同一套准入（矢量主文件 → 精确 → 来源驱动 + 对照确认），成功后不进编辑：
 * 换成矢量主文件 / 精确采用的面板本来就显示引擎图；来源驱动采用的面板记 `showsRedraw`，零编辑也显示那份重画。
 * 于是画布显示、画布导出、原图导出是同一份重画。每一步都是可撤销的提交；撤销回到原像素。
 */
export function redrawWithScript(panelId: string): Promise<boolean> | boolean {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return false
  if (!redrawOffered(panel)) return false
  const issue = artifactValidationIssue(panel)
  if (issue) {
    status(engineErrorMsg(new ArtifactValidationError(issue)), 'error', { action: feedbackStatusAction() })
    return false
  }
  // 脚本已经变过，磁盘上的同名矢量主文件也可能还是旧图。
  if (!isAdoptedPanel(panel) && !useRenderStore.getState().tracked[panel.fileId] && swapToVectorPrimary(panel)) {
    status(msg('artifact.redrawn', undefined, 'errors'), 'done')
    return true
  }
  const refused = isAdoptedPanel(panel) ? null : pngRefusalOf(panel.fileId)
  if (refused) {
    showAdmissionFailure(panel, refused.failure)
    return false
  }
  return admitPngEntry(panel, 'keep', true)
}

/** 状态行「撤销」要走的唯一撤销入口（`runUndoRedo`）；它的模块反过来 import 本模块，由 `useKeyboard` 交进来 */
let redrawUndoRunner: (() => void) | null = null
export function setRedrawUndoRunner(run: () => void): void {
  redrawUndoRunner = run
}

/**
 * PDF 原件（用了 Type 3 / 有缺字）改由脚本重画：画布角标与导出结果里「重画并导出」是同一步（T-005 补充）。
 *
 * 只换 `pdfRedrawCandidate` 且字体事实说有问题（`redrawOffered`）的那几张；每张落一条不改任何东西的
 * `figure.frame = "savefig"`，全部在**一次**可撤销的提交里——撤销一下就都回到原件。不跑脚本、不改导出默认行为：
 * 用户点了才换。回换了的面板 id（一张都没换就不提交、不出提示）。
 */
export function redrawPdfOriginalsWithScript(
  panelIds: readonly string[],
  opts?: { auto?: boolean; openedEntry?: HistoryEntry },
  trial?: ReturnType<typeof beginCloseRedraw>['job'],
): string[] {
  // 用户动作触发的静默重画不替用户收手势：调用方已确认此刻没有进行中的手势（`autoRedrawPdfOriginals`）
  if (!opts?.auto) finishActiveGesture()
  const ids = panelIds.filter((id) => {
    const p = findObject(id)
    return p?.type === 'panel' && pdfRedrawCandidate(p) && redrawOffered(p, pdfFontFactsOf(p.fileId))
  })
  if (ids.length === 0) return []
  // 提示按原件的毛病说：全是缺字 / 没嵌入就说补齐字体，否则按 Type 3 说
  const missing = ids.every((id) => {
    const p = findObject(id)
    const problem = p?.type === 'panel' ? pdfFontProblem(pdfFontFactsOf(p.fileId)) : null
    return problem === 'pdfMissingGlyphs' || problem === 'pdfNotEmbedded'
  })
  const label = msg(missing ? 'artifact.showRedrawMissing' : 'artifact.showRedrawType3', undefined, 'errors')
  const recipe = (d: FigureDocument) => {
    for (const id of ids) {
      const o = d.objects.find((x) => x.id === id)
      if (o?.type === 'panel' && o.overrides.length === 0) o.overrides.push({ ...REDRAW_FRAME_OVERRIDE })
    }
  }
  // 自动重画落在「进单图编辑时新建面板」那一步之上：并进那一条历史（⌘Z 一次撤掉加图 + 重画，不先撤重画；#2736）。
  // 只在那一条仍是栈顶时成立；不成立（或图本来就在画布上）就照旧单独一步
  const before = useDocumentStore.getState()
  const amended = !!(opts?.auto && opts.openedEntry && before.amendLast(opts.openedEntry, recipe))
  if (!amended) commit(label, recipe)
  if (opts?.auto) {
    // 进单图编辑后台自动换的（用户没点任何按钮）：说一声，并给一步撤销。
    // 身份 = 来源文档 + 撤销栈顶那一条历史记录：只在两者都还是我们那一步时才撤（切了文档 / 用户又改了别的都不替他撤）；
    // 撤销走唯一入口 `runUndoRedo`（手势进行中的守卫在那里），由 `useKeyboard` 在模块加载时交进来
    const at = useDocumentStore.getState()
    noteAutomaticPdfRedraw(before, at, trial)
    const sourceDoc = at.documentId
    const entry = at.past.at(-1)
    status(msg('artifact.redrawnAuto', undefined, 'errors'), 'done', {
      background: true,
      action: {
        label: msg('artifact.undoRedraw', undefined, 'errors'),
        run: () => {
          const now = useDocumentStore.getState()
          if (now.documentId !== sourceDoc) return
          if (amended) {
            // 与 `runUndoRedo` 同一条让位：手势进行中不动文档
            if (useInteractionStore.getState().kind !== 'none') return
            // 重画并在加图那一步里，不能 pop 栈顶（会连图一起撤）：显式提交一步去掉那条记号。
            // 只去掉面板上仍是「原样那一条重画记号」的，用户之后改过 override 的不动
            const still = ids.filter((id) => {
              const o = now.doc.objects.find((x) => x.id === id)
              if (o?.type !== 'panel') return false
              // 项目默认的文字居中标记跟着重画一起来（ADR 0241），不算用户之后的改动；清掉重画记号后它自己撤
              const own = withoutProjectCentering(o.overrides)
              return own.length === 1 && isRedrawFrameOverride(own[0])
            })
            if (still.length === 0) return
            commit(msg('artifact.undoRedraw', undefined, 'errors'), (d) => {
              for (const id of still) {
                const o = d.objects.find((x) => x.id === id)
                if (o?.type === 'panel') o.overrides = []
              }
            })
            return
          }
          if (entry !== undefined && now.past.at(-1) === entry) redrawUndoRunner?.()
        },
      },
    })
  } else {
    status(msg(missing ? 'artifact.redrawnMissing' : 'artifact.redrawnType3', undefined, 'errors'), 'done')
  }
  return ids
}

/** 一张有脚本的 PDF 原件在导出前的处置（`prepareScriptedPdfOriginalsForRedraw`） */
export type PdfRedrawOutcome =
  /** 已换成脚本重画（一次可撤销的提交，画布与导出都是这一份） */
  | 'redrawn'
  /** 保留原件：先试画失败 / 读不出字体事实 / 文档在等待期间变了。读得出且没问题的 PDF 不进结果（本来就不重画） */
  | 'kept'

// 等待只发生在按下与单击判定之间。超时、取消、真正起拖都放弃，不重跑脚本。
async function plainTap(tap: Promise<boolean>, cancelled: Promise<void>) {
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    return await Promise.race([
      tap, cancelled,
      new Promise<false>(resolve => { timer = setTimeout(() => resolve(false), ENSURE_TIMEOUT_MS) }),
    ])
  } finally {
    clearTimeout(timer)
  }
}

/**
 * 画布 / 原图导出前，把「有脚本、零编辑、字体事实说用了 Type 3 或有缺字」的 PDF 原件默认换成脚本重画
 * （ADR 0139 修订 2026-12-08）：与画布角标「用脚本重画」是同一步（`redrawPdfOriginalsWithScript`，提交一条
 * `figure.frame = "savefig"`），所以是**可撤销的文档提交**、画布显示 == 导出，而不是只在导出请求里夹带的路由标志。
 *
 * 顺序：① 等这几张的字体事实（只读文件、记忆；超时 / 读不出 = 不重画）；② 对有问题的先**试画一次**
 * （`engineRender` 带同一条 override）——脚本跑不通的保留原件，不让一个必败的重画拖垮本来能成的导出
 * （与位图那条 `adoptBitmapForRedraw` 同一纪律）；③ 全部成功的并进**一次**提交。
 * 由用户按下导出触发（ADR 0013 §6），打开项目 / 打开对话框不执行脚本。
 */
export async function prepareScriptedPdfOriginalsForRedraw(
  panelIds: readonly string[],
  opts?: { auto?: boolean; openedEntry?: HistoryEntry },
): Promise<Record<string, PdfRedrawOutcome>> {
  const out: Record<string, PdfRedrawOutcome> = {}
  const auto = !!opts?.auto
  if (!auto) finishActiveGesture()
  if (engineTransport()) return out
  const candidates = panelIds.flatMap((id) => {
    const p = findObject(id)
    if (p?.type !== 'panel' || !pdfRedrawCandidate(p)) return []
    // 静默路径对「已有定论」的文件一次都不再试：缺字保留原件的、试画失败过的（`autoRedrawPdfOriginals` 的不重复）
    if (auto && (pdfRedrawHeld(p.fileId) || pdfRedrawSettled(p.fileId))) return []
    return [p]
  })
  if (candidates.length === 0) return out
  const initial = useDocumentStore.getState()
  const project = captureProjectEpoch(renderEpoch)
  // 首图返回后按它的实际图幅校正一次，才轮到后台试画。续接这一笔的确切
  // 前后版本，不按属性名猜测写入来源。其它编辑、切项目和撤销栈守卫不变。
  let expectedDoc = initial.doc
  const resized = (before: FigureDocument, after: FigureDocument) => {
    if (candidates.length === 1 && before === initial.doc) expectedDoc = after
  }
  const gesture = gestureVersion()
  const singleTap = () => auto && candidates.length === 1 ? pendingElementTap(candidates[0].id) : undefined
  const subject = (p: PanelObject) => ({
    owner: project, panelId: p.id, fileId: p.fileId, sourceKey: renderKeyOf(p),
  })
  const watches = auto ? candidates.map(p => watchUnqueuedTrial({ ...subject(p), resized })) : []
  let timer: ReturnType<typeof setTimeout> | undefined
  let cancelled = false
  try {
    const checked = await Promise.race([
      Promise.all([...new Set(candidates.map((p) => p.fileId))].map((f) => usePdfFontFacts.getState().ensure(f))),
      new Promise<void>((resolve) => { timer = setTimeout(resolve, ENSURE_TIMEOUT_MS) }),
      ...watches.map(w => w.cancelled),
    ])
    // 读字体超时或取消后不能借等待松手延长原来的期限。
    clearTimeout(timer)
    const tap = checked && singleTap()
    if (tap && !(await plainTap(tap, watches[0].cancelled))) cancelled = true
  } finally {
    clearTimeout(timer)
    // 字体完成和取消可能在同一轮到达。逐个解除登记，不让先兑现的 Promise 决定归属。
    for (const watch of watches) if (!watch.detach()) cancelled = true
  }
  if (cancelled) return out
  // 与进图内编辑 / 位图导出前重画同一套「这次结果还算数」：项目、渲染纪元、文档、撤销栈都没变
  const current = (phase?: 'receive') => {
    const now = useDocumentStore.getState()
    if (auto && (writesBlocked(false) || gestureVersion() !== gesture)) return false
    // 尚未判定的单击只允许收下回包。发请求、记缺字、提交前仍必须空闲。
    if (auto && useInteractionStore.getState().kind !== 'none' && !(phase === 'receive' && singleTap())) return false
    return project.still() &&
      now.documentId === initial.documentId && now.loadSeq === initial.loadSeq &&
      now.activeCanvasId === initial.activeCanvasId && now.doc === expectedDoc &&
      now.past === initial.past && now.future === initial.future && !now.txn
  }
  const problem = candidates.filter((p) => redrawOffered(p, pdfFontFactsOf(p.fileId)))
  const trial = auto && candidates.length === 1 && problem.length === 1
    ? beginCloseRedraw(() => current('receive')) : undefined
  try {
    const rendered: string[] = []
    let adopt: ((live: PanelObject) => void) | undefined
    // 同一份文件摆了几张就只试画一次（结果对这几张都一样）
    const tried = new Map<string, boolean>()
    for (const p of problem) {
      if (!current()) break
      if (!tried.has(p.fileId)) {
        try {
          // 试画和提交后的渲染必须使用同一份项目居中标记（ADR 0241，#3097）。
          const patches = withProjectCentering(p, [{ ...REDRAW_FRAME_OVERRIDE }])
          const res = auto
            ? await tryPdfRedraw(p, patches, initial.loadSeq, current, resized, candidates.length === 1)
            : await trackDirectRender(p.fileId, () => engineRender(p.fileId, patches))
          if (!res) continue
          const tap = singleTap()
          if (tap && 'fresh' in res && res.fresh) {
            // 此时已经交还 worker。等松手期间不锁队列，后来的真实编辑仍然可以抢先。
            const watch = watchUnqueuedTrial(subject(p))
            const tapped = await plainTap(tap, watch.cancelled)
            if (!watch.detach() || !tapped) continue
          }
          if (!current() || ('fresh' in res && res.fresh && !res.fresh())) continue
          // 缺字闸（体验报告 v3.1 2A）：试画「没抛错」不等于画对了——此刻的执行环境缺脚本要的字体时，
          // 重画出来是方框；把一张字形正确的原件换成它，比保留 Type 3 更糟。保留原件，角标说明原因
          if (manifestLosesGlyphs(res.manifest)) {
            // 先核这次结果还算数（项目 / 文档 / 撤销栈没变）再记 hold：否则切项目后同 fileId + mtime 会把旧项目的结果记到新项目上
            if (current()) usePdfFontFacts.getState().hold(p.fileId)
            tried.set(p.fileId, false)
          } else {
            tried.set(p.fileId, true)
            if ('adopt' in res) adopt = res.adopt
          }
        } catch {
          tried.set(p.fileId, false)
          // 静默路径：脚本跑不通就记下，同一份文件不再自动重跑（导出前那条每次导出都照旧试）
          if (auto && current()) usePdfFontFacts.getState().settle(p.fileId)
        }
      }
      if (tried.get(p.fileId)) rendered.push(p.id)
    }
    const redrawn = current() ? redrawPdfOriginalsWithScript(rendered, opts, trial?.job) : []
    if (adopt && redrawn.length === 1 && useDocumentStore.getState().loadSeq === initial.loadSeq) {
      const live = findObject(redrawn[0])
      if (live?.type === 'panel') adopt(live)
    }
    for (const p of problem) out[p.id] = redrawn.includes(p.id) ? 'redrawn' : 'kept'
    return out
  } finally {
    trial?.finish()
  }
}

/** 静默重画正在进行的文件（项目代际 + 身份键）：同一份文件的两次触发只跑一遍；切了项目就是另一代，旧项目还没回来的那次不挡新项目（复制出来的项目文件名与 mtime 可以一样） */
interface AutoRedraw {
  documentId: string
  loadSeq: number
  canvasId: string
  panelId: string
  done: Promise<boolean>
}
const autoRedrawInflight = new Map<string, AutoRedraw>()

function redrawKey(p: PanelObject): string | null {
  const facts = pdfFactsKey(p.fileId)
  return facts === null ? null : `${usePdfFontFacts.getState().epoch}\0${facts}`
}

/**
 * 只等用户已经启动的原件试画。另一个画布、同文件的另一张图、另一代项目都不算。
 * 回 true = 要等的试画都把结果写进了文档；false 不等于过期，调用方自己核对文档有没有被改过。
 */
export function pendingPdfRedraw(panels: readonly PanelObject[]): Promise<boolean> | undefined {
  if (!autoRedrawInflight.size) return
  const now = useDocumentStore.getState()
  const pending = new Set<Promise<boolean>>()
  for (const p of panels) {
    const key = redrawKey(p)
    const item = key && autoRedrawInflight.get(key)
    if (item && item.panelId === p.id && item.documentId === now.documentId &&
        item.loadSeq === now.loadSeq && item.canvasId === now.activeCanvasId) pending.add(item.done)
  }
  if (pending.size) return Promise.all(pending).then(results => results.every(Boolean))
}

/**
 * 用户的动作第一次让一张零编辑的 PDF 原件**真正渲染**时，原件是 Type 3 / 缺字的就在后台换成脚本重画
 * （体验报告 v3.1 2A；用户 2026-12-11：去掉左上角提示，开始渲染时自动完成转换）。无任何提示文字之外的界面：
 * 沿用既有的状态行「已用脚本重画」+「撤销」（`artifact.redrawnAuto`）。
 *
 * **挂在哪**：只挂在「用户动作 → 进图内编辑」的汇合点（`enterElementEdit`，`openFastEdit` 手动入口经它）。别处都不挂：
 * - `requestRender` / `syncEngine` 够不着「是不是用户动的手」——绑了样式的画布打开项目就会渲染，邻居 / 脚本变更也渲染；
 * - 用户写了 override 的动作（改图内元素、套样式 / 配色……）提交后面板已不是零编辑，本来就由引擎画、由引擎导出
 *   （`exportroute.wants_execution`），没有 Type 3 可换，也不需要再叠一条记号；
 * - 一键排版 / 贴字母只是读一遍 manifest，面板仍显示原件，导出前那一条（`prepareScriptedPdfOriginalsForRedraw`）照旧处理。
 *
 * 守住的事（ADR 0013 §6 打开零执行 + 写文档的让位）：
 * - 只读窗口 / 占位文档 / 进行中的手势 / 撤销栈上有可重做的步（提交会清掉 redo）：一律不跑脚本、不写文档，留给下一次用户动作；
 * - 试画失败、缺字（保留原件）：不出任何提示，也不重复——同一份文件同一项目代际只试一次（`pdfFontFacts.settled` / `held`）；
 * - 进编辑那一步自己新建了面板（`openedEntry`）：重画并进那条历史，⌘Z 一次撤掉整件事、redo 留得住；
 * - 试画期间文档 / 项目 / 撤销栈变了：整次作废（不提交，也不记成定论）。
 */
export function autoRedrawPdfOriginals(panelIds: readonly string[], opts?: { openedEntry?: HistoryEntry }): Promise<unknown> {
  if (engineTransport() || writesBlocked(false)) return Promise.resolve()
  const at = useDocumentStore.getState()
  if (at.txn || at.future.length > 0 || useInteractionStore.getState().kind !== 'none') return Promise.resolve()
  const ids: string[] = []
  const keys: string[] = []
  for (const id of panelIds) {
    const p = findObject(id)
    if (p?.type !== 'panel' || !pdfRedrawCandidate(p)) continue
    const key = redrawKey(p)
    if (key === null || autoRedrawInflight.has(key)) continue
    ids.push(id)
    keys.push(key)
  }
  if (ids.length === 0) return Promise.resolve()
  // 先登记再问字体。同步订阅者也只能等这一轮，不会启动第二轮。
  const project = captureProjectEpoch(renderEpoch)
  let finish!: (adopted: boolean) => void
  const done = new Promise<boolean>(resolve => { finish = resolve })
  keys.forEach((k, i) => autoRedrawInflight.set(k, {
    panelId: ids[i], documentId: at.documentId, loadSeq: at.loadSeq, canvasId: at.activeCanvasId, done,
  }))
  let adopted = false
  return prepareScriptedPdfOriginalsForRedraw(ids, { auto: true, openedEntry: opts?.openedEntry })
    .then(result => {
      adopted = ids.some(id => result[id] === 'redrawn')
      return result
    })
    .catch(() => undefined) // 静默失败保持原图
    .finally(() => {
      for (const k of keys) autoRedrawInflight.delete(k)
      // 换了项目的旧试画不算数；写进文档之前它自己已经核过文档和手势。
      finish(project.still() && adopted)
    })
}

export function enterElementEdit(
  panelId: string,
  {
    leftTab = 'elements',
    redraw = true,
    openedEntry,
  }: {
    leftTab?: 'elements' | 'keep'
    /** false = 程序化进入（恢复会话 / 补进待办的进入等，不是用户这一下动的手）：不触发 PDF 原件的静默重画 */
    redraw?: boolean
    /** 这次进入前刚新建面板的那条历史：静默重画并进它（`autoRedrawPdfOriginals`） */
    openedEntry?: HistoryEntry
  } = {},
) {
  finishActiveGesture()
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return false
  // 计算图表要先有「这一版已配对」的证据才许进图内编辑（模型本身不冒充已配对对象）
  if (panel.chart && !canEditPanel(panel)) return false
  // 历史 Figure 的来源是冻结的那一份：不经过当前文件的采用闸
  if (figureOriginFor(panel) !== undefined) return finishElementEntry(panelId, leftTab)
  const issue = artifactValidationIssue(panel)
  if (issue) {
    // 采用记录 / 图幅标记对不上：重试必然还是同一句，真做不了 →「发给我们看看」
    status(engineErrorMsg(new ArtifactValidationError(issue)), 'error', { action: feedbackStatusAction() })
    return false
  }
  // 同一张图有矢量主文件（ADR 0184 §二）：能不能改是图的属性，不看用户放的是哪个格式——
  // 没动过的 PNG 改从主文件进编辑，不再单独走位图采用。换源是一条可撤销的历史；条件不满足照旧。
  if (!isAdoptedPanel(panel) && isUnadoptedPngSource(panel) && swapToVectorPrimary(panel)) {
    return finishElementEntry(panelId, leftTab)
  }
  // Existing edited/baked PNG panels keep their established legacy semantics.
  const sourceEntry = isAdoptedPanel(panel) || isUnadoptedPngSource(panel)
  if (sourceEntry) {
    // 这张 PNG 本次会话里已被后端明确拒绝过：同一句话 + 同一出路，不再重跑脚本
    const refused = isAdoptedPanel(panel) ? null : pngRefusalOf(panel.fileId)
    if (refused) {
      showAdmissionFailure(panel, refused.failure)
      return false
    }
    return admitPngEntrySingleFlight(panel, leftTab)
  }
  const entered = finishElementEntry(panelId, leftTab)
  if (entered && redraw && pdfRedrawCandidate(panel)) void autoRedrawPdfOriginals([panelId], { openedEntry })
  if (panel.fileKind === 'raster' && /\.png$/i.test(panel.fileId) && panel.overrides.length) {
    status(engineErrorMsg(new ArtifactValidationError('not_untouched')), 'info')
  }
  return entered
}

/** 一张有脚本的位图在画布导出前的处置（`prepareScriptedBitmapsForRedraw`） */
export type BitmapRedrawOutcome =
  /** 换成了同一张图的矢量主文件（ADR 0184 §二） */
  | 'vector'
  /** 精确采用通过：脚本零编辑重画与磁盘原件逐像素相同，画布导出改由脚本重画 */
  | 'adopted'
  /** 保留原件：精确采用被拒（像素对不上、保存不唯一……）、要先在画布上处理环境，或本次会话已被拒过 */
  | 'kept'

/**
 * 画布导出前，把「有脚本、没动过、还没采用」的位图面板转成能由脚本重画的图（ADR 0139 修订 2026-11-24）。
 *
 * 只做两件不需要用户对照的事：有矢量主文件就换成它；否则只试**精确**策略（`selected-figsize-v1`，逐像素零差）。
 * 来源驱动策略（重画与原件有可见差异）在这里**一律不试**——差异要用户亲眼对照才算数（ADR 0139 §二），
 * 那些图保留原件，导出结果里如实提示。不进图内编辑、不弹环境对话框、不发 toast；每一项都是一次可撤销的提交。
 * 由用户按下导出触发（ADR 0013 §6：导出是「对这个面板动手了」），打开项目 / 打开对话框不执行。
 */
export async function prepareScriptedBitmapsForRedraw(panelIds: readonly string[]): Promise<Record<string, BitmapRedrawOutcome>> {
  const out: Record<string, BitmapRedrawOutcome> = {}
  for (const id of panelIds) {
    const panel = findObject(id)
    if (panel?.type !== 'panel') continue
    out[id] = await adoptBitmapForRedraw(panel)
  }
  return out
}

/**
 * 导出前只试精确策略；被「只挡精确」的理由（像素对不上 / 白名单）拒过的图，同一项目代际、同一磁盘身份内
 * 下次导出不再重跑脚本。它与 `usePngAdmissionMemory` 分开记：那份会挡住角标与进图内编辑，而这两条路
 * 仍该走到来源驱动的对照确认。
 */
const exactOnlyRefusedForExport = new Map<string, string>()
const exportRefusalKey = (fileId: string) => `${usePngAdmissionMemory.getState().epoch}:${pngIdentityOf(fileId)}`

async function adoptBitmapForRedraw(panel: PanelObject): Promise<BitmapRedrawOutcome> {
  finishActiveGesture()
  if (isAdoptedPanel(panel) || !isUnadoptedPngSource(panel) || engineTransport()) return 'kept'
  if (!useAssetStore.getState().byId[panel.fileId]?.script) return 'kept'
  if (pngRefusalOf(panel.fileId)) return 'kept'
  if (exactOnlyRefusedForExport.get(panel.fileId) === exportRefusalKey(panel.fileId)) return 'kept'
  // 必须在替换主文件之前判断，不能将预览中的 PNG 静默换成脚本更新前的 PDF。
  if (useRenderStore.getState().tracked[panel.fileId]) return 'kept'
  if (swapToVectorPrimary(panel)) return 'vector'
  const initial = useDocumentStore.getState()
  const epoch = renderEpoch()
  const pj = currentProjectId()
  const snapshot = JSON.stringify(panel)
  const eligible = () => {
    const style = useDocumentStore.getState().doc.style
    return (!style || style.detached) && !hasPendingStyleWork(panel) &&
      !useRenderStore.getState().tracked[panel.fileId] &&
      !(useAssetStore.getState().byId[panel.fileId]?.baked_overrides?.length)
  }
  // 与 admitPngEntry 同一套「这次结果还算数」：项目、渲染纪元、文档、撤销栈、这块面板本身都没变
  const current = () => {
    const now = useDocumentStore.getState()
    return renderEpoch() === epoch && currentProjectId() === pj &&
      now.documentId === initial.documentId && now.loadSeq === initial.loadSeq &&
      now.activeCanvasId === initial.activeCanvasId && now.doc === initial.doc &&
      now.past === initial.past && now.future === initial.future && !now.txn &&
      JSON.stringify(findObject(panel.id)) === snapshot
  }
  if (!eligible()) return 'kept'
  let res: Awaited<ReturnType<typeof engineRender>>
  try {
    res = await trackDirectRender(
      panel.fileId,
      () => engineRender(panel.fileId, [], { source_policy: FIGSIZE_SOURCE_POLICY }),
    )
  } catch (error) {
    if (renderEpoch() === epoch && currentProjectId() === pj && error instanceof EngineError &&
        error.code === 'artifact_source_unavailable') {
      // 与进图内编辑共用同一份会话记忆：脚本已为此跑过一遍，同一张图不再重跑。
      // 但这里只试了精确策略：只挡精确、仍可转来源驱动的拒绝（像素对不上 / 白名单）不能记，
      // 否则角标「用脚本重画」与进图内编辑都会被这条记忆挡住，永远到不了对照确认。
      const failure = classifyArtifactFailure(error)
      if (sourceBackedEligible(failure.reason)) exactOnlyRefusedForExport.set(panel.fileId, exportRefusalKey(panel.fileId))
      else usePngAdmissionMemory.getState().remember(panel.fileId, failure)
    }
    return 'kept'
  }
  if (!current() || !eligible()) return 'kept'
  const [w, h] = res.manifest.size_mm
  if (![w, h].every(n => Number.isFinite(n) && n > 0)) return 'kept'
  let guard: ReturnType<typeof validationFromSource>
  try {
    guard = validationFromSource(res.artifact_source, panel.fileId, panel.artifactValidation)
  } catch {
    return 'kept'
  }
  commit(msg('artifact.adoptFrame', undefined, 'errors'), d => {
    const p = d.objects.find(o => o.id === panel.id) as PanelObject
    p.overrides = [structuredClone(LEGACY_FRAME_OVERRIDE)]
    p.artifactValidation = guard
    p.nativeW = w
    p.nativeH = h
  })
  return 'adopted'
}

function finishElementEntry(panelId: string, leftTab: 'elements' | 'keep'): boolean {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return false
  const seeded = figureOriginFor(panel) !== undefined || isAdoptedPanel(panel) || panel.chart ? 0 : seedBakedOverrides(panelId)
  const ui = useUiStore.getState()
  ui.setElementPanel(panelId)
  // 历史 Figure / 计算图表：这一版的身份不在当前文件上，直接按它自己的 overrides 重画一次
  if (figureOriginFor(panel) !== undefined) requestRender(panel, true)
  else if (isAdoptedPanel(panel)) {
    const owner = useDocumentStore.getState()
    const epoch = renderEpoch()
    const pj = currentProjectId()
    rememberArtifactEdit(panel, () => {
      const now = useDocumentStore.getState()
      return renderEpoch() === epoch && currentProjectId() === pj && now.documentId === owner.documentId &&
        now.activeCanvasId === owner.activeCanvasId && now.loadSeq === owner.loadSeq
    })
    // Explicit re-entry also restores full-patch authority after a previous refusal.
    requestRender(panel, true)
  }
  // 匿名用量统计：**真的进了图内编辑流程**才算「打开一张图」，不是每次预览图
  // 请求。只发载体类型与「可不可参数化」——面板 id、文件名、stem、脚本名
  // 一个都不发（白名单里根本没有这些属性）。
  const opened = findObject(panelId)
  if (opened?.type === 'panel') {
    const asset = useAssetStore.getState().byId[opened.fileId]
    captureTelemetry('figure_opened', {
      asset_kind: asset?.kind === 'raster' ? 'raster' : 'pdf',
      editable: !!(opened.script ?? asset?.script),
    })
  }
  // 三栏布局下左栏顺手切到元素树；窄断点不动（左右互斥，抢掉属性页得不偿失）
  if (leftTab === 'elements' && ui.layout === 'wide' && ui.leftOpen && ui.leftTab !== 'elements') {
    ui.setLeftTab('elements')
  }
  // 焦点救援的接手者：左栏留在哪一页，就交给那一页的轨道入口
  const rail = leftTab === 'keep' ? ui.leftTab : 'elements'
  if (seeded) status(note('bakedSeeded', { count: seeded }), 'info')
  // 只说「进了图内编辑」；此刻是快速编辑还是画布排版，订阅方自己问 workspace store
  // （本模块只许 import 叶子 `store/workspaceStore`，不许 import `store/workspace`：那边已经 import 本模块，别绕成环）
  emitActivity({ kind: 'figure.element_edit_entered' })
  // **焦点救援**：调用方多半是一个自己会被卸载的控件（画布工具条上那个
  // 「编辑图内元素」按钮点完就没了）。焦点掉回 body 之后 WebKit 的 Tab 与
  // Shift+Tab 双向都不动，键盘用户就此困在页面里（macOS 桌面壳 = WKWebView）。
  // 交给左轨的「图内」入口——它一直在，而且正是键盘用户接下来要去的地方
  // （#37 要求的等价路径）。详见 `lib/focusRescue.ts` 的实测记录。
  rescueFocus(() => document.querySelector<HTMLElement>(`[data-rail="${rail}"]`))
  return true
}

/* ------------------------------ 论文样式应用 -------------------------------- */

/**
 * 把一份样式计划写进文档草稿（**只写，不开事务**——调用方在自己的那一次 `commit` 里调它）。
 *
 * 样式应用只有这一个写法（ADR 0081：应用 = 绑定，`store/styleBinding.ts` 是唯一调用方）：
 * override 按 (gid, prop) 原地换掉；画布文字**经属性能力层写**（`writeCanvasText`），
 * 不在这里手写第二遍 `bold ? … : …`——样式应用与手动编辑必须落成同一种形状，否则
 * 「应用样式之后再手动改一下」会得到两个不同的字段集合；页面尺寸与背景是样式的一部分，
 * 与其余项进同一条历史（`undefined` = 这份样式没管它，与「设成白色」是两个答案）。
 */
export function writeStylePlan(d: FigureDocument, plan: StylePlan, preset: StylePreset): void {
  for (const { panel, patches } of plan.panels) {
    if (!patches.length) continue
    const o = d.objects.find((x) => x.id === panel.id)
    if (o?.type !== 'panel') continue
    // 原地改值、只追加真正新的（与其它写入同一个 `upsertOverrides`）：override 数组的 JSON 就是
    // 渲染变体的键，先删后追加会让「语义相同的一组 override」换一个键、白渲染一次（Codex #547 P1）
    upsertOverrides(o, patches.map((p) => ({ gid: p.gid, prop: p.prop, value: p.value })))
  }
  const applyText = (obj: TextObject, st: StyleTextEntry) => {
    if (st.sizePt != null) writeCanvasText(obj, 'sizePt', st.sizePt)
    if (st.bold != null) writeCanvasText(obj, 'weight', st.bold ? 'bold' : 'normal')
    if (st.italic != null) writeCanvasText(obj, 'style', st.italic ? 'italic' : 'normal')
    if (st.color != null) writeCanvasText(obj, 'color', st.color)
    if (st.fontFamily != null) writeCanvasText(obj, 'fontFamily', st.fontFamily)
  }
  for (const id of plan.annotationIds) {
    const obj = d.objects.find((x) => x.id === id)
    if (obj?.type === 'text' && preset.annotation) applyText(obj, preset.annotation)
  }
  for (const id of plan.subLabelIds) {
    const obj = d.objects.find((x) => x.id === id)
    if (obj?.type === 'text' && preset.subLabel) applyText(obj, preset.subLabel)
  }
  if (plan.page) {
    d.page.w = clamp(plan.page.w, 10, 1000)
    d.page.h = clamp(plan.page.h, 10, 1000)
  }
  if (plan.background) d.page.bg = plan.background
}

/** 计划里动到的面板立刻重排一次渲染（写完文档之后调） */
export function renderStylePlan(plan: StylePlan): void {
  for (const { panel, patches } of plan.panels) {
    if (!patches.length) continue
    const next = findObject(panel.id)
    if (next?.type === 'panel') requestRender(next, true)
  }
}

/* ------------------------------ 结构化布局组 -------------------------------- */

export const layoutKindMsg = (kind: LayoutGroup['kind']): UiMessage =>
  msg(`layoutKind.${kind}`, undefined, 'workspace')

export const layoutKindLabel = (kind: LayoutGroup['kind']): string =>
  t(`layoutKind.${kind}`, { ns: 'workspace' })

export function findLayoutGroup(id: string | undefined): LayoutGroup | undefined {
  if (!id) return undefined
  return doc().layoutGroups?.find((g) => g.id === id)
}

/** 选区所属的布局组（成员任选其一即可） */
export function selectionLayoutGroup(): LayoutGroup | undefined {
  const sel = selectedObjects()
  const gid = sel.find((o) => o.groupId && findLayoutGroup(o.groupId))?.groupId
  return findLayoutGroup(gid)
}

/**
 * 把当前选区变成布局组：复用轻量成组（拖动任一成员即整组移动），
 * 在其上登记排布约束，随后立即按阅读顺序排一次。
 */
export function createLayoutGroup(kind: LayoutGroup['kind']) {
  const ids = useSelectionStore.getState().ids
  const objs = selectedObjects().filter((o) => !o.hidden)
  if (objs.length < 2) {
    status(note('needTwoForLayoutGroup'), 'info')
    return
  }
  const gid = newId('g')
  const ordered = readingOrder(objs)
  const group: LayoutGroup = {
    id: gid,
    kind,
    order: ordered.map((o) => o.id),
    gap: 4,
    cols:
      kind === 'grid'
        ? pageFitCols(
            ordered.map((o) => o.w),
            4,
            useDocumentStore.getState().doc.page,
          )
        : undefined,
    align: 'start',
    uniform: null,
  }
  commit(hist('createLayoutGroup', { kind: layoutKindMsg(kind) }), (d) => {
    for (const o of d.objects) if (ids.includes(o.id)) o.groupId = gid
    d.layoutGroups = [...(d.layoutGroups ?? []), group]
    applyReflowDraft(d, group, d.page)
  })
  status(note('layoutGroupCreated', { kind: layoutKindLabel(kind), count: objs.length }), 'done')
}

/** 在 immer draft 里就地重排（创建 / 参数修改 / 自动触发共用） */
function applyReflowDraft(
  d: FigureDocument,
  group: LayoutGroup,
  fitPage?: FigureDocument['page'],
): number {
  const patches = reflowPatches(d, group, fitPage)
  for (const p of patches) {
    const o = d.objects.find((x) => x.id === p.id)
    if (!o) continue
    o.x = p.x
    o.y = p.y
    if (p.w != null) o.w = p.w
    if (p.h != null) o.h = p.h
  }
  return patches.length
}

export function updateLayoutGroup(
  id: string,
  patch: Partial<Pick<LayoutGroup, 'kind' | 'gap' | 'cols' | 'align' | 'uniform'>>,
) {
  commit(hist('updateLayoutGroup'), (d) => {
    const g = d.layoutGroups?.find((x) => x.id === id)
    if (!g) return
    Object.assign(g, patch)
    applyReflowDraft(d, g)
  })
}

/** 手动「重新排列」：新成员、被挪开的成员都归位 */
export function reflowLayoutGroup(id: string) {
  const g = findLayoutGroup(id)
  if (!g) return
  commit(hist('reflowLayoutGroup'), (d) => {
    const gg = d.layoutGroups?.find((x) => x.id === id)
    if (gg) applyReflowDraft(d, gg)
  })
}

/** 解散布局组：成员位置保持现状，只移除约束与成组 */
export function dissolveLayoutGroup(id: string) {
  commit(hist('dissolveLayoutGroup'), (d) => {
    d.layoutGroups = (d.layoutGroups ?? []).filter((g) => g.id !== id)
    for (const o of d.objects) if (o.groupId === id) o.groupId = undefined
  })
  status(note('layoutGroupDissolved'), 'done')
}

export function toggleLayoutPinned(ids: string[]) {
  if (!ids.length) return
  const anyUnpinned = selectedObjects().some((o) => ids.includes(o.id) && !o.layoutPinned)
  updateObjects(ids, hist(anyUnpinned ? 'pinLayout' : 'unpinLayout'), (o) => {
    o.layoutPinned = anyUnpinned ? true : undefined
  })
}

/**
 * 一次 documentStore 变化在**历史平面**上是什么（自动重排按它决定跟不跟）。
 *
 * - `edit`：落了一条新历史——`commit`，或事务松手（`endTxn` 不换 doc 的引用，
 *   只能从栈上认）。事务收尾修正（`registerTxnFinalizer`）在 txn 还开着时写，
 *   不单独算一次编辑，它和松手那条历史是同一次 `edit`；
 * - `step`：撤销 / 重做（条目在 past 与 future 之间挪了一格，按**条目身份**认），
 *   以及栈变了却没有新条目的其它情形（撤销时丢弃坏条目）；
 * - `swap`：整体换了一份文档或画布（载入 / 切画布）；
 * - `off`：栈没动、doc 变了——`silent`（渲染同步补图幅、文字自适应高度）、
 *   `applyDerivedUpdate`、事务进行中的 `txnUpdate`；
 * - `none`：doc 与栈都没动（dirty / saveState 之类）。
 *
 * 以前只比 past / future 的**长度**：撤销过之后的新 commit（past +1、future 清零）
 * 被认成重做、不重排；`endTxn` 不换 doc 被早退整个漏掉；载入被当成编辑。
 */
type HistoryMove = 'edit' | 'step' | 'swap' | 'off' | 'none'

function historyMove(
  state: ReturnType<typeof useDocumentStore.getState>,
  prev: ReturnType<typeof useDocumentStore.getState>,
): HistoryMove {
  if (state.loadSeq !== prev.loadSeq || state.activeCanvasId !== prev.activeCanvasId) return 'swap'
  if (state.past === prev.past && state.future === prev.future) {
    return state.doc === prev.doc ? 'none' : 'off'
  }
  const last = state.past.at(-1)
  if (last && last === prev.future[0]) return 'step' // 重做：future 首位挪进 past
  if (last && !prev.past.includes(last)) return 'edit' // 新条目（commit / endTxn）
  return 'step' // 撤销：past 末位挪进 future；或丢弃坏条目
}

/**
 * 自动重排：订阅文档，成员**尺寸**变化（替换素材、改面板比例、等效缩放）后
 * 自动归位。位置变化不触发——手动拖动是用户显式意图。
 *
 * 只有**用户编辑**引起的尺寸变化触发，以及紧跟在用户编辑之后、由它引起的派生
 * 同步（改了图幅 override → 渲染回来 → `useEngineSync` silent 补图幅）。文档停在
 * 历史的某一格上时（撤销 / 重做 / 载入 / 切画布之后，下一次用户编辑之前）一律
 * 只记下尺寸、不重排：
 * - 撤销 / 重做本身触发的话，一撤销就被排回去，undo 形同虚设；
 * - 撤销 / 重做之后同步器 silent 补的那次图幅也不能触发——重排是一条 commit，
 *   它会清空 future，用户撤销一步之后重做就按不动了。那次尺寸变化的重排如果是
 *   用户做过的，它本来就在历史里（重做会把它原样放回来）；
 * - 载入 / 切画布之后重排会让打开一份文档就变脏、多一条用户没做过的历史，
 *   还会把用户手动拖开的成员排回去。
 * 防抖窗口（120 ms）里撤销掉的那次重排不会丢：记下作废那一刻最新的一条历史，重做
 * 一路放回到那一条时补排、进历史（#558 评审）。只重做到更早的一条不补：补排是一条
 * commit，会冲掉 future 里还没重做的新条目。
 * 代价：图幅在历史之外变过（#543 那种由收尾修正并进缩放条目的图幅同步被撤掉，同步器再补回
 * 新图幅）时，撤到的那一格组内排布可能不齐——那是历史之外的变化，要用户的
 * 「重新排列」来落一条历史，不由这里替用户往撤销栈里塞条目。
 */
export function startLayoutAutoReflow(): () => void {
  let timer: number | undefined
  const store = useDocumentStore
  const signatures = new Map<string, string>()
  const snapshot = (d: FigureDocument) => {
    signatures.clear()
    for (const g of d.layoutGroups ?? []) signatures.set(g.id, sizeSignature(d, g))
  }
  snapshot(store.getState().doc)
  // 文档停在历史的某一格上（不是用户刚编辑出来的状态）：订阅开始时是空白 / 载入态
  let resting = true
  // 待发的重排要排哪几个组（防抖到点前它还没落成 autoReflow 条目）
  let pendingGroups: string[] | null = null
  // 被撤销 / 换走作废掉的那次重排：作废那一刻 past 的**最新一条**，以及它要排的组。
  // 重做一路放回到这一条时补上——否则那一格永远停在「缩放完、重排没落」，历史里
  // 也没有一条重排可以重做。锚在最新一条而不是排上重排的那条：防抖窗口里可能又落了
  // 不改尺寸的编辑，只重做到前一条就补排的话，这次 commit 会把还在 future 里的新条目冲掉
  let cancelled: { anchor: HistoryEntry; groups: string[] } | null = null
  // 引发待发重排的那条用户编辑（改尺寸那一条）。到点时它仍是最后一条历史就把重排
  // 并进它：用户的一次改动与它触发的自动重排是一个撤销步，一次 ⌘Z 同时退回尺寸与
  // 位置（否则只退重排，尺寸还在，成员重叠，QA-WIN-38）。窗口里又落了别的编辑就不并
  let trigger: HistoryEntry | null = null
  // 并入重排时 amendLast 会让订阅回调再跑一遍：那是自己写的，不当用户编辑
  let amending = false

  const unsub = store.subscribe((state, prev) => {
    if (amending) return
    const move = historyMove(state, prev)
    if (move === 'none') return
    // 事务进行中不记尺寸：松手那一下（edit）要拿事务前的尺寸比
    if (state.txn) return
    // 重做回到了作废那一刻的最新一格（按条目身份认；新编辑会清掉 cancelled，所以
    // 走到这里 future 是空的，补一条重排不会清掉任何可重做的东西）：补排
    const rearm =
      move === 'step' && cancelled != null && state.past.at(-1) === cancelled.anchor
        ? cancelled.groups
        : []
    if (move === 'edit' || rearm.length) {
      resting = false
      cancelled = null
    } else if (move === 'step' || move === 'swap') {
      resting = true
    }
    if (resting) {
      // 待发的那次重排是为撤掉 / 换走之前的状态算的，作废；记下作废那一刻的最新一条，
      // 等重做把它放回来时补上（换了文档的话条目永远对不上）
      if (pendingGroups) {
        const anchor = prev.past.at(-1)
        cancelled = anchor ? { anchor, groups: pendingGroups } : null
      }
      window.clearTimeout(timer)
      pendingGroups = null
      snapshot(state.doc)
      return
    }
    const ids = new Set(rearm)
    for (const g of state.doc.layoutGroups ?? []) {
      if (sizeSignature(state.doc, g) !== signatures.get(g.id)) ids.add(g.id)
    }
    const dirty = (state.doc.layoutGroups ?? []).filter((g) => ids.has(g.id))
    snapshot(state.doc)
    if (!dirty.length) return
    window.clearTimeout(timer)
    pendingGroups = dirty.map((g) => g.id)
    trigger = move === 'edit' ? (state.past.at(-1) ?? null) : null
    timer = window.setTimeout(() => {
      pendingGroups = null
      const host = trigger
      trigger = null
      // 自动重排是「文档自己动了」，不是用户在拖——不给动效的话相邻面板会
      // 凭空跳一下，看不出跟刚才那次改动的因果。**只播没被选中/悬停的那些**：
      // 选择框与手柄由 OverlaySvg 按文档坐标画，它不参与这段补间，
      // 给选中对象播的话框和图会分家 180ms。
      const sel = new Set(useSelectionStore.getState().ids)
      const hover = useInteractionStore.getState().hoverId
      const els = dirty
        .flatMap((g) => g.order)
        .filter((id) => !sel.has(id) && id !== hover)
        .map((id) => document.querySelector<HTMLElement>(`[data-object-id="${CSS.escape(id)}"]`))
      const play = flipCapture(els)

      let moved = 0
      const recipe = (d: FigureDocument) => {
        for (const g of dirty) {
          const gg = d.layoutGroups?.find((x) => x.id === g.id)
          if (gg) moved += applyReflowDraft(d, gg)
        }
      }
      let merged = false
      if (host) {
        amending = true
        try {
          merged = store.getState().amendLast(host, recipe)
        } finally {
          amending = false
        }
      }
      if (!merged) {
        moved = 0
        commit(hist('autoReflow'), recipe)
      }
      snapshot(useDocumentStore.getState().doc)
      if (moved) {
        play()
        status(note('layoutAutoReflowed', { undo: modKey('Z') }), 'info')
      }
    }, 120)
  })
  return () => {
    window.clearTimeout(timer)
    unsub()
  }
}

/* ========================================================================== */
/*  成组                                                                       */
/* ========================================================================== */

/**
 * 点中这个对象时一起选中的对象 id（文档顺序）：它在当前这一层（组内编辑的作用域，`isolationStore`）里所在的
 * 单元——直接成员就是它自己，否则是它所在的、紧挨着这一层的那个子组的全员（嵌套组，ADR 0191）。
 * 不在当前这一层里（组外的对象）= 只有它自己。
 * 不含更新的构建写进来的组员（`isKnownObject`，#2037）：点中组里认识的成员不会把它们带进选区。
 */
export function groupMates(id: string): string[] {
  const objs = doc().objects
  const self = objs.find((o) => o.id === id)
  if (!self) return []
  const key = unitKeyOf(self, isolationScope(objs))
  if (!key) return [id]
  const byId = new Map(objs.map((o) => [o.id, o]))
  return unitMembers(objs, key).filter((m) => m === id || isKnownObject(byId.get(m)!))
}

/**
 * 选区里这次真正能移动的对象。组的意义是「保持相对排布」，所以**组内任一成员
 * 锁定就整组不动**——只动没锁的那一半等于把组悄悄拆散（成员的锁定状态不限于
 * 选区内，按单元全量扫文档）。不成组的锁定对象照旧逐个过滤。
 */
export function movableTargets(ids: string[]): {
  objects: CanvasObject[]
  /** 因含锁定成员被整组跳过的组数，调用方据此提示 */
  blockedGroups: number
} {
  const objs = doc().objects
  const expanded = new Set(expandGroups(ids))
  const scope = isolationScope(objs)
  const unitOf = new Map(objs.map((o) => [o.id, unitKeyOf(o, scope)]))
  const lockedUnits = new Set(
    objs.filter((o) => o.locked && isGroupKey(unitOf.get(o.id) ?? '')).map((o) => unitOf.get(o.id) as string),
  )
  const blocked = new Set<string>()
  const objects = objs.filter((o) => {
    if (!expanded.has(o.id)) return false
    const u = unitOf.get(o.id)
    if (u && lockedUnits.has(u)) {
      blocked.add(u)
      return false
    }
    return !o.locked
  })
  return { objects, blockedGroups: blocked.size }
}

/** 组因含锁定成员被跳过时的统一提示（移动 / 方向键微调共用） */
export function warnBlockedGroups(blockedGroups: number, movedAny: boolean) {
  if (!blockedGroups) return
  status(
    movedAny
      ? note('blockedGroupsSkipped', { count: blockedGroups })
      : note('blockedGroupsAll'),
    'info',
  )
}

/**
 * 选区补齐成整组：点中组里任意一个 = 选中它在当前这一层里的整个单元（`groupMates`）。
 * 更新的构建写进来的组员（`isKnownObject`，#2037）不补进来：它们不能选中、不能移动，原样留在文档里（与图层树选组一致）。
 */
export function expandGroups(ids: string[]): string[] {
  const objs = doc().objects
  const scope = isolationScope(objs)
  const keys = new Set<string>()
  for (const id of ids) {
    const o = objs.find((x) => x.id === id)
    const k = o ? unitKeyOf(o, scope) : null
    if (k && isGroupKey(k)) keys.add(k)
  }
  if (!keys.size) return ids
  const out = [...ids]
  const byId = new Map(objs.map((o) => [o.id, o]))
  for (const k of keys)
    for (const m of unitMembers(objs, k)) if (isKnownObject(byId.get(m)!) && !out.includes(m)) out.push(m)
  return out
}

/**
 * 选区在当前这一层里的单元键（去重，按文档顺序）。组内编辑时组外的对象不算。
 * 成组 / 取消成组 / 建剪切蒙版都按单元算：选中一个子组 = 那个子组整体是一个成员。
 */
export function selectedUnits(ids: readonly string[] = useSelectionStore.getState().ids): string[] {
  const objs = doc().objects
  const scope = isolationScope(objs)
  const want = new Set(ids)
  const out: string[] = []
  for (const o of objs) {
    if (!want.has(o.id)) continue
    const k = unitKeyOf(o, scope)
    if (k && !out.includes(k)) out.push(k)
  }
  return out
}

/**
 * 把选区里的单元收进一个新组（⌘G，嵌套组 ADR 0191）：新组挂在当前这一层下面，子组整体成为它的成员；
 * 成员挪成连续的一段、落在最上面那个的位置（Illustrator 同一做法）。返回新组 id；不足两个单元 = null。
 * `extra` 在同一次 commit 里对草稿再做一步（建剪切蒙版用）。
 */
export function groupUnits(
  label: UiMessage,
  extra?: (d: FigureDocument, gid: string) => void,
): string | null {
  const units = selectedUnits()
  if (units.length < 2) return null
  // 离散动作：先收掉还开着的连续手势，否则这次 commit 会并进上一条历史
  finishActiveGesture()
  const objs = doc().objects
  const scope = isolationScope(objs)
  const gid = newId('g')
  const members = new Set(units.flatMap((k) => unitMembers(objs, k)))
  commit(label, (d) => {
    for (const o of d.objects) {
      if (!members.has(o.id)) continue
      const p = groupPathOf(o)
      const at = scope ? p.indexOf(scope) + 1 : 0
      setGroupPath(o, [...p.slice(0, at), gid, ...p.slice(at)])
    }
    d.objects = gatherContiguous(d.objects, members)
    extra?.(d, gid)
  })
  return gid
}

export function groupSelected() {
  const ids = useSelectionStore.getState().ids
  if (selectedUnits(ids).length < 2) {
    status(note('needTwoForGroup'), 'info')
    return
  }
  if (!groupUnits(hist('group', { count: ids.length }))) return
  status(note('grouped', { count: ids.length }), 'done')
  emitActivity({ kind: 'selection.grouped', count: ids.length })
}

/** 剪切组里没东西可裁的蒙版还原成普通可见对象（就地改草稿；删对象、取消成组之后调用） */
export function releaseOrphanMasks(d: FigureDocument) {
  const orphans = new Set(orphanMasks(d.objects))
  if (!orphans.size) return
  for (const o of d.objects) {
    if (!orphans.has(o.id)) continue
    delete o.clipMask
    delete o.clipOff
    delete o.hidden
    // 组里只剩它自己：这一层组也拿掉（不留一个「组 · 1 个对象」）
    const p = groupPathOf(o)
    const gid = p[p.length - 1]
    if (gid && !d.objects.some((x) => x.id !== o.id && groupPathOf(x).includes(gid))) setGroupPath(o, p.slice(0, -1))
  }
}

/**
 * 取消成组（⇧⌘G）：拆掉选区在当前这一层里的组单元，只拆一层——它的成员（对象与子组）升到它原来所在的那一层。
 * 拆的是剪切组时，蒙版一起还原成普通可见对象（Illustrator 同一做法）。
 */
export function ungroupSelected() {
  const ids = useSelectionStore.getState().ids
  const gids = new Set(selectedUnits(ids).filter(isGroupKey).map(gidOfKey))
  if (!gids.size) {
    status(note('notInAnyGroup'), 'info')
    return
  }
  finishActiveGesture()
  commit(hist('ungroup'), (d) => {
    for (const o of d.objects) {
      const p = groupPathOf(o)
      if (!p.some((g) => gids.has(g))) continue
      // 这个组自己的蒙版：拆组 = 释放蒙版
      if (o.clipMask && gids.has(p[p.length - 1])) {
        delete o.clipMask
        delete o.clipOff
        delete o.hidden
      }
      setGroupPath(o, p.filter((g) => !gids.has(g)))
    }
    releaseOrphanMasks(d)
    // 该组若带布局约束，成员散了约束也一并移除
    if (d.layoutGroups?.length) {
      d.layoutGroups = d.layoutGroups.filter(
        (g) => !gids.has(g.id) || d.objects.filter((o) => o.groupId === g.id).length >= 2,
      )
    }
  })
  emitActivity({ kind: 'selection.ungrouped', count: ids.length })
}

/**
 * 这批对象里有没有成组的——「取消成组」可不可用的唯一判据。
 * 属性页（非响应式地问当前选区）与浮动栏（订阅着 objects 的组件）都读它。
 */
export const selectionHasGroupIn = (objs: readonly CanvasObject[]): boolean => {
  const scope = isolationScope()
  return objs.some((o) => isGroupKey(unitKeyOf(o, scope) ?? ''))
}

/** 选区里存在成组对象——决定「取消成组」是否可用 */
export const selectionHasGroup = () => selectionHasGroupIn(selectedObjects())

/* ========================================================================== */
/*  多选：参照目标对齐 / 分布 / 等宽等高 / 精确间距                              */
/* ========================================================================== */

/** 对齐的参照框：选区包围盒 / 整个画布 / 最后选中的那个对象 */
export type AlignRef = 'selection' | 'page' | 'primary'

export const alignRefLabel = (ref: AlignRef): string =>
  t(`alignRef.${ref}`, { ns: 'inspector' })

export const alignModeLabel = (mode: AlignMode): string =>
  t(`alignMode.${mode}`, { ns: 'inspector' })

/**
 * 同样两句话的**描述符**版本，给活得比一次渲染长的地方用（历史标签）。
 *
 * 上面两个 `*Label` 是**当场翻**的，按钮 tooltip 那种一次性显示用它们没问题；
 * 塞进历史条目就不行了——历史面板重翻的只是外层模板，参数早已被拼成上一门
 * 语言的字符串，切语言之后会变成「英文模板 + 中文参数」，而且换不回来。
 */
export const alignRefMsg = (ref: AlignRef): UiMessage =>
  msg(`alignRef.${ref}`, undefined, 'inspector')

export const alignModeMsg = (mode: AlignMode): UiMessage =>
  msg(`alignMode.${mode}`, undefined, 'inspector')

/** 在给定参照框里就地对齐；直接改传入对象（immer draft） */
function alignIn(objs: CanvasObject[], mode: AlignMode, box: Rect): void {
  if (mode === 'hdist' || mode === 'vdist') {
    const k = mode === 'hdist' ? 'x' : 'y'
    const s = mode === 'hdist' ? 'w' : 'h'
    // 量看得见的盒（旋转过的标注取外接框），写回只平移，见 geometry.alignOneVisual
    const sorted = objs.slice().sort((a, b) => visualBounds(a)[k] - visualBounds(b)[k])
    const total = sorted.reduce((t, o) => t + visualBounds(o)[s], 0)
    const gap = (box[s] - total) / (sorted.length - 1)
    let cur = box[k]
    for (const o of sorted) {
      const vb = visualBounds(o)
      o[k] += cur - vb[k]
      cur += vb[s] + gap
    }
    return
  }
  if (mode === 'samew' || mode === 'sameh') {
    const target = mode === 'samew' ? box.w : box.h
    for (const o of objs) {
      if (mode === 'samew') {
        const k = target / o.w
        o.w = target
        if (o.type === 'panel' && panelAspectLocked(o)) o.h *= k
      } else {
        // 文字高度由内容决定，等高对它没有意义
        if (o.type === 'text') continue
        const k = target / o.h
        o.h = target
        if (o.type === 'panel' && panelAspectLocked(o)) o.w *= k
      }
    }
    return
  }
  for (const o of objs) alignOneVisual(o, mode, box)
}

/**
 * 带参照目标的对齐。单选时参照只能是画布（自己跟自己对齐没有意义），
 * 因此 alignSelectedTo(mode, 'page') 就是「对齐到画布」。
 */
export function alignSelectedTo(mode: AlignMode, ref: AlignRef) {
  const ids = useSelectionStore.getState().ids
  if (!ids.length) return
  if ((mode === 'hdist' || mode === 'vdist') && ids.length < 3) {
    status(note('needThreeForDistribute'), 'info')
    return
  }
  // 离散动作：先收掉还开着的连续手势（字号还在安静计时里时点对齐），否则这次
  // commit 会静默并进上一条历史，一次撤销把两件事一起吐出来
  finishActiveGesture()
  const primaryId = ids.at(-1)!
  // 锁定对象与含锁定成员的组**不动**——与拖动 / 方向键同一套判据（movableTargets），
  // 但它们仍算进选区的参照框：锁定的是位置，不是「参与排列」的资格。
  // 只取选区里的：组的其余成员没被选中就不替用户排。
  const { objects: movable, blockedGroups } = movableTargets(ids)
  const movableIds = new Set(movable.filter((o) => ids.includes(o.id)).map((o) => o.id))
  if (!movableIds.size) {
    status(blockedGroups ? note('blockedGroupsAll') : note('alignAllLocked'), 'info')
    return
  }
  commit(hist('alignWithRef', { mode: alignModeMsg(mode), ref: alignRefMsg(ref) }), (d) => {
    const objs = d.objects.filter((o) => ids.includes(o.id))
    if (!objs.length) return
    const primary = objs.find((o) => o.id === primaryId) ?? objs[objs.length - 1]
    const box: Rect =
      ref === 'page'
        ? { x: 0, y: 0, w: d.page.w, h: d.page.h }
        : ref === 'primary'
          ? // 统一宽 / 高比的是对象自身未旋转的 w / h（与属性页 W / H、applyAlign 同口径），
            // 其余对齐才量旋转后的外接框（ADR 0163 旋转一节第 5 点）
            mode === 'samew' || mode === 'sameh'
            ? { x: primary.x, y: primary.y, w: primary.w, h: primary.h }
            : visualBounds(primary)
          : (boundsOf(objs.map(visualBounds)) ?? visualBounds(primary))
    // 以某个对象为参照时它自己不动，否则等宽等高会把基准也改掉
    const targets = objs.filter(
      (o) => movableIds.has(o.id) && (ref !== 'primary' || o !== primary),
    )
    alignIn(targets, mode, box)
  })
  const skipped = ids.length - movableIds.size
  if (skipped > 0) status(note('alignLockedSkipped', { count: skipped }), 'info')
  emitActivity({ kind: 'selection.aligned', mode, ref, count: ids.length })
}

/** 精确间距：按位置排序后依次贴齐，第一个对象保持不动 */
export function setSelectionSpacing(axis: 'x' | 'y', gap: number) {
  const ids = useSelectionStore.getState().ids
  if (ids.length < 2) return
  finishActiveGesture()
  // 有关键对象（ADR 0185 M6）：它不动，其余的按间距排在它两边；没有就是第一个不动（原来的规则）
  const key = useArrangeStore.getState().alignRef === 'primary' ? ids.at(-1) : undefined
  commit(hist(axis === 'x' ? 'spacingX' : 'spacingY'), (d) => {
    const objs = d.objects.filter((o) => ids.includes(o.id))
    const s = axis === 'x' ? 'w' : 'h'
    // 间距量的是看得见的盒（旋转过的标注取外接框），写回只平移
    const sorted = objs.slice().sort((a, b) => visualBounds(a)[axis] - visualBounds(b)[axis])
    const starts = new Map<CanvasObject, number>()
    let cur = visualBounds(sorted[0])[axis]
    for (const o of sorted) {
      starts.set(o, cur)
      cur += visualBounds(o)[s] + gap
    }
    const anchor = sorted.find((o) => o.id === key)
    const shift = anchor ? visualBounds(anchor)[axis] - starts.get(anchor)! : 0
    for (const o of sorted) o[axis] += starts.get(o)! + shift - visualBounds(o)[axis]
  })
}

/* ========================================================================== */
/*  复制 / 粘贴样式                                                            */
/* ========================================================================== */

type StyleClip =
  | { kind: 'panel'; crop?: CropRect; rotation?: PanelRotation; opacity?: number }
  | ({ kind: 'text' } & Partial<TextObject>)
  | ({ kind: 'pathText' } & Partial<PathTextObject>)
  | ({ kind: 'arrow' } & Partial<ArrowObject>)
  | ({ kind: 'shape' } & Partial<ShapeObject>)
  | ({ kind: 'path' } & Partial<PathObject>)

/**
 * 每类对象参与样式复制的键（几何 x/y/w/h 与内容永不复制）。2026-11-16 起（ADR 0185 M7）补全：文字带上字体（三个通用族 /
 * 原图字体身份）与科学文本解释，路径带上描边对齐，路径文字也能刷；描边一族（箭头 / 形状 / 路径）之间互刷线宽、颜色、虚线、
 * 线端拐角、不透明度，箭头 ↔ 路径还带端型；文字一族（文字 / 路径文字）之间互刷字号、粗斜、颜色、字体。
 */
const TEXT_STYLE_KEYS = ['sizePt', 'bold', 'italic', 'underline', 'color', 'align',
  'lineHeight', 'padding', 'bg', 'borderColor', 'borderPt', 'rotationDeg',
  'fontFamily', 'sourceFont', 'interpretation'] as const
const PATHTEXT_STYLE_KEYS = ['sizePt', 'bold', 'italic', 'color', 'fontFamily', 'textAlign', 'flip', 'baselineOffsetPt'] as const
const ARROW_STYLE_KEYS = ['strokePt', 'color', 'head', 'headStart', 'headEnd',
  'headSizeStart', 'headSizeEnd', 'dash', 'strokeOpacity', 'lineCap', 'lineJoin',
  'miterLimit', 'dashPattern', 'rotationDeg'] as const
/** 2026-11-14 起格式刷把描边的全部外观都带上（ADR 0174 的描边开关 / 不透明度 / 线端拐角，ADR 0185 的斜接上限 / 自定义虚线 / 描边对齐） */
const SHAPE_STYLE_KEYS = ['strokePt', 'color', 'fill', 'cornerRadius',
  'fillOpacity', 'dash', 'stroke', 'strokeOpacity', 'lineCap', 'lineJoin', 'miterLimit',
  'dashPattern', 'strokeAlign', 'fillGradient', 'strokeGradient', 'rotationDeg'] as const
/**
 * 自由路径（ADR 0185）：填充 / 描边字段与形状同名同义，端型与箭头同名同义。形状 ↔ 路径同族互刷
 * （`markStyle.styleFamilyOf`），写的是两边**都有**的那几个键（`styleKeysOf` 取交集）——圆角不刷到路径上、端型不刷到形状上。
 * 描边对齐两边缺省不同（形状缺省内侧、路径缺省居中），跨类刷时按实际生效的值换（`transferStyle`）。
 */
const PATH_STYLE_KEYS = ['strokePt', 'color', 'fill', 'fillOpacity', 'fillRule', 'dash', 'stroke',
  'strokeOpacity', 'lineCap', 'lineJoin', 'miterLimit', 'dashPattern', 'fillGradient', 'strokeGradient',
  'strokeAlign', 'headStart', 'headEnd', 'headSizeStart', 'headSizeEnd', 'rotationDeg'] as const
const STYLE_KEYS: Record<StyleClip['kind'], readonly string[]> = {
  panel: [],
  text: TEXT_STYLE_KEYS,
  pathText: PATHTEXT_STYLE_KEYS,
  arrow: ARROW_STYLE_KEYS,
  shape: SHAPE_STYLE_KEYS,
  path: PATH_STYLE_KEYS,
}
/** 跨类刷时另外换算的键：描边对齐（两边缺省不同）、端型（箭头的旧 `head` 字段） */
const CONVERTED = new Set(['strokeAlign', 'head', 'headStart', 'headEnd'])
/** 从 `from` 类型刷到 `to` 类型时照搬的键：两边都参与样式复制的键（同类全部照搬；跨类时换算的那几个另算） */
const styleKeysOf = (from: StyleClip['kind'], to: StyleClip['kind']): string[] =>
  STYLE_KEYS[from].filter((k) => STYLE_KEYS[to].includes(k) && (from === to || !CONVERTED.has(k)))

function pickKeys(src: object, keys: readonly string[]): Record<string, unknown> {
  const from = src as Record<string, unknown>
  return Object.fromEntries(keys.map((k) => [k, from[k]]))
}

function assignKeys(target: object, clip: object, keys: readonly string[]): void {
  const from = clip as Record<string, unknown>
  const to = target as Record<string, unknown>
  for (const k of keys) {
    if (from[k] === undefined) delete to[k]
    else to[k] = from[k]
  }
}

/** 描边对齐实际生效的值：形状缺省内侧、路径缺省居中 */
const effectiveAlign = (kind: StyleClip['kind'], v: unknown): 'inside' | 'center' | 'outside' =>
  v === 'inside' || v === 'center' || v === 'outside' ? v : kind === 'shape' ? 'inside' : 'center'

/** 来源的两端端型（箭头按 `arrowHeads` 读旧 `head`；路径缺省无） */
function headsOf(clip: StyleClip): { start: ArrowHeadType; end: ArrowHeadType } | null {
  if (clip.kind === 'arrow') return arrowHeads(clip as ArrowObject)
  if (clip.kind === 'path') return { start: (clip as PathObject).headStart ?? 'none', end: (clip as PathObject).headEnd ?? 'none' }
  return null
}

/** 把样式刷到一个对象上：同族的键照搬，跨类时描边对齐、端型按实际生效的值换算 */
function transferStyle(o: CanvasObject, clip: StyleClip): void {
  assignKeys(o, clip, styleKeysOf(clip.kind, o.type as StyleClip['kind']))
  if (clip.kind === o.type) return
  const target = o as unknown as Record<string, unknown>
  // 描边对齐：形状 ↔ 路径
  if (STYLE_KEYS[clip.kind].includes('strokeAlign') && (o.type === 'shape' || o.type === 'path')) {
    const eff = effectiveAlign(clip.kind, (clip as Record<string, unknown>).strokeAlign)
    if (eff === (o.type === 'shape' ? 'inside' : 'center') || (o.type === 'path' && eff === 'center')) delete target.strokeAlign
    else target.strokeAlign = eff
  }
  // 端型：箭头 ↔ 路径
  const heads = headsOf(clip)
  if (heads && (o.type === 'arrow' || o.type === 'path')) {
    if (o.type === 'arrow') {
      target.headStart = heads.start
      target.headEnd = heads.end
      target.head = legacyHead(heads)
    } else {
      if (heads.start === 'none') delete target.headStart
      else target.headStart = heads.start
      if (heads.end === 'none') delete target.headEnd
      else target.headEnd = heads.end
    }
  }
}

/** 样式剪贴板不属于文档，不进 undo；粘贴才是一条历史 */
let styleClip: StyleClip | null = null
/** 样式是从哪个对象复制的：粘贴时它还在选区里就跳过（它本来就是这个样式，不该算进「已粘贴到 N 个对象」） */
let styleSourceId: string | null = null

export const styleClipKind = () => styleClip?.kind ?? null

const COPIED_NOTE: Record<Exclude<StyleClip['kind'], 'panel'>, string> = {
  text: 'styleCopiedText',
  pathText: 'styleCopiedText',
  arrow: 'styleCopiedArrow',
  shape: 'styleCopiedShape',
  path: 'styleCopiedPath',
}

export function copySelectionStyle() {
  const src = selectedObjects().at(-1)
  if (src?.type === 'panel') {
    styleClip = {
      kind: 'panel',
      crop: src.crop ? { ...src.crop } : undefined,
      rotation: src.rotation,
      opacity: src.opacity,
    }
    styleSourceId = src.id
    status(note('styleCopiedPanel'), 'done')
  } else if (src && src.type in COPIED_NOTE) {
    const kind = src.type as Exclude<StyleClip['kind'], 'panel'>
    styleClip = { kind, ...pickKeys(src, STYLE_KEYS[kind]) } as StyleClip
    styleSourceId = src.id
    status(note(COPIED_NOTE[kind]), 'done')
  } else {
    status(note('styleCopyNeedSelection'), 'error')
  }
}

export function pasteSelectionStyle() {
  const clip = styleClip
  if (!clip) return
  // 同族就能刷：描边一族（箭头 / 形状 / 路径）、文字一族（文字 / 路径文字）、图（`markStyle.styleFamilyOf`）
  const ids = selectedObjects()
    .filter((o) => o.id !== styleSourceId && styleFamilyOf(o.type) === styleFamilyOf(clip.kind))
    .map((o) => o.id)
  if (!ids.length) {
    status(note('stylePasteNoTarget', { kind: t(`objectType.${clip.kind}`) }), 'error')
    return
  }
  updateObjects(ids, hist('pasteStyle'), (o) => {
    if (clip.kind === 'panel' && o.type === 'panel') {
      rotatePanelDraft(o, clip.rotation ?? 0)
      applyCropDraft(o, clip.crop)
      o.opacity = clip.opacity
    } else if (o.type !== 'panel') {
      transferStyle(o, clip)
    }
  })
  status(note('stylePasted', { count: ids.length }), 'done')
}

/* ========================================================================== */
/*  面板几何：旋转 / 裁剪 / Fit / Fill                                          */
/* ========================================================================== */

const updatePanels = (ids: string[], label: UiMessage, patch: (o: PanelObject) => void) =>
  updateObjects(ids, label, (o) => {
    if (o.type === 'panel') patch(o)
  })

/** 写内容（未旋转）尺寸，映射回包围盒；锚定左上角，与拖手柄一致 */
function setContentSize(o: PanelObject, w: number, h: number): void {
  const swap = rotationSwaps(panelRotation(o))
  o.w = swap ? h : w
  o.h = swap ? w : h
}

/** 旋转到指定角度：包围盒绕自身中心交换宽高，内容与裁剪不变 */
export function rotatePanelDraft(o: PanelObject, next: PanelRotation): void {
  const cur = panelRotation(o)
  if (cur === next) return
  if (rotationSwaps(((next - cur + 360) % 360) as PanelRotation)) {
    const cx = o.x + o.w / 2
    const cy = o.y + o.h / 2
    const w = o.h
    const h = o.w
    o.x = cx - w / 2
    o.y = cy - h / 2
    o.w = w
    o.h = h
  }
  o.rotation = next === 0 ? undefined : next
}

/**
 * 换裁剪框：**完整图在页面上的落位保持不动**，只有露出的部分变。
 * 与画布上拖裁剪框、以及原来的「重置裁剪」是同一套语义。
 */
export function applyCropDraft(o: PanelObject, next?: CropRect): void {
  const cur = o.crop ?? { x: 0, y: 0, w: 1, h: 1 }
  const to = next ?? { x: 0, y: 0, w: 1, h: 1 }
  const content = panelContentSize(o)
  const fullW = content.w / cur.w
  const fullH = content.h / cur.h
  // 可见区中心在完整图里挪了多少（内容空间 → 页面空间：与画布画这张图同一个变换，先翻转再旋转——
  // 只认旋转的话翻转面板上换取景 / 重置裁剪，整张图会跳到镜像那边去，#833）
  const [pdx, pdy] = contentToPageVec(
    panelContentTransform(o),
    (to.x + to.w / 2 - (cur.x + cur.w / 2)) * fullW,
    (to.y + to.h / 2 - (cur.y + cur.h / 2)) * fullH,
  )
  const cx = o.x + o.w / 2 + pdx
  const cy = o.y + o.h / 2 + pdy
  setContentSize(o, fullW * to.w, fullH * to.h)
  o.x = cx - o.w / 2
  o.y = cy - o.h / 2
  o.crop = to.w >= 1 && to.h >= 1 ? undefined : { ...to }
}

export function rotatePanels(ids: string[], next: PanelRotation) {
  updatePanels(ids, next === 0 ? hist('rotateReset') : hist('rotate', { deg: next }), (o) =>
    rotatePanelDraft(o, next),
  )
}

export function setPanelOpacity(ids: string[], v: number) {
  const opacity = clamp(v, 0, 1)
  updatePanels(ids, hist('setOpacity'), (o) => {
    o.opacity = opacity >= 1 ? undefined : opacity
  })
}

export function setPanelAspectLocked(ids: string[], locked: boolean) {
  updatePanels(ids, hist(locked ? 'lockAspect' : 'unlockAspect'), (o) => {
    o.aspectLocked = locked ? undefined : false
  })
}

/* ------------------------------- 裁剪态 ---------------------------------- */

/**
 * 进入裁剪态，并把**进裁剪那一刻**的取景窗与包围盒记下来。
 *
 * 裁剪是即时生效的（拖手柄当场看得见结果，审计 T26 的「确认前可见」本来就
 * 成立），所以「取消」不能只是退出——它得把这一轮的取景还回去。还回哪里？
 * **回到进来那一刻**，不是回到「从没裁剪过」（那是「重置裁剪」，另一个动作）。
 *
 * 所有进裁剪的入口都走这里：属性页、浮动条、右键菜单、面板上按 Enter、
 * 画布上双击普通面板（`canvas/ObjectView.tsx`）。
 * 不走这里的话基线是 null，取消降级成单纯退出——**宁可少还原，也不拿一份
 * 过期快照去改文档**。
 */
export function beginCrop(id: string) {
  const o = findObject(id)
  if (o?.type !== 'panel') return
  useUiStore.getState().setCropTarget(id, {
    id,
    crop: o.crop ? { ...o.crop } : undefined,
    x: o.x,
    y: o.y,
    w: o.w,
    h: o.h,
  })
}

/** 完成：保留当前取景窗，退出裁剪态（不进历史——拖动那几下各自已经进过了） */
export function finishCrop() {
  useUiStore.getState().setCropTarget(null)
}

/** 取消：还原到 `beginCrop` 那一刻，再退出。一条历史；没动过就不进历史 */
export function cancelCrop() {
  const ui = useUiStore.getState()
  const base = ui.cropBaseline
  const target = ui.cropTargetId
  ui.setCropTarget(null)
  // 基线必须还对应着此刻正在裁的那个对象：换过文档 / 换过面板的快照一律不用
  if (!base || base.id !== target) return
  const o = findObject(base.id)
  if (o?.type !== 'panel') return
  const same =
    o.x === base.x &&
    o.y === base.y &&
    o.w === base.w &&
    o.h === base.h &&
    o.crop?.x === base.crop?.x &&
    o.crop?.y === base.crop?.y &&
    o.crop?.w === base.crop?.w &&
    o.crop?.h === base.crop?.h
  if (same) return
  updateObject<PanelObject>(base.id, hist('cancelCrop'), (p) => {
    if (base.crop) p.crop = { ...base.crop }
    else delete p.crop
    p.x = base.x
    p.y = base.y
    p.w = base.w
    p.h = base.h
  })
}

/**
 * 位图面板的图类确认（ADR 0227）：`null` = 回到「自动」（字段删掉，不存默认值）。
 * 一次修改一步撤销；这一期没有任何判据读它。
 */
export function setPanelRasterKind(id: string, kind: RasterKind | null) {
  const panel = findObject(id)
  if (panel?.type !== 'panel' || (panel.rasterKind ?? null) === kind) return
  finishActiveGesture()
  updateObject<PanelObject>(id, hist('setRasterKind'), (o) => {
    if (kind) o.rasterKind = kind
    else delete o.rasterKind
  })
}

export function resetPanelCrop(ids: string[]) {
  updatePanels(ids, hist('resetCrop'), (o) => {
    if (o.crop) applyCropDraft(o, undefined)
  })
}

/**
 * 贴合内容（ADR 0161）：把四边一次裁到 `figure.ink_bbox`（内容边缘）。一条历史，图的缩放比与整图在画布上的位置不变
 * （`applyCropDraft`）。ink_bbox 只经精确 manifest 读（几何权威）；缺席 / 已贴合 = 这张面板不动，没有任何改动则不进历史。
 */
export function fitPanelsToContent(ids: string[]) {
  const render = useRenderStore.getState()
  updatePanels(ids, hist('fitContentCrop'), (o) => {
    const ink = exactPanelManifest(render, o)?.elements.find((e) => e.gid === 'figure')?.ink_bbox
    const target = fitContentCrop(ink)
    if (target && !isContentFit(o.crop, ink)) applyCropDraft(o, target)
  })
}

/** Fit：清掉裁剪，整图等比缩到当前框内，框跟着收成图的比例（居中） */
export function fitPanels(ids: string[]) {
  updatePanels(ids, hist('fitPanel'), (o) => {
    const box = panelContentSize(o)
    const ar = o.nativeW / o.nativeH
    let w = box.w
    let h = box.w / ar
    if (h > box.h) {
      h = box.h
      w = box.h * ar
    }
    const cx = o.x + o.w / 2
    const cy = o.y + o.h / 2
    applyCropDraft(o, undefined)
    setContentSize(o, w, h)
    o.x = cx - o.w / 2
    o.y = cy - o.h / 2
  })
}

/** Fill：框一点不动，用居中裁剪把溢出的部分切掉 */
export function fillPanels(ids: string[]) {
  updatePanels(ids, hist('fillPanel'), (o) => {
    const box = panelContentSize(o)
    const r = box.w / box.h
    const a = o.nativeW / o.nativeH
    const k = r >= a ? a / r : r / a
    o.crop = r >= a ? { x: 0, y: (1 - k) / 2, w: 1, h: k } : { x: (1 - k) / 2, y: 0, w: k, h: 1 }
  })
}

/** 恢复原始比例：保持内容宽度，按（裁剪后的）原始长宽比修高度 */
export function restorePanelAspect(ids: string[]) {
  updatePanels(ids, hist('restoreAspect'), (o) => {
    const w = panelContentSize(o).w
    const ar = (o.nativeW * (o.crop?.w ?? 1)) / (o.nativeH * (o.crop?.h ?? 1))
    setContentSize(o, w, w / ar)
  })
}

/** 恢复原始尺寸：回到素材自身的 mm 尺寸（裁剪比例仍生效） */
/**
 * 「改用脚本保存时的图幅」（ADR 0098 §三）：去掉升级前那条 `figure.frame = "figsize"`，面板落位与
 * 分数类 override 一起换算——内容在页面上不动、外框变。一次提交，⌘Z 整体撤回。换算依据是这张
 * 面板**精确**的 manifest（ADR 0017）；拿不到就不做。
 */
export function adoptScriptFrame(panelId: string): boolean {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return false
  const frame = frameSwitchAvailable(panel, exactPanelManifest(useRenderStore.getState(), panel))
  if (!frame) return false
  // 旧裁剪与新图幅不相交：不采用（界面上按钮已禁用并说明原因）
  const patch = frameSwitchPatch(panel, frame)
  if (!patch) return false
  commit(hist('adoptScriptFrame'), (d) => {
    const o = d.objects.find((x) => x.id === panelId)
    if (o?.type !== 'panel') return
    o.overrides = patch.overrides
    clearAdoption(o)
    o.x = patch.x
    o.y = patch.y
    o.w = patch.w
    o.h = patch.h
    o.nativeW = patch.nativeW
    o.nativeH = patch.nativeH
    if (patch.crop) o.crop = patch.crop
    else delete o.crop
  })
  return true
}

/**
 * 把一块 runtime 面板（脚本捕获的图）原位换成另一个脚本捕获的图：「数据」页画出的图点选误差线换 SD / SEM / 95% CI 用
 * （`figureOriginStore` → 宿主）。与 `replacePanelAsset` 同一口径：**保留面板 id（选区、组、锚在它上面的标注都不丢）与外框、
 * 层级、裁剪、旋转、不透明度，只换图源**；一条可撤销的历史（撤销回到旧图），历史标签复用「替换素材为 …」。
 * 图内修改带不过去：overrides 清空（调用方先核过「图没被改过」，见 `lib/dataFigureOrigin.figureUntouched`）；绑定了样式的画布上，
 * 新图是新的 `figKey`，按「新图」被样式自动对齐。面板不在、不是 runtime 面板、已经是这张图 = false，什么都不改。
 */
export function replaceRuntimeFigure(panelId: string, desc: CapturedFigureDescriptor, dataOrigin?: PanelDataOrigin | null): boolean {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel' || panel.fileKind !== 'runtime' || panel.fileId === desc.asset_id) return false
  if (useUiStore.getState().elementPanelId === panelId) useUiStore.getState().setElementPanel(null)
  const [w, h] = desc.size_mm
  commit(hist('replaceAsset', { name: descriptorName(desc) }), (d) => {
    const o = d.objects.find((x) => x.id === panelId)
    if (o?.type !== 'panel') return
    // 画布名还是旧图当初自动起的名字（`figureCanvasName` = 图名；用户没改过）：同一条历史里跟着改成新图名；改过名就不动
    if (o.source?.stem && d.name === o.source.stem) d.name = descriptorName(desc)
    clearAdoption(o)
    o.fileId = desc.asset_id
    o.fileKind = 'runtime'
    o.nativeW = w
    o.nativeH = h
    delete o.pxW
    delete o.pxH
    delete o.rasterKind // 换了图，用户的图类确认不再适用（ADR 0227）
    o.script = desc.script
    o.source = {
      script: desc.script,
      entry: desc.entry,
      stem: desc.stem,
      captureSource: desc.capture_source,
      fingerprint: desc.source_fingerprint,
      sizeMm: [w, h],
      ...(desc.run_config ? { runConfig: desc.run_config } : {}),
    }
    delete o.cost
    o.name = descriptorName(desc)
    o.overrides = []
    // 这两份都钉在旧素材的 fileId 上（`validFigureSnapshot(snapshot, fileId)`），换了图源就是无效记录
    delete o.figureSnapshot
    delete o.figureOrigin
    // 新图的来历跟这一次换图在同一条历史里（撤销一起回到旧图的来历）；没有 = 新图不给换
    if (dataOrigin) o.dataOrigin = structuredClone(dataOrigin)
    else delete o.dataOrigin
    o.figureFrame = FIGURE_FRAME_VERSION
  })
  return true
}

export function restorePanelNativeSize(ids: string[]) {
  updatePanels(ids, hist('restoreNativeSize'), (o) => {
    setContentSize(o, o.nativeW * (o.crop?.w ?? 1), o.nativeH * (o.crop?.h ?? 1))
  })
}

/**
 * 替换素材：保留 X/Y/W/H、裁剪、旋转、不透明度与层级，只换图源。
 * 图内修改（override）无法跨脚本搬运，有的话先征求同意再清空。
 */
export async function replacePanelAsset(panelId: string, info: PanelInfo): Promise<boolean> {
  const panel = findObject(panelId)
  if (panel?.type !== 'panel') return false
  if (panel.fileId === info.id) return false
  const source = sourceOverridesOf(panel)
  const edits = source
    ? userEditCount(panel.overrides, source)
    : panel.overrides.length
  if (
    edits &&
    !(await askConfirm({
      title: msg('confirm.replaceAssetTitle', { name: info.name }, 'workspace'),
      body: msg('confirm.replaceAssetBody', { count: edits }, 'workspace'),
      confirmLabel: msg('confirm.replaceAssetConfirm', undefined, 'workspace'),
      danger: true,
    }))
  ) {
    return false
  }
  if (useUiStore.getState().elementPanelId === panelId) {
    useUiStore.getState().setElementPanel(null)
  }
  updateObject<PanelObject>(panelId, hist('replaceAsset', { name: info.name }), (o) => {
    clearAdoption(o)
    o.fileId = info.id
    o.fileKind = info.kind
    o.nativeW = info.native_w_mm
    o.nativeH = info.native_h_mm
    o.pxW = info.px_w
    o.pxH = info.px_h
    delete o.rasterKind // 同上
    o.script = info.script ?? null
    o.cost = info.cost
    o.name = info.name
    o.overrides = info.baked_overrides ? structuredClone(info.baked_overrides) : []
    delete o.sourceStyles
    // 新素材的写回基线原样放进来：身份是那份基线存下的；此刻能拿到的 manifest 还是
    // **旧素材**的，按它抄会抄到另一张图的对象上（ADR 0083）
  }, { overrides: 'restored' })
  useAssetStore.getState().markUsed(info.id)
  status(note('assetReplaced', { name: info.name }), 'done')
  return true
}
