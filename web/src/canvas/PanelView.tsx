import { useDocumentPreviewOwner } from '@/hooks/useDocumentPreviewOwner'
import { useChartOpening } from '@/lib/panelEditability'
import type { PreviewOwner } from '@/lib/previewOwner'
import { chartRequestIdentity, chartSourceFields } from '@/lib/chartSource'
import { adoptionGuardOf, artifactRequestFields, artifactValidationIssue, ArtifactValidationError, isSourceBackedZeroEdit, isAdoptedPanel } from '@/lib/artifactValidation'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import { perfCount, perfRenderPainted } from '@/perf/core'
import { formatMessage, msg, t as translate } from '@/i18n'
import { emitActivity } from '@/lib/activity'
import { listJoin } from '@/i18n/format'
import { useLocale } from '@/i18n/react'
import { enginePreviewPngSnapshot, EngineError, panelSrc, type Manifest, type ManifestElement } from '@/lib/api'
import { useDecodedSvg } from '@/lib/useDecodedSvg'
import { useHtmlMarkup } from '@/lib/useHtmlMarkup'
import { useRetryingSrc } from '@/lib/imgRetry'
import { engineTransport } from '@/lib/engineTransport'
import { needsFigureArchiveSource } from '@/lib/panelSourceEvidence'
import {
  alignEntries,
  blockedGroupsIn,
  claimedBySelectedGroups,
  entryUnder,
  geomGid,
  isMultiSelectable,
  linePointsOf,
  segIntersectsRect,
  selectionHasGroup,
} from '@/lib/elementGeom'
import { DURATION, usePresence } from '@/lib/motion'
import { geomHitsRect } from '@/lib/pathGeom'
import { pickBucket } from '@/lib/units'
import { cn } from '@/lib/utils'
import {
  axisOfSide,
  pickSpineZone,
  readAxesTickModel,
  toggleSidePlan,
  zoneRectFrac,
  zoneWidthsFor,
  type SidePlan,
  type SpineGeom,
  type SpineSide,
  type SpineZone,
  type ZoneWidths,
} from '@/lib/tickSides'
import { diagnosticHash } from '@/diagnostics'
import { applyTickSidePlan, isJustBakedBaseline, redrawWithScript } from '@/store/actions'
import { needsPngAdmission, redrawOffered } from '@/lib/scriptedBitmaps'
import { useSelectionStore } from '@/store/selectionStore'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import {
  nativePanelState,
  useNativeSessionStore,
  type NativePanelState,
} from '@/store/nativeSessionStore'
import {
  renderKeyOf,
  activeRenderKey,
  hasRenderVariant,
  isFirstBuild,
  previewRenderForProject,
  rejectArtifactRenders,
  useExactPanelManifest,
  useExactPanelRender,
  usePanelDisplayView,
  usePanelRender,
  useRenderStore,
} from '@/store/renderStore'
import { stopBuildOf } from '@/store/renderScheduler'
import { frameSwitchAvailable, frameSwitchPatch } from '@/lib/figureFrame'
import { readRuntimeAssetState, useRuntimeAssetStore, type RuntimeAssetState } from '@/store/runtimeAssetStore'
import { currentProjectId } from '@/lib/session'
import { useRuntimePreview } from '@/hooks/useRuntimePreview'
import { useFigureSnapshotPreview } from '@/hooks/useFigureSnapshotPreview'
import { hasFigureSnapshotPreview } from '@/lib/figureSnapshotPreview'
import { figureOriginFields, figureOriginFor, sameFigureInputs, sameFigureOrigin, validFigureOrigin, validFigureSnapshot } from '@/lib/figureSnapshot'
import { useDisplayedExactManifest, useMountedSvgStore } from '@/store/mountedSvgStore'
import { useMountedPngStore } from '@/store/mountedPngStore'
import { reattachPreview, settleFailedAuthority, settleUnbackedCommit } from '@/store/svgPreviewStore'
import {
  markPalettePreviewUnavailable,
  reattachPalettePreview,
  settleUnbackedPalettePreview,
  usePalettePreviewGen,
  usePalettePreviewHeld,
} from '@/store/palettePreviewStore'
import { useUiStore } from '@/store/uiStore'
import { mmToWorld, useViewportStore } from '@/store/viewportStore'
import type { FigureOrigin, PanelObject, PanelRotation } from '@/types/document'
import {
  panelKind,
  panelRotation,
  rotationSwaps,
} from '@/types/document'
import {
  cycleOverlapAt,
  guardStale,
  pickElement,
  explainBlockedGroupDrag,
  startElementGroupMove,
  startDeferredInFigureDrag,
  startInFigureDrag,
  insertLineBend,
  nearestLineSegment,
  startLineEdit,
  resumeDeferredInFigureDrag,
  trackPointer,
} from './interactions'
import { armCarriedDoubleClick } from './carriedDoubleClick'
import { openQuickEdit } from './quickEditStore'
import { useTunePreviewImage } from './useTunePreviewImage'
import { useTunePreviewStore } from '@/store/tunePreviewStore'
import { canvasPanelCrop, pageToContentVec, panelContentLayout, panelContentTransform, panelTransformCss } from '@/lib/panelTransform'
import { Info, RefreshCw, Square } from '@/components/ui/icons'
import { useProjectPreparationStore } from '@/store/projectPreparationStore'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Popover } from '@/components/ui/Popover'
import { Spinner } from '@/components/ui/Spinner'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'

/**
 * 面板显示：
 * - 普通面板 → 矢量走分档 PNG（档位只升不降），位图走原文件
 * - 有图内修改 / 正在编辑 → 内联引擎 SVG，所见即所得
 * 裁剪用「放大的图 + overflow hidden」实现，不改动源文件。
 *
 * 旋转：对象的 x/y/w/h 是旋转后的页面落位，内容层按未旋转尺寸铺好、
 * 居中后整体 CSS rotate；90/270 时两者长宽互换，正好填满包围盒。
 */
/** 面板角标的文案（workspace:panelBadge.*） */
const badge = (key: string) => translate(`panelBadge.${key}`, { ns: 'workspace' })

const stopTunePreview = () => {
  const { active, stop } = useTunePreviewStore.getState()
  if (active) stop(active.owner)
}

export function PanelView({ obj }: { obj: PanelObject }) {
  // 双缓冲只在同一次打开、同一张面板内复用。文档重装时文件名和面板 id 都
  // 可能复用，旧请求和 blob 必须随旧节点一起退出。
  const owner = useDocumentPreviewOwner(obj)
  return <PanelContent key={JSON.stringify([owner.key, obj.id, obj.fileId])} obj={obj} owner={owner} />
}

function PanelContent({ obj, owner }: { obj: PanelObject; owner: PreviewOwner }) {
  perfCount('render.PanelView')
  // 订阅界面语言：本组件被 memo 的 ObjectView 包着，切语言时父级不会重渲染它（#2920）
  useLocale()
  const zoom = useViewportStore((s) => s.zoom)
  // 「写回原始文件」后 mtime 变化 → URL 变化 → 画布上已放置的同源面板自动重取
  const local = owner.pj === currentProjectId()
  const mtime = useAssetStore((s) => local ? s.byId[obj.fileId]?.mtime : undefined)
  // 基线有效性在会话中翻转也要能唤醒本组件：下面 `needsEngine` 读的
  // `isJustBakedBaseline` 走 getState（不是订阅），而 `/api/panels` 的 mtime
  // 是**整数秒**——外部重写落在同一秒（或保留 mtime 的同步工具）时上面那条
  // 订阅接不到；该变体若已有 exact 渲染，useEngineSync 那一轮 syncEngine 又
  // 零 state 变更。缺这条订阅，画布会把被重写的磁盘原图当基线继续挂着。
  // 只为触发重渲染取值；判据本体仍只有 isJustBakedBaseline 一份。
  const bakedCurrent = useAssetStore((s) => s.byId[obj.fileId]?.baked_current)
  void bakedCurrent
  const editing = useUiStore((s) => s.elementPanelId === obj.id)
  const transport = engineTransport()
  const hasArchive = !transport && hasFigureSnapshotPreview(obj)
  const archiveDisplay = !editing && hasArchive
  // 正文归属：A 的排版在 B 里打开时，渲染 store 里同 fileId / 同 overrides 的
  // B 渲染与 A 共用一个键。显示只能收**正文所属项目**发出的那份——否则 A 的画布
  // 会静默显示 B 的同名图（位图链路早已按 owner.pj 拒收，SVG 这条也得同口径）。
  // 自己那份变体的渲染态（同文件的另一个副本有它自己的一份，互不相干）。
  // `render` 保持不筛项目：PNG 链路有自己的归属闸（请求按 owner.pj 发、响应与
  // `render.projectId` 比对）；**显示**（SVG 与退路）只收正文所属项目的那份。
  const render = usePanelRender(obj)
  const displayRender = previewRenderForProject(render, owner.pj)
  const displayView = usePanelDisplayView(obj, owner.pj)
  // 同一面板改值时可接着显示上一版。整版初开时，另一个副本刚完成的 SVG
  // 却不是这张图的上一版，不能把整页都临时换成第一个副本的样子。
  const siblingFallback = useDocumentStore(s =>
    !editing && displayView?.kind === 'fallback' && displayView.sourceKey !== displayView.currentKey &&
    hasRenderVariant(s.doc.objects, obj.fileId, displayView.sourceKey),
  )
  const bucketRef = useRef(0)

  const rot = panelRotation(obj)
  const { content, image: layout } = panelContentLayout({
    w: mmToWorld(obj.w), h: mmToWorld(obj.h), rotation: rot, crop: canvasPanelCrop(obj),
  })

  const dpr = window.devicePixelRatio || 1
  // 取图档位按整图（未裁剪、未旋转）的显示宽度算
  const needed = layout.width * zoom * dpr
  const bucket = Math.max(bucketRef.current, pickBucket(needed))
  bucketRef.current = bucket

  // 这一版该用哪种预览表示法（ADR 0022）。老后端不返回 `preview` 时是
  // `vector`，下面每一处的行为与从前逐字节相同。
  //
  // **`preview?.` 里那个问号不是防御性冗余，是这条协议的另一半。** 类型上它
  // 是必填，但类型只活在编译期：任何人 `setState` 一个裸 `PanelRender`
  // （老用例、老持久化状态、跨版本的 store）都能造出没有它的对象，而
  // `render?.preview.mode` 只保护 `render`——那时它不是"按 vector 解读"，
  // 是当场 TypeError。实测撞见过。
  // 表示法按**这一格实际收到的渲染**判（PNG 请求由它触发、随后按项目归属拒收）；
  // 挂到画面上的 SVG 仍只取 displayRender。
  const rasterPreview = render?.preview?.mode === 'raster'
  // **这一版没有可显示的矢量 payload**——两个成因，同一条显示策略（位图）：
  //   * `raster`  引擎按硬闸决定不把那份 SVG 读进内存（ADR 0022 不变量 3）；
  //   * `evicted` 这一版画出来过，但它的 SVG 被 renderStore 的字节预算清掉了
  //     （`SVG_RECENT_BUDGET_*`，issue #181 Session 04）。
  // 两种都**不是渲染失败**：manifest 在，命中层在，几何权威仍是 exact manifest。
  // `evicted` 走 displayView 而不是 `render`，因为它只在「这一版就是几何权威」
  // 时成立——退回显示别的变体时那条路是 fallback，与本档无关。
  const bitmapOnly = rasterPreview || displayView?.kind === 'evicted'
  // 编辑态用 SVG（要 gid 命中）；退出后有 override 的用引擎 PNG（imshow 面板不发糊）。
  // 命中层不受影响，见下面的 ElementHitLayer：位图只是画法，几何权威仍是
  // exact manifest（不变量 4）。
  // 重开时不借另一份副本的图。连续编辑期间，允许保留本面板刚刚真正挂载过的那一版，
  // 直到新结果可显示。只保留像素，命中和写操作仍须当前版本的精确几何。
  const paintedEdit = useRef<{ key: string; svg: string } | null>(null)
  const differentVersion = displayView?.kind === 'fallback' && displayView.sourceKey !== displayView.currentKey
  const continuing = differentVersion && owner.still() && paintedEdit.current?.key === displayView.sourceKey &&
    paintedEdit.current.svg === displayView.svg && displayView.svg === displayRender?.svg
  const svgHtml = editing && !bitmapOnly && (!hasArchive || !differentVersion || continuing) ? (displayRender?.svg ?? null) : null
  const panelId = obj.id

  // 文档变了（撤销 / 重置 / 历史跳转）：已提交、还在等图的预览，它代表的正式值若已不在
  // 文档里，就地还原（QA STATE-04-B1）。依赖是渲染键（= overrides 的内容），不是 obj
  // 引用；判据收在 svgPreviewStore。
  const docKey = renderKeyOf(obj)
  useLayoutEffect(() => {
    settleUnbackedCommit(panelId, obj.overrides)
    settleUnbackedPalettePreview(panelId, obj.overrides)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docKey, panelId])

  // 权威渲染失败：等不到那一版 SVG 了，会话就地收尾。
  // 响应损坏时，第一帧就应显示上一张未被临时变换的有效 SVG。正式编辑留在文档。
  const renderStatus = displayRender?.status
  const renderCode = displayRender?.code
  useLayoutEffect(() => {
    if (renderStatus === 'error') settleFailedAuthority(panelId, renderCode)
  }, [renderStatus, renderCode, panelId])
  // 有图内修改、或脚本已领先磁盘文件时，显示都必须走引擎产物。
  // 只带基线的面板除外——磁盘文件已经是那个样子，继续用 /api/render 更省。
  // runtime 面板（ADR 0013）没有磁盘文件：本会话跑过（rev>0）就走引擎产物。
  const kind = panelKind(obj)
  const runtime = kind === 'runtime'
  const tracked = useRenderStore((s) => local && !!s.tracked[obj.fileId])
  // 来源驱动采用 + 零编辑（只有结构性 FRAME）且**不在图内编辑**：显示磁盘原像素，不出引擎图（ADR 0139 §五.1）。
  // 进入图内编辑的那一刻起显示可编辑基础（重画的 SVG + 命中层），拖动预览才看得见；退出编辑且仍是零编辑就回原像素。
  // 超大图（raster / evicted 档）同理：只有编辑态才用引擎位图，编辑外一律原像素。
  const origin = figureOriginFor(obj)
  const currentArtifactIssue = origin === undefined ? artifactValidationIssue(obj) : null
  const originalPixels = !editing && origin === undefined && (isSourceBackedZeroEdit(obj) || needsPngAdmission(obj))
  const needsEngine = !archiveDisplay && !originalPixels &&
    (obj.figureOrigin !== undefined || !!obj.chart || (obj.overrides.length > 0 && !isJustBakedBaseline(obj)) || tracked || runtime)
  // raster 档下**编辑态也要位图**——否则画布上什么都没有。复用的是同一条
  // PNG 链路（按 patches 出图、状态中立、AbortController + objectURL 生命周期），
  // 不另写第二套。
  const useEnginePng = !archiveDisplay && !currentArtifactIssue && !originalPixels &&
    (origin !== undefined || !isAdoptedPanel(obj) || (render?.status !== 'error' && !render?.stale && !!render?.manifest)) &&
    (bitmapOnly ? editing || needsEngine : !editing && needsEngine) && (render?.rev ?? 0) > 0
  // latest 可以暂时显示，却不属于这个副本。把它的 rev / manifest 作为取图依赖，
  // 会让每个还在等候的副本随别人完成再取一遍 PNG，还把别人的清单登记为配对来源。
  // 自己的渲染落地前仍可按当前 overrides 取图显示，不能据此开放几何操作。
  const pngRender = previewRenderForProject(useExactPanelRender(obj), owner.pj)
  const pngSource = pngRender?.manifest ?? null
  const renderRev = pngRender?.rev ?? 0
  // 回答卡里正在调的数值（ADR 0245）：盖一张按新数值画的图，底下的图照旧挂着、只是不显示
  const tuneUrl = useTunePreviewImage(obj, bucket, owner)
  const pngBlob = useEnginePngBlob(obj, bucket, useEnginePng && !siblingFallback, renderRev, pngSource, owner)
  // 位图与配对 SVG 渲染必须在同一项目里（document owner ≠ 活动项目时，PNG 按文档归属
  // 项目取、渲染按活动项目落账——不一致就不收，退 SVG / 近似角标）
  const pngIsCurrent = pngSource !== null && pngBlob.source === pngSource && pngBlob.fileId === obj.fileId &&
    pngBlob.variant === docKey && pngBlob.rev === renderRev && pngBlob.pj === (pngRender?.projectId ?? null)
  // 位图这一格挂什么：当前变体的那张最好；**上一变体的那张只在新图还在路上时
  // 暂挂**（与 Phase F 的 latest 显示退路同一条纪律）。取图一旦失败，就不能再
  // 拿上一变体的位图冒充当前变体——那正是「预览 ≠ 当前 overrides 且不吵」。
  const enginePng =
    pngBlob.url && pngBlob.fileId === obj.fileId && !(isAdoptedPanel(obj) && pngBlob.failed) && !currentArtifactIssue &&
    (pngIsCurrent || (pngBlob.chartRequest === (chartRequestIdentity(obj.chart, obj.chartSource, obj.chartFrame?.renderProfile) ?? null) && sameFigureOrigin(origin, pngBlob.figureOrigin) && !isAdoptedPanel(obj) && !pngBlob.failed && pngBlob.pj === (render?.projectId ?? null))) ? pngBlob.url : null
  // 性能探针（ADR 0075）：位图这一格（raster / evicted / 非编辑态的引擎位图）没有
  // 「SVG 换进 DOM」那一刻，松手 → 图落定要一直量到**这一版自己的位图**加载完
  // （onLoad：取图、解码都已结束）。暂挂的上一变体 / 上一 rev 的那张不算——那是
  // 新图还在路上时的替身，拿它收口就把取图与解码整段漏掉了。
  const pngPaintKey =
    useEnginePng && enginePng && pngIsCurrent
      ? renderKeyOf(obj)
      : null
  // runtime 面板的 stale / cache 状态（只查询，绝不触发脚本执行）
  const activeRuntime = runtime && owner.still()
  const localRuntime = activeRuntime && local
  const known = useRuntimeAssetStore(s => localRuntime ? s.byId[obj.fileId] : undefined)
  const previewNonce = useRuntimeAssetStore(s => localRuntime ? (s.previewNonce[obj.fileId] ?? 0) : 0)
  // 跨项目查看时，同名素材的缓存和注册状态彼此独立。查询结果只随这一代 PanelContent 存活。
  const [foreign, setForeign] = useState<RuntimeAssetState>()
  const runtimeState = local ? known : foreign
  useEffect(() => {
    if (!activeRuntime) return
    if (local) {
      useRuntimeAssetStore.getState().ensure(obj)
      return
    }
    const controller = new AbortController()
    void readRuntimeAssetState(obj, controller.signal, owner.pj).then(state => {
      if (!controller.signal.aborted && owner.still()) setForeign(state)
    })
    return () => controller.abort()
    // PanelContent 按正文归属、文档代次、面板和文件重挂载。编辑值变化不需要重查素材。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRuntime, local, obj.fileId, owner.key])
  // 权威渲染只更新自己项目的状态。
  useEffect(() => {
    if (!localRuntime) return
    const st = useRuntimeAssetStore.getState()
    if (renderStatus === 'ready') st.markFresh(obj.fileId)
    else if (renderStatus === 'error') st.markRerunFailed(obj.fileId)
  }, [localRuntime, renderStatus, obj.fileId])
  // 替代传输给不出可寻址地址时（Codex 内嵌画布里没有 HTTP 服务）退回空串，
  // 此时显示走 SVG——绝不留一个连不上的 URL 让画布挂一个碎图标。
  // runtime 面板只有 cache 里确有预览才给 URL（404 的碎图标比占位符糟）；
  // 未知形态（更新版本文档里的新 fileKind）fail closed：不发任何请求。
  // runtime 面板的 cache 预览**按此刻的 overrides 取**（QA-WIN-21）：后端 GET 版给的是「最近一次渲染」，
  // 撤销回一个前端已画过的变体时它停在撤销前，冷画布就会显示撤销前的图。内嵌画布（transport）没有
  // 这条 HTTP 路，照旧。取到之前 / 没命中这个状态时见 `approxPreview`。
  // 刚进入图内编辑且本版画面尚未到达，继续挂这份归档，避免把未编辑的磁盘原图
  // 闪给用户。编辑渲染照发，归档 SVG 只进图片上下文，不能授权命中或写几何。
  const editingArchive = editing && hasArchive && !svgHtml && !(useEnginePng && enginePng && pngIsCurrent)
  const archived = archiveDisplay || editingArchive
  const archivePreview = useFigureSnapshotPreview(obj, archived, owner)
  const runtimePreview = useRuntimePreview(obj.fileId, obj.overrides, !archived && obj.figureOrigin === undefined && runtime && !transport && !!runtimeState?.cached, previewNonce, undefined, owner)
  const fileSrc =
    !owner.still() ? null :
    archived ? archivePreview.url :
    obj.figureOrigin !== undefined || obj.chart || obj.chartSource !== undefined || kind === 'unknown' || (runtime && !runtimeState?.cached)
      ? null
      : transport
        ? transport.panelSrc(obj.fileId, kind, bucket, mtime)
        : runtime
          ? (runtimePreview.url ?? (runtimePreview.failed ? panelSrc(obj.fileId, kind, bucket, previewNonce, owner.pj) : null))
          : panelSrc(obj.fileId, kind, bucket, mtime, owner.pj)
  // 保存回执把当前位图换成归档 SVG。请求发出到 blob URL 就绪之间不能卸掉
  // 已经解码的 <img>。只续接本次打开、同一面板同一输入真正上屏的图，
  // 不用磁盘原图或别的副本填空。归档开始接管时仍立即撤销位图几何。
  const painted = useRef<{ panel: PanelObject; variant: string; url: string } | null>(null)
  const prior = painted.current
  const waitingForArchive = archiveDisplay && (archivePreview.loading || !!archivePreview.url) &&
    prior !== null && prior.variant === docKey && validFigureSnapshot(obj.figureSnapshot, obj.fileId) &&
    sameFigureInputs(prior.panel, obj)
  const handoff = waitingForArchive && archivePreview.loading ? prior.url : null
  const src = (!archived && useEnginePng && enginePng) || fileSrc || handoff || ''
  // `/api/render` 在候选后端下会以 503 表达背压（child 队列满）；<img> 只看得到「失败」，
  // 有界重试同一地址（`lib/imgRetry`），blob / 磁盘原件失败不在此列
  const retry = useRetryingSrc(src)
  const [failedImage, setFailedImage] = useState<{ src: string; fileId: string } | null>(null)
  const imageLoadFailed = failedImage?.src === retry.src && failedImage.fileId === obj.fileId
  // 引擎位图还没落地（首次渲染刚回来、blob 在路上）或取图失败时，**优先挂
  // 引擎 SVG，而不是退回磁盘原图**：store 里那份 SVG 就是按 overrides 画出来
  // 的（自己这版，或 Phase F 的 latest 退路），磁盘原图才是「脚本原值」——
  // 面板有图内修改时拿它当预览，就是用户报的「预览没有使用 override」。
  // `bitmapOnly`（raster / evicted）没有矢量 payload，不在此列。
  // runtime 面板不在图内编辑时例外（QA-WIN-30）：自己这一版没画过、`render` 退回同文件 `latest` 的另一版
  // （恢复的草稿、刚关掉的排版）时，那份 SVG 是**别的状态的图**——挂上去既压过按此刻 overrides 取的 cache 预览，
  // 又让「近似预览」角标不出声。此时让位给 `fileSrc`（取到之前是占位，取到不是这个状态的图时带角标）。
  const foreignStandby = siblingFallback || (runtime && !editing && displayView?.kind === 'fallback')
  const engineSvgStandby =
    needsEngine && !bitmapOnly && !foreignStandby && !(useEnginePng && enginePng) ? (displayRender?.svg ?? null) : null
  // 一个可寻址地址都拿不到时**退回这一版的权威 SVG**，绝不留一个空 src。
  // Codex 内嵌画布退出图内编辑后正好落在这一格：会话把文件标成 tracked
  // → `useEnginePng` 为真 → MCP 传输拒掉每一次 `previewPngUrl()`，而它的
  // `panelSrc()` 本来就回 null（iframe 里没有 HTTP 服务）。旧写法在这里
  // 解出空串，用户看到的是**图整个消失**。
  // 没有矢量 payload 的那两档除外：`raster` 刻意没有 SVG，`evicted` 的那份刚被
  // 内存预算清掉——这条兜底都不许把**上一版**的矢量图拿来冒充（前者正是硬闸要
  // 拦的 payload，后者会让画布显示另一个变体的图）。
  // 配色的画布预览（ADR 0210 §六，store/palettePreviewStore）：预览期间这张面板改挂**这一版**确切的矢量 SVG，
  // 颜色才有地方画。只认 `exact`——别的变体的图、raster 档、被清掉的那份都不拿来冒充（画不了就由弹层说出来）。
  // 选用之后挂着等图那一段，文档已经换了键、`displayView` 退成 `fallback`（还是刚才画着预览的那一份），
  // 照挂它：新图到之前画面停在预览色上，不先闪回旧色。
  const paletteGen = usePalettePreviewGen(panelId)
  const paletteHeld = usePalettePreviewHeld()
  const paletteSvg =
    paletteGen && svgHtml == null && !bitmapOnly && !foreignStandby
      ? displayView?.kind === 'exact' || (paletteHeld && displayView?.kind === 'fallback')
        ? displayView.svg
        : null
      : null
  const inlineSvg = archived ? null :
    svgHtml ??
    paletteSvg ??
    engineSvgStandby ??
    (src || bitmapOnly || foreignStandby ? null : (displayRender?.svg ?? null))
  const showSvg = inlineSvg != null
  useLayoutEffect(() => {
    if (showSvg || (!waitingForArchive && (!useEnginePng || !enginePng || painted.current?.url !== enginePng))) {
      painted.current = null
    }
  }, [showSvg, waitingForArchive, useEnginePng, enginePng])
  const loadedPngUrl = useRef<string | null>(null)
  const currentPngUrl = pngIsCurrent ? pngBlob.url : null
  useLayoutEffect(() => {
    const store = useMountedPngStore.getState()
    if (showSvg || !useEnginePng || editingArchive) {
      // 等待中若回执被撤销，原节点和 data URL 都没变，浏览器不会再触发 load。
      if (!waitingForArchive) loadedPngUrl.current = null
      // clear 会让几何读取回退到矢量清单。仍显示 PNG 时两套度量可能不同，
      // 等到保存的 SVG 真正切入 DOM 才允许这条回退。
      if (waitingForArchive || editingArchive) store.show(panelId, docKey, renderRev, pngSource, null)
      else store.clear(panelId)
    } else {
      store.show(panelId, docKey, renderRev, pngSource, currentPngUrl)
    }
    return () => store.clear(panelId)
  }, [showSvg, useEnginePng, waitingForArchive, editingArchive, panelId, docKey, renderRev, pngSource, currentPngUrl])
  const pngManifest = pngIsCurrent ? pngBlob.manifest : null
  useLayoutEffect(() => {
    // A cached data URL can stay identical across revisions: it is already decoded.
    if (!showSvg && useEnginePng && pngIsCurrent && pngBlob.url && loadedPngUrl.current === pngBlob.url) {
      useMountedPngStore.getState().loaded(panelId, {
        key: docKey, rev: renderRev, source: pngSource, url: pngBlob.url, manifest: pngManifest,
      })
    }
  }, [showSvg, useEnginePng, pngIsCurrent, pngBlob.url, pngManifest, panelId, docKey, renderRev, pngSource])
  // 同一份字符串 = 同一个 `{__html}` 对象：否则每次重渲都会原样重写 innerHTML，把挂在节点上的
  // 拖动预览抹掉（松手弹回原位，见 `lib/useHtmlMarkup`）。hook 必须在任何提前 return 之前调用
  // 换一版时先把新图里的位图解码好再换（松手后「整张图糊一下」，见 `lib/useDecodedSvg`）
  const mountedSvg = useDecodedSvg(inlineSvg)
  const svgMarkup = useHtmlMarkup(mountedSvg)
  const mountedEditSvg = svgHtml != null ? mountedSvg : null
  useLayoutEffect(() => {
    if (mountedEditSvg === null) paintedEdit.current = null
    else if (displayView?.kind === 'exact' && mountedEditSvg === displayView.svg) {
      paintedEdit.current = { key: displayView.sourceKey, svg: mountedEditSvg }
    }
  }, [mountedEditSvg, displayView])
  // 预览平面与权威 SVG 的接合点：内联 SVG 每换一次就来认领一次。
  // 换上来的正是等的那一版 → 预览功成身退（DOM 已经整个换掉）；还是原来那一版
  // （React 把同一份 SVG 重新插了一遍：面板重挂、标签页切回来）→ 把挂起的预览
  // 重放上去，否则用户刚拖完的元素会凭空弹回原位。判断收在 svgPreviewStore。
  //
  // 依赖只认 svgHtml 与 obj.id，**不能带整个 obj**：obj 每次 commit 都是新引用，
  // 带上它等于每写一条 override 就重放一次预览——而重放会重新采 base，
  // 那时 DOM 上还挂着预览位移，采到的 base 就是「已经挪过的位置」，位移翻倍。
  //
  // 认领的是**真正挂进 DOM 的那一版**（`mountedEditSvg`），不是 store 里刚到的那一版：
  // 换图要等新图的位图解码完（`useDecodedSvg`），这段时间 DOM 上还是旧节点 + 预览位移。
  // layout effect：新 DOM 挂上与重放预览在**同一帧绘制之前**完成——用 passive effect 的话
  // 浏览器可能先画出一帧没有预览的新图（松手弹一下、图例补正时闪一下中间那一版）。
  // 几何交互只认「已经挂上画面」的那一版（`store/mountedSvgStore`）：同一个 layout effect 里
  // 登记，与预览重放同帧、都在绘制之前
  useLayoutEffect(() => {
    useMountedSvgStore.getState().set(panelId, mountedEditSvg)
  }, [mountedEditSvg, panelId])
  useLayoutEffect(() => () => useMountedSvgStore.getState().set(panelId, null), [panelId])
  useLayoutEffect(() => {
    if (mountedEditSvg == null) return
    const st = useRenderStore.getState()
    const cur = activeRenderKey(st, obj)
    reattachPreview(panelId, cur)
    resumeDeferredInFigureDrag(panelId)
    // 性能探针（ADR 0075）：这一版 SVG 已经进了 DOM
    perfRenderPainted(cur)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mountedEditSvg, panelId])
  // 配色预览的接合点：与上面同一类时机（layout effect、绘制之前），换一套方案（代号变）或换了一版 SVG 都重画。
  // 键用的是**挂着的那一版**：图内编辑那张是 activeRenderKey，其它面板是 displayView 的 sourceKey——
  // 挂着等图时新图一到键就变，预览据此退场。没有可挂的矢量 SVG → 记成画不了；有、但还在解码 → 等它挂上再画。
  const paletteKey = svgHtml != null ? null : (displayView?.sourceKey ?? null)
  useLayoutEffect(() => {
    if (!paletteGen) return
    if (inlineSvg == null) {
      markPalettePreviewUnavailable(panelId)
      return
    }
    if (mountedSvg == null || mountedSvg !== inlineSvg) return
    const key = paletteKey ?? activeRenderKey(useRenderStore.getState(), obj)
    reattachPalettePreview(panelId, key)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mountedSvg, inlineSvg, paletteGen, paletteKey, panelId])

  // 面板需要引擎产物（有图内修改 / 脚本领先 / runtime），画布上挂的却是磁盘
  // 原图——这一格必须与「近似预览」同级地诚实说出来（web/AGENTS.md：不许无
  // 提示地拿磁盘原图冒充当前视觉状态）。渲染中 / 失败由既有角标压过本条；
  // runtime 面板另有自己的 stale 语义角标，不在此重复。
  // runtime 例外：挂的若是 cache 里**别的状态**的预览（变体被淘汰 / 旧 cache 配有 overrides / 取预览失败退回
  // 「最近一次」），同样要说出来——否则就是 QA-WIN-21 的无提示旧图。
  // 挂着已保存的 Figure 快照（`archived`）时不问 cache 这条路：那张图是按这组 overrides 冻结的，
  // 取不到才算近似（第一项）；`runtimePreview` 此时没启用、`exact` 恒为 null，不能拿它判。
  const approxPreview =
    (archived && archivePreview.failed) ||
    (!showSvg && imageLoadFailed) ||
    (!runtime && !archived && needsEngine && !showSvg && !(useEnginePng && enginePng) && !!fileSrc) ||
    (runtime && !archived && !transport && !showSvg && !(useEnginePng && enginePng) && !!fileSrc &&
      runtimePreview.exact !== true)

  const figureFramePending = useInteractionStore((s) => s.figureFramePending?.id === panelId)
  // The canvas feedback portal consumes this same transform/opacity chain.
  const contentStyle: CSSProperties = {
    ...content,
    transform: panelTransformCss(panelContentTransform(obj)),
    opacity: obj.opacity ?? undefined,
  }

  return (
    <div
      className="absolute inset-0 overflow-hidden"
      // 预览盖着时在图上动手：先收掉预览，拖动才看得见（拖的是文档里的图）
      onPointerDownCapture={tuneUrl ? stopTunePreview : undefined}
      // 此刻画布挂的是哪一版、是不是这一版自己的精确图。
      // exact = 图与文档同源；fallback = 暂时挂着上一张（几何交互已停摆）。
      // key 过短 hash：变体键里带文件名与 overrides 原文，不落进 DOM。
      data-display={displayView?.kind ?? 'empty'}
      data-display-key={diagnosticHash(displayView?.sourceKey ?? null)}
    >
      <div
        // 整图选择和双击由外层接收。预览 SVG 与 IMG 会在按下、松开之间互换，
        // 若浏览器把它们当成不同的按键目标，连 dblclick 都不会派发。
        // 图内编辑保留命中层，没图时仍让占位提示接收悬停。
        className={cn('absolute overflow-hidden', !editing && (showSvg || !!src) && 'pointer-events-none')}
        // 只收起旧图，角标必须留在外面：尺寸渲染失败也要能看见错误。
        style={figureFramePending ? { ...contentStyle, opacity: 0, pointerEvents: 'none' } : contentStyle}
        // 给 e2e 等就绪：要换引擎位图而当前这版还没到（屏上暂挂 SVG / 上一张）。到达那一刻几何权威会短暂缺席
        data-engine-bitmap={useEnginePng ? (enginePng && pngIsCurrent ? 'current' : 'pending') : undefined}
      >
        {showSvg ? (
          <div
            data-element-svg={obj.id}
            className="absolute"
            style={{ ...layout, maxWidth: 'none', ...(tuneUrl ? { opacity: 0 } : {}) }}
            dangerouslySetInnerHTML={svgMarkup}
          />
        ) : src ? (
          <BufferedImage
            src={retry.src}
            onError={() => {
              setFailedImage({ src: retry.src, fileId: obj.fileId })
              loadedPngUrl.current = null
              if (useEnginePng) useMountedPngStore.getState().show(panelId, docKey, renderRev, pngSource, null)
              retry.onError()
            }}
            onLoad={(url) => {
              setFailedImage((failure) =>
                failure?.src === url && failure.fileId === obj.fileId ? null : failure,
              )
              loadedPngUrl.current = url
              if (useEnginePng && url === enginePng && pngBlob.variant === docKey && owner.still()) {
                painted.current = { panel: obj, variant: docKey, url }
              } else if (archiveDisplay && url === archivePreview.url) {
                painted.current = null
                useMountedPngStore.getState().clear(panelId)
              }
              if (useEnginePng && pngIsCurrent && url === pngBlob.url) {
                useMountedPngStore.getState().loaded(panelId, {
                  key: docKey, rev: renderRev, source: pngSource, url, manifest: pngManifest,
                })
              }
              if (pngPaintKey != null) perfRenderPainted(pngPaintKey, 'png')
            }}
            alt={obj.name ?? obj.fileId}
            className="absolute select-none"
            style={{ ...layout, maxWidth: 'none', ...(tuneUrl ? { opacity: 0 } : {}) }}
          />
        ) : (
          // runtime 面板还没有可显示的产物（cache 未物化 / 已清理），或
          // 未知素材形态：诚实的占位，而不是碎图标或另一个面板的图
          <PanelPlaceholder obj={obj} layout={layout} archive={archived ? (archivePreview.failed ? 'failed' : 'loading') : undefined} />
        )}

        {tuneUrl && (
          <img src={tuneUrl} alt="" draggable={false} className="pointer-events-none absolute select-none" style={{ ...layout, maxWidth: 'none' }} data-tune-preview />
        )}
        {editing && <ElementHitLayer obj={obj} layout={layout} rot={rot} contentStyle={contentStyle} />}
      </div>

      <RenderStatusBadge obj={obj} owner={owner} runtimeState={runtimeState} tunePreview={!!tuneUrl} approx={approxPreview} framePending={figureFramePending} retainedAfterFailure={imageLoadFailed} showsDiskOriginal={!showSvg && !(useEnginePng && enginePng) && !!fileSrc && !archived} />
    </div>
  )
}

/**
 * 引擎位图：**按本面板自己的 overrides** 现出（POST /api/engine/preview_png）。
 *
 * 旧路径是 `<img src=/api/engine/png>`，那个端点从 live figure 直接出图，而
 * live 状态永远只是「最后渲染的那个变体」——画布上放两个同文件不同修改的
 * 副本时，后渲染的那个会把像素喂给前一个。要带上整份 patches 就发不了 GET，
 * 于是改成 fetch blob + objectURL。
 *
 * 新图到位之前一直挂着上一张（失败也保留）：中途置空会让画布闪一下磁盘原图。
 */
function useEnginePngBlob(
  obj: PanelObject,
  bucket: number,
  enabled: boolean,
  rev: number,
  source: Manifest | null,
  owner: PreviewOwner,
): { url: string | null; manifest: Manifest | null; source: Manifest | null; fileId: string | null; variant: string | null; rev: number; failed: boolean; chartRequest: string | null; pj: string | null; figureOrigin?: FigureOrigin } {
  // `variant` 记的是 `url` 那张图**按哪组 overrides**出的：消费方靠它分辨
  // 「暂挂的上一张」与「就是当前这版」。`failed` = 最近一次取图以失败告终
  // （被新请求顶掉的中断不算）——此后上一张不再冒充当前变体，退位给 SVG /
  // 「近似预览」角标，而不是安静地一直挂着。`rev` 同理，记的是这张图按哪一版
  // 渲染出的（性能探针认「这一版自己的图」要它）。`pj` 记的是按哪个项目取的：
  // live 渲染与缓存几何按活动项目落账，异项目的位图不许冒充（document owner ≠ 当前项目）。
  const [state, setState] = useState<{
    url: string | null
    manifest: Manifest | null
    source: Manifest | null
    fileId: string | null
    variant: string | null
    rev: number
    failed: boolean
    chartRequest: string | null
    pj: string | null
    figureOrigin?: FigureOrigin
  }>({ url: null, manifest: null, source: null, fileId: null, variant: null, rev: 0, failed: false, chartRequest: null, pj: null })
  const urlRef = useRef<string | null>(null)
  // 依赖用变体串而不是 overrides 数组：数组每次 commit 都是新引用
  const variant = renderKeyOf(obj)
  const activeOwner = owner.still()
  const { fileId, overrides } = obj

  useEffect(() => {
    if (!enabled || !activeOwner) return
    const ctrl = new AbortController()
    const project = owner
    const chartRequest = chartRequestIdentity(obj.chart, obj.chartSource, obj.chartFrame?.renderProfile) ?? null
    let landed = false
    const transport = engineTransport()
    const origin = figureOriginFor(obj) === undefined ? undefined : structuredClone(figureOriginFor(obj))
    const issue = origin === undefined ? artifactValidationIssue(obj) : null
    const pending = origin !== undefined && (!validFigureOrigin(origin, fileId) || obj.chart !== undefined || obj.chartSource !== undefined)
      ? Promise.reject(new EngineError('Invalid historical Figure input.', '', 'svg_source_unavailable'))
      : origin !== undefined && transport && (!transport.supportsFigureOriginRender || !transport.previewPngSnapshot)
      ? Promise.reject(new EngineError('This host does not support historical Figure inputs.', '', 'svg_source_unavailable'))
      : obj.chartSource !== undefined && !obj.chart
      ? Promise.reject(new EngineError('A chart source requires a chart.', '', 'chart_model_invalid'))
      : obj.chart && transport && (!transport.supportsChartRender || !transport.previewPngSnapshot || (obj.chartSource !== undefined && !transport.supportsChartSourceRender))
      ? Promise.reject(new EngineError('This host does not support paired chart pixels.', '', 'chart_render_unsupported'))
      : issue || (origin === undefined && isAdoptedPanel(obj) && transport)
      ? Promise.reject(new ArtifactValidationError(issue ?? 'unsupported_render_state'))
        : transport
        ? transport.previewPngSnapshot
        ? origin !== undefined
          ? transport.previewPngSnapshot(fileId, structuredClone(overrides), bucket, ctrl.signal, undefined, undefined, structuredClone(origin))
          : obj.chart
          ? obj.chartSource !== undefined
            ? transport.previewPngSnapshot(fileId, structuredClone(overrides), bucket, ctrl.signal, structuredClone(obj.chart), structuredClone(obj.chartSource), undefined, obj.chartFrame?.renderProfile)
            : transport.previewPngSnapshot(fileId, overrides, bucket, ctrl.signal, obj.chart, undefined, undefined, obj.chartFrame?.renderProfile)
          : transport.previewPngSnapshot(fileId, overrides, bucket, ctrl.signal)
        : transport.previewPngUrl(fileId, overrides, bucket, ctrl.signal)
            .then((url) => ({ url, manifest: null }))
      : enginePreviewPngSnapshot(fileId, overrides, bucket, ctrl.signal, { ...(origin === undefined ? artifactRequestFields(obj) : {}), ...(obj.chart ? { chart: structuredClone(obj.chart) } : {}), ...chartSourceFields(obj.chartSource), ...figureOriginFields(obj), ...(obj.chartFrame ? { render_profile: obj.chartFrame.renderProfile } : {}) }, owner.pj)
    void pending
      .then((next) => {
        if (origin !== undefined && (!next.manifest || !('figureOrigin' in next) || !sameFigureOrigin(origin, next.figureOrigin))) {
          URL.revokeObjectURL(next.url)
          throw new EngineError('Mismatched historical Figure pixels.', '', 'svg_source_unavailable')
        }
        if (obj.chart) {
          if (!next.manifest || !('chartRevision' in next) || typeof next.chartRevision !== 'string' || !next.chartRevision) {
            URL.revokeObjectURL(next.url)
            throw new EngineError('The chart response has no paired pixels and geometry.', '', 'chart_render_pair_missing')
          }
          // 位图必须与配对 SVG 渲染同一身份：后端漏带 render_profile 时按 /1 出图，
          // panel_identity 必然不同（chartprofile.identity 含 profile）——不能让它冒充当前变体。
          // 精确那一版还没回来（`paired` 缺席 / 没有 chartRevision）同样拒收：上一变体的
          // manifest 能先把请求发出去，位图若赢了这个竞态，没有精确 revision 就等于放行
          // 一张按旧变体画的图。精确渲染落地后 rev 变化会重新取一次。
          const paired = useRenderStore.getState().byKey[renderKeyOf(obj)]
          if (!paired?.chartRevision || paired.chartRevision !== next.chartRevision) {
            URL.revokeObjectURL(next.url)
            throw new EngineError('The chart pixels do not pair with the current render identity.', '', 'chart_render_pair_missing')
          }
        }
        if (ctrl.signal.aborted || !project.still()) {
          URL.revokeObjectURL(next.url)
          return
        }
        landed = true
        if (urlRef.current) URL.revokeObjectURL(urlRef.current)
        urlRef.current = next.url
        setState({ ...next, source, fileId, variant, rev, failed: false, chartRequest, pj: owner.pj, ...(origin === undefined ? {} : { figureOrigin: origin }) })
      })
      .catch((error) => {
        const guard = adoptionGuardOf(obj)
        if (origin === undefined && !ctrl.signal.aborted && project.still() && guard &&
            (error instanceof ArtifactValidationError || (error instanceof EngineError && error.code === 'artifact_source_unavailable'))) {
          rejectArtifactRenders(fileId, guard, error, variant)
          useMountedPngStore.getState().clear(obj.id)
          setState(s => ({...s,url:null,manifest:null,failed:true}))
          return
        }
        // 失败保留上一张（画布别空掉），但要记下「失败」：中断（deps 变了 /
        // 卸载，signal.aborted）不是失败，真失败才置位
        if (!ctrl.signal.aborted && project.still()) setState((s) => ({ ...s, failed: true }))
      })
    return () => {
      if (!landed) ctrl.abort()
    }
    // overrides 的内容变化由 variant 表达（数组引用每次 commit 都变）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, fileId, variant, bucket, rev, source, owner.key, activeOwner])

  // 卸载时把最后一张还回去，否则每个被删/被切走的面板都留一块 blob
  useEffect(() => () => {
    if (urlRef.current) URL.revokeObjectURL(urlRef.current)
  }, [])

  return state
}

/**
 * 面板换图的双缓冲。
 *
 * 新图加载并解码完成前保留旧图；就绪后与几何权威在同一帧切换。
 *
 * 两个不能改的实现约束：
 *
 * 1. **两个图层常驻、轮流当主角，绝不为旧图现建 `<img>`。**
 *    引擎位图是 blob: URL，`useEnginePngBlob` 在新 URL 到手的同一刻就
 *    `revokeObjectURL` 掉了旧的——这时候现建一个 `<img>` 指过去只会加载失败、
 *    露出一块空白。而**已经解码过**的那个 `<img>` 节点
 *    即使 URL 已失效照样画得出来，所以旧图层必须还是原来那个节点。
 * 2. 新图先在另一层加载；加载并解码完成后才切换，旧层立即隐藏。
 *    失败或被更新的请求取代时，旧图继续显示，迟到的结果不能覆盖新图。
 *
 * 隐藏层 `alt=""` + `aria-hidden`：任何时刻都只有一张图带真实 alt。
 */
function BufferedImage({
  src,
  onError,
  onLoad,
  alt,
  className,
  style,
}: {
  src: string
  /** 当前请求的图加载或解码失败时 */
  onError?: () => void
  /** 当前层加载完成时（同上，只认当前层） */
  onLoad?: (src: string) => void
  alt: string
  className?: string
  style?: React.CSSProperties
}) {
  const [layers, setLayers] = useState<{ a?: string; b?: string; cur: 'a' | 'b'; pending?: 'a' | 'b' }>({
    a: src,
    cur: 'a',
  })
  const [landed, setLanded] = useState<string | null>(null)
  const reported = useRef<string | null>(null)
  const latestSrc = useRef(src)
  latestSrc.current = src
  const layersRef = useRef(layers)
  layersRef.current = layers
  const imageRefs = useRef<{ a: HTMLImageElement | null; b: HTMLImageElement | null }>({ a: null, b: null })

  useEffect(() => {
    setLayers((l) => {
      if (l[l.cur] === src) return { ...l, pending: undefined }
      const pending = l.cur === 'a' ? 'b' : 'a'
      return { ...l, [pending]: src, pending }
    })
  }, [src])

  // 几何权威只能在新图真正切入 DOM 后登记，不能在排队更新时提前开放命中。
  useLayoutEffect(() => {
    if (landed && layers[layers.cur] === landed && src === landed && reported.current !== landed) {
      reported.current = landed
      onLoad?.(landed)
    }
  }, [landed, layers, src, onLoad])

  const loaded = (k: 'a' | 'b', layerSrc: string, img: HTMLImageElement) => {
    if (layersRef.current.cur === k && layersRef.current[k] === layerSrc) {
      if (latestSrc.current === layerSrc) onLoad?.(layerSrc)
      return
    }
    const ready = typeof img.decode === 'function' ? img.decode() : Promise.resolve()
    void ready.then(() => {
      const current = layersRef.current
      if (latestSrc.current !== layerSrc || current.pending !== k || current[k] !== layerSrc) return
      setLayers({ ...current, cur: k, pending: undefined })
      setLanded(layerSrc)
    }).catch(() => {
      if (latestSrc.current === layerSrc && layersRef.current.pending === k) onError?.()
    })
  }

  // A → B → A can reuse the existing hidden node without changing its src.
  // Browsers then emit no second load event, so explicitly decode that loaded
  // node before promoting it. A failed/incomplete image still waits for events.
  useEffect(() => {
    const k = layers.pending
    const img = k && imageRefs.current[k]
    const layerSrc = k && layers[k]
    if (k && img && layerSrc && img.complete && img.naturalWidth > 0) loaded(k, layerSrc, img)
    // The layer state identifies the requested node; callbacks are refreshed on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layers.pending, layers.a, layers.b])

  // key 固定为 'a'/'b'，重排只是移动节点，不重挂、不丢已解码的那一帧。
  const order: ('a' | 'b')[] = layers.cur === 'a' ? ['a', 'b'] : ['b', 'a']

  return (
    <>
      {order.map((k) => {
        const layerSrc = layers[k]
        // 还没用过的那一层不渲染：<img> 不给 src 会去请求当前页面地址
        if (!layerSrc) return null
        const isCur = k === layers.cur
        const isPending = k === layers.pending
        return (
          <img
            key={k}
            ref={(node) => { imageRefs.current[k] = node }}
            src={layerSrc}
            alt={isCur ? alt : ''}
            aria-hidden={isCur ? undefined : true}
            onError={(event) => {
              // 取不到图时不露出浏览器自带的裂图图标与替代文字（会和「渲染失败」角标叠在一起）
              event.currentTarget.toggleAttribute('data-broken', true)
              if ((isCur || isPending) && latestSrc.current === layerSrc) onError?.()
            }}
            onLoad={(event) => {
              event.currentTarget.toggleAttribute('data-broken', false)
              loaded(k, layerSrc, event.currentTarget)
            }}
            draggable={false}
            className={cn(
              className,
              'data-broken:invisible',
              !isCur && 'pointer-events-none',
            )}
            style={isCur ? style : { ...style, opacity: 0 }}
          />
        )
      })}
    </>
  )
}

type Layout = { width: number; height: number; left: number; top: number }

/**
 * 归档加载期间不引导用户再次双击运行脚本。其余沿用
 * runtime 面板还没有任何可显示产物时的占位（重开后 cache 被清 / 从未物化 /
 * 未知素材形态）。一块中性的虚线框 + 脚本名——诚实说明「这张图由脚本生成、
 * 还没在本机跑」，双击进入编辑即触发 lazy build（现有交互，不另设按钮）。
 */
function PanelPlaceholder({ obj, layout, archive }: {
  obj: PanelObject
  layout: Layout
  archive?: 'loading' | 'failed'
}) {
  useLocale()
  const script = obj.source?.script ?? obj.script ?? ''
  const opening = useChartOpening(obj)
  const rp = (key: string, values?: Record<string, unknown>) =>
    translate(`runtimePanel.${key}`, { ns: 'workspace', ...(values ?? {}) })
  return (
    <div
      // 自己就是一张小纸片：底是**不透明**的纸色（`bg-paper-tint` = paper-ink 3% 混进纸），墨是 paper-ink 一族——
      // 占位框被拖到页面外、落在暗色画布上时也不是深字压深底（半透明的 `bg-paper-ink/N` 会透出画布；宪法第二十八节）
      data-runtime-placeholder={archive ? undefined : ''}
      data-archive-placeholder={archive}
      className="absolute flex flex-col items-center justify-center gap-1 rounded-sm border border-dashed border-paper-ink/25 bg-paper-tint p-2 text-center"
      style={{ ...layout, maxWidth: 'none' }}
    >
      {archive || opening ? (
        <span className="text-xs text-paper-ink-2">
          {archive !== 'failed'
            ? translate('renderProgress.preparing', { ns: 'workspace' })
            : translate('prep.convert.noPreview', { ns: 'workspace' })}
        </span>
      ) : (
        <>
          <span className="text-xs text-paper-ink-2">{rp('placeholder')}</span>
          {script && (
            <span className="w-full min-w-0 font-mono text-xs text-paper-ink-3" title={script}>
              <MiddleEllipsis text={script} kind="path" title={false} className="text-center" />
            </span>
          )}
          <span className="text-xs text-paper-ink-3">{rp('placeholderHint')}</span>
        </>
      )}
    </div>
  )
}

/**
 * 编辑态的透明命中层：用 manifest bbox 做命中测试（面积小者优先、
 * axes 降权），不依赖 SVG 内部结构。
 *
 * **命中必须打在几何权威上**（issue #131）。命中不是只读的：命中完就是拖动、
 * 就是整组平移、就是框选出一个待对齐的选区——全都以那份 bbox 起算。退回来的
 * 上一版 manifest 会让「点到的」和「看到的」是两个元素，拖出来的位移也以旧
 * 锚点起算。权威没就位时不 hover、不按旧清单命中或框选；刚拖过的同一元素
 * 可以继续收相对位移意图，等当前权威到达才重算并提交。
 */
/** 权威缺席期间记下的单击多久内还算数：渲染一般几百毫秒，超过这个说明用户早已去做别的 */
const PENDING_CLICK_TTL_MS = 4000
const sameGids = (a: readonly string[], b: readonly string[]) => a.length === b.length && a.every((g, i) => g === b[i])

function ElementHitLayer({
  obj,
  layout,
  rot,
  contentStyle,
}: {
  obj: PanelObject
  layout: Layout
  rot: PanelRotation
  contentStyle: CSSProperties
}) {
  perfCount('render.ElementHitLayer')
  // 换图解码那几帧（新权威已到、画面还是旧图）停摆，见 store/mountedSvgStore
  const manifest = useDisplayedExactManifest(obj)
  const setHoverGid = useInteractionStore((s) => s.setHoverGid)
  const zoom = useViewportStore((s) => s.zoom)
  const ref = useRef<HTMLDivElement>(null)
  /** 框选带（本层局部 px；世界层随 zoom 缩放，画框时线宽反除保持 1 屏幕 px） */
  const [band, setBand] = useState<{ l: number; t: number; w: number; h: number } | null>(null)
  /** 指针悬在某条边框的内 / 外侧命中带上（Prompt 16）：高亮 + 说明 + 点击即切 */
  const [spineHover, setSpineHover] = useState<SpineHover | null>(null)
  const interacting = useInteractionStore((s) => s.kind !== 'none')
  useEffect(() => {
    if (interacting) setSpineHover(null)
  }, [interacting])
  /** 权威缺席期间落空的单击（#2736）：分数坐标 + 按下时的选区，权威就位时补做 */
  const pendingClick = useRef<{ fx: number; fy: number; at: number; selected: readonly string[] } | null>(null)

  /** 一个分数单位对应的屏幕像素：命中带按屏幕像素定宽，zoom 变了带不变 */
  const zoneScale = { pxPerFracX: layout.width * zoom, pxPerFracY: layout.height * zoom }

  /**
   * 边框命中区只在 `pickElement` 命中 figure（图外空白、偏出去的边框）或那条边
   * 所属的子图本身（含铺满它的位图）时才算：文字 / 曲线 / 别的子图 / 刻度文字
   * 永远高优先级——它们才是用户点到的东西。
   */
  const spineZoneUnder = (
    fx: number,
    fy: number,
    pointerType: string | undefined,
    picked: ManifestElement | null,
  ): SpineHover | null => {
    const widths = zoneWidthsFor(pointerType)
    const allow = (gid: string) =>
      !picked || picked.gid === 'figure' || picked.gid === gid || picked.geom_gid === gid
    const pick = pickSpineZone(manifest, fx, fy, zoneScale, widths, allow)
    if (!pick) return null
    const model = readAxesTickModel(manifest, obj.overrides, pick.gid)
    const state = model?.sides[pick.hit.side]
    if (!model || !state) return null
    const zone = pick.hit.zone
    const plan = zone === 'neutral' ? null : toggleSidePlan(model, pick.hit.side, zone)
    if (zone !== 'neutral' && !plan) return null
    const spinesOf = manifest!.elements.find((e) => e.gid === pick.gid)!.spines!
    return {
      gid: pick.gid,
      tickGid: model.tickGid[axisOfSide(pick.hit.side)],
      side: pick.hit.side,
      zone,
      geom: pick.geom,
      plan,
      widths,
      on: zone === 'inner' ? state.inward : zone === 'outer' ? state.outward : state.visible,
      coupledGeoms: (plan?.effect.coupled ?? [])
        .map((sd) => ({ side: sd, geom: spinesOf[sd] }))
        .filter((c): c is { side: SpineSide; geom: SpineGeom } => !!c.geom),
    }
  }

  /**
   * 屏幕点 → 内容分数坐标。旋转后 getBoundingClientRect 给的是轴对齐外框，
   * 90/270 时它的长宽正是内容长宽的互换，所以绕中心反向旋转即可还原。
   */
  const frac = (e: { clientX: number; clientY: number }, host: HTMLElement | null = ref.current) => {
    const r = host!.getBoundingClientRect()
    const w = rotationSwaps(rot) ? r.height : r.width
    const h = rotationSwaps(rot) ? r.width : r.height
    // 画这张图的变换（先翻转再旋转）整个反过来：翻转面板上点哪儿就命中画面上那儿的元素，不是它的镜像
    const [u, v] = pageToContentVec(
      panelContentTransform(obj),
      e.clientX - (r.left + r.width / 2),
      e.clientY - (r.top + r.height / 2),
    )
    return { fx: u / w + 0.5, fy: v / h + 0.5 }
  }

  /**
   * 图内元素框选：从空白处（命中 figure）按住拖出选择带，框到的元素整组选中。
   * 容器（axes/axes3d）的 bbox 盖着整块绘图区，相交即选会让任何框选都混进
   * 宿主子图，所以容器要求**整个落进框里**才入选；其余元素相交即选。
   * shift 起手 = 加选（并入既有选区）；没拖动就是普通点空白，回落到 figure。
   */
  const startBandSelect = (e: React.PointerEvent) => {
    const additive = e.shiftKey
    const ui = useUiStore.getState()
    const base = additive ? [...ui.selectedGids] : []
    const origin = frac(e)
    useInteractionStore.getState().begin('marquee')

    trackPointer(e, {
      onMove: (ev) => {
        const cur = frac(ev)
        const r = {
          x: Math.min(origin.fx, cur.fx),
          y: Math.min(origin.fy, cur.fy),
          w: Math.abs(cur.fx - origin.fx),
          h: Math.abs(cur.fy - origin.fy),
        }
        setBand({
          l: r.x * layout.width,
          t: r.y * layout.height,
          w: r.w * layout.width,
          h: r.h * layout.height,
        })
        if (!manifest) return
        const hits = manifest.elements
          .filter((el) => {
            if (!isMultiSelectable(el, obj.lockedGids)) return false
            // 图内独立箭头按线本身与框选带相交，不用一大块空白 bbox
            if (el.arrow_endpoints && el.arrow_endpoints.length >= 2) {
              return segIntersectsRect(el.arrow_endpoints[0], el.arrow_endpoints[1], r)
            }
            // 有真实路径的（曲线 / 填充 / 独立形状）按**路径**与框相交，同理：
            // 一条 U 形曲线的 bbox 中间那块全是空白，框在那儿不该圈中它
            if (el.geometry) return geomHitsRect(el.geometry, r)
            const [bx, by, bw, bh] = el.bbox
            if (el.role === 'axes' || el.role === 'axes3d') {
              return bx >= r.x && by >= r.y && bx + bw <= r.x + r.w && by + bh <= r.y + r.h
            }
            return bx < r.x + r.w && bx + bw > r.x && by < r.y + r.h && by + bh > r.y
          })
          .map((el) => el.gid)
        ui.setSelectedGids([...new Set([...base, ...hits])])
      },
      onEnd: (moved) => {
        useInteractionStore.getState().end()
        setBand(null)
        if (!moved && !additive) ui.setSelectedGid('figure')
      },
    })
  }

  /** 主键按下：选中 / ⌥ 轮换 / 切刻度 / 框选 / 起拖（过期守卫见 guardStale） */
  const onPrimaryDown = guardStale(obj, (e: React.PointerEvent) => {
    e.stopPropagation()
    const { fx, fy } = frac(e)
    const hit = pickElement(manifest, fx, fy, obj.lockedGids)
    const ui = useUiStore.getState()
    // ⌥ 点击 = 在压在这一点上的重叠候选之间轮换（issue #216）。**排在边框
    // 命中区之前**：孪生轴与宿主的边框线逐位重合，正是最需要轮换的那一点，
    // 让位给「切这一边的刻度」的话用户永远换不到 twin 容器上。⇧ 归加选，
    // 两个修饰键各管一件事；⌥ 只换选中，不起拖动（这一层的 ⌥ 此前没有语义，
    // 拖动照旧不按修饰键分档）。
    if (e.altKey && !e.shiftKey && cycleOverlapAt(obj, fx, fy)) {
      setSpineHover(null)
      return
    }
    // 边框的内 / 外侧命中带：一次点击 = 切这一边的向内 / 向外刻度（一条历史）。
    // 选中落到那条边所属的子图上（刻度卡随之出现、状态同源，ADR 0035）；只有
    // 已经选着**这个子图本身或这条边那条轴的刻度组**时才不动选区——两者的
    // 属性页都带刻度卡。以前写成 `startsWith(`${gid}.`)`，把子图名下的散点 /
    // 图例 / 文字全算了进去：选着散点点边框带，刻度切了、选区却留在散点上，
    // 刻度卡不出现、60 段轮廓原样留在覆盖层（issue #343）。
    // 中线（neutral）不切刻度，走下面的普通选中。
    const zone = spineZoneUnder(fx, fy, e.pointerType, hit)
    if (zone && zone.zone !== 'neutral' && zone.plan) {
      applyTickSidePlan(obj.id, zone.plan)
      const sel = ui.selectedGids.length === 1 ? ui.selectedGids[0] : null
      const keep = sel === zone.gid || sel === zone.tickGid
      if (!keep) ui.setSelectedGid(zone.gid)
      setSpineHover(null)
      return
    }
    if (zone && zone.zone === 'neutral' && (!hit || hit.gid === 'figure')) {
      // 偏出去的边框线本身：点它选中它的子图（框内那条本来就会命中子图）
      ui.setSelectedGid(zone.gid)
      return
    }
    // 这一下可能是双击的前半：选中会换左右栏、挪画面，第二下仍要算给这里（`carriedDoubleClick`）
    if (!e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey && hit && hit.gid !== 'figure') {
      disarmDoubleClick.current()
      disarmDoubleClick.current = armCarriedDoubleClick(e, (up) => carriedDoubleClick.current(fx, fy, up))
    }
    // shift 加选放开到任何具体元素（曲线、柱形系列、误差棒都要能多选，
    // 批量改颜色/线宽靠它）。figure 除外——它是兜底命中，混进多选没有意义。
    // 加选不挑几何能力：对齐与整组平移那边由 alignEntries 自行过滤，
    // 非几何元素进了选区也不会搅乱它们。
    if (e.shiftKey && hit && hit.gid !== 'figure') {
      ui.toggleSelectedGid(hit.gid)
      return
    }
    // 空白处（兜底命中 figure）按下 → 拖出框选带；点一下不拖仍是选中 figure
    if (!hit || hit.gid === 'figure') {
      startBandSelect(e)
      return
    }
    // 拖多选里的任一成员 = 整组平移，且不改动选择（与画布层多选拖动一致）。
    // 选中的是一个**组**（从元素树选的）时同理：拖它的任一成员 = 整组走；
    // 只点不拖 = 钻进去选中那个成员——选中子图不会误触发组操作，反过来也一样。
    // 组的「任一成员」含成员子图里的东西（线、标题、图例…，`entryUnder` 沿真实父级找）；
    // 普通多选仍只认点到的正是选中的那一个
    const groupSelected = selectionHasGroup(manifest, ui.selectedGids)
    // 选中的组不能整体变换（`groupTransformBlocked`：锁定 / 落位不归 Tavotto 管 / 成员不全）
    // 而按在组里：点一下照常钻进去，拖起来按原因说一句——不落到下面的单选分派、把能动的
    // 那个成员单独拖走
    const blocked = groupSelected ? blockedGroupsIn(obj, manifest, ui.selectedGids) : []
    const blockedHit =
      hit && manifest
        ? blocked.find((b) => entryUnder(manifest, b.group.members, hit) !== null)
        : undefined
    if (hit && blockedHit) {
      explainBlockedGroupDrag(e, blockedHit.reason, () => useUiStore.getState().setSelectedGid(hit.gid))
      return
    }
    if (hit && manifest && (ui.selectedGids.length > 1 || groupSelected)) {
      const entries = alignEntries(obj, manifest, ui.selectedGids)
      // 祖先链匹配只对选中组展开出来的成员生效（`claimedBySelectedGroups`：成员本身，或几何落在
      // 成员上的色条 / 位图）——entries 里同时混着散选的条目（组 + 一张无关子图一起选中时），
      // 那些散选条目只认精确命中，否则点无关子图里的一条线也会被当成它的后代（Codex #691）。
      const claimed = claimedBySelectedGroups(manifest, ui.selectedGids)
      const groupMemberKeys = entries.filter((en) => claimed(en.key)).map((en) => en.key)
      const looseKeys = new Set(entries.filter((en) => !claimed(en.key)).map((en) => en.key))
      const inSelection = entryUnder(manifest, groupMemberKeys, hit) !== null || looseKeys.has(geomGid(hit))
      if (entries.length > 1 && inSelection) {
        startElementGroupMove(
          e,
          obj,
          entries,
          layout,
          groupSelected ? () => useUiStore.getState().setSelectedGid(hit.gid) : undefined,
        )
        return
      }
    }
    // 点已经在多选里的成员不收敛选区（与画布对象层的 ObjectView 一致）：
    // 「框好一组再挨个确认」是常见动作，点一下就把批量表单收掉等于惩罚确认。
    // 收窄多选仍有退路——点图内空白命中 figure 即可。
    const keepSelection = !!hit && ui.selectedGids.length > 1 && ui.selectedGids.includes(hit.gid)
    if (!keepSelection) ui.setSelectedGid(hit?.gid ?? 'figure')
    // 保持选区归保持选区，该拖的照样拖：位图没有自己的几何属性，拖它等于拖宿主
    // 子图。按哪一种平移走只在 `inFigureMoveOf` 判（方向键微调认的是同一处）
    // 引线（位置不是数据、出逐点的线）：按下拖的是离指针最近的那一段，不是整条
    // （用户 2026-11-19）。整条平移走方向键 / 与别的元素一起多选拖（`inFigureMoveOf` → lineMove）
    const linePts = hit && hit.draggable && !keepSelection ? linePointsOf(obj, hit) : null
    if (hit && linePts) {
      startLineEdit(e, obj, hit, layout, { kind: 'segment', index: nearestLineSegment(linePts, fx, fy, layout) })
      return
    }
    if (hit) startInFigureDrag(e, obj, manifest, hit, layout)
  })

  /** 双击落在这一点上要做的事：引线加拐点 / 带文字的元素快速改字 */
  const doubleClickAt = (fx: number, fy: number, at: { clientX: number; clientY: number }) => {
    const hit = pickElement(manifest, fx, fy, obj.lockedGids)
    // 双击引线的一段 = 在那里加一个拐点（拐点上的双击归覆盖层的手柄：删掉它）
    if (hit?.draggable && hit.line_points) {
      useUiStore.getState().setSelectedGid(hit.gid)
      insertLineBend(obj, hit, fx, fy, layout)
      return
    }
    // 双击带文字内容的元素 = 快速改字：弹层聚焦内容输入框
    if (!hit?.editable.some((f) => f.prop === 'text' && f.type === 'text')) return
    useUiStore.getState().setSelectedGid(hit.gid)
    openQuickEdit({ kind: 'element', panelId: obj.id, gid: hit.gid, focusText: true }, at)
    emitActivity({ kind: 'figure.text_quick_edit' })
  }
  // 版面挪过的那次双击在第二下松手时才落地：认那一刻最新的一份对象与清单
  const carriedDoubleClick = useRef<(fx: number, fy: number, up: PointerEvent) => void>(() => {})
  carriedDoubleClick.current = (fx, fy, up) =>
    guardStale(obj, (e: PointerEvent) => doubleClickAt(fx, fy, e))(up)
  const disarmDoubleClick = useRef<() => void>(() => {})
  useEffect(() => () => disarmDoubleClick.current(), [])

  // 权威没就位的这段（换图源 / 自动重画后那一次渲染在飞，约 100–500 ms）里落下的单击：记下点的位置，权威一到就按新几何补做一次选中（#2736）。
  // 只补做**没有修饰键的单击**；期间用户自己改了选区、或超过 `PENDING_CLICK_TTL_MS` 都不补，不替他做过期的决定
  useEffect(() => {
    const p = pendingClick.current
    if (!manifest || !p) return
    pendingClick.current = null
    if (Date.now() - p.at > PENDING_CLICK_TTL_MS) return
    if (!sameGids(useUiStore.getState().selectedGids, p.selected)) return
    const hit = pickElement(manifest, p.fx, p.fy, obj.lockedGids)
    // 与就绪态的按下处理同一条：点在已在多选里的成员上不收敛选区
    const sel = useUiStore.getState().selectedGids
    if (hit && hit.gid !== 'figure' && !(sel.length > 1 && sel.includes(hit.gid))) useUiStore.getState().setSelectedGid(hit.gid)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在权威就位那一刻补做
  }, [manifest])

  // 权威没就位：绝不透传到整图。已选元素的连续拖动只记意图，落笔等精确几何。
  if (!manifest) {
    return (
      <div
        className="absolute"
        style={{ ...layout, cursor: 'progress' }}
        data-authority="syncing"
        onPointerDown={(e) => {
          if (e.button !== 0) return
          e.stopPropagation()
          if (!startDeferredInFigureDrag(e, obj, layout)) {
            if (!e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey) {
              const { fx, fy } = frac(e, e.currentTarget)
              pendingClick.current = { fx, fy, at: Date.now(), selected: useUiStore.getState().selectedGids }
            }
            useUiStore.getState().setStatus(msg('stylePanel.waitingRender', undefined, 'workspace'), 'progress')
          }
        }}
        onContextMenu={(e) => { e.preventDefault(); e.stopPropagation() }}
        onDoubleClick={(e) => e.stopPropagation()}
      />
    )
  }

  return (
    <div
      ref={ref}
      className="absolute"
      style={{ ...layout, cursor: 'crosshair' }}
      data-authority="ready"
      onPointerMove={(e) => {
        if (useInteractionStore.getState().kind !== 'none') return
        const { fx, fy } = frac(e)
        const hit = pickElement(manifest, fx, fy, obj.lockedGids)
        const zone = spineZoneUnder(fx, fy, e.pointerType, hit)
        setSpineHover((prev) => (sameSpineHover(prev, zone) ? prev : zone))
        // 悬在边框带上时高亮的是那条边所属的子图（偏出去的边框 pickElement 命中
        // 的是 figure，不补这一步用户看不出「这条线是谁的」）
        setHoverGid(zone?.gid ?? hit?.gid ?? null)
        if (ref.current) {
          ref.current.style.cursor =
            zone && zone.zone !== 'neutral'
              ? 'pointer'
              : hit?.draggable || hit?.resizable || hit?.arrow_endpoints
                ? 'move'
                : 'crosshair'
        }
      }}
      onPointerLeave={() => {
        setHoverGid(null)
        setSpineHover(null)
      }}
      // 读闭包 obj / manifest 的三个处理器都先过 guardStale（清单与不经它的理由见那里）：
      // 捕获阶段刚把方向键微调那一段提交掉时，选中、切刻度、起拖、快速编辑都不许拿旧几何算
      onPointerDown={(e) => {
        // 非主键不读几何，而且要冒到画布（中键平移）；右键读几何的是下面的 contextmenu
        if (e.button !== 0) return
        onPrimaryDown(e)
      }}
      onContextMenu={guardStale(obj, (e: React.MouseEvent) => {
        e.preventDefault()
        e.stopPropagation()
        const { fx, fy } = frac(e)
        const gid = pickElement(manifest, fx, fy, obj.lockedGids)?.gid ?? 'figure'
        const ui = useUiStore.getState()
        // 已在多选里就保持多选（属性页跟着它走），否则先选中再弹
        if (!ui.selectedGids.includes(gid)) ui.setSelectedGid(gid)
        openQuickEdit({ kind: 'element', panelId: obj.id, gid }, e)
      })}
      onDoubleClick={guardStale(obj, (e: React.MouseEvent) => {
        // 始终拦下：不能让外层 ObjectView 的双击把编辑态切成裁剪/重进编辑
        e.stopPropagation()
        // ⌥ 双击 = 连着轮换两下，**不进快速改字**。两个 pointerdown 已经各换了
        // 一次选中，这里再弹一个内容输入框的话，用户要的是「换一个」，拿到的却是
        // 一次没要的编辑——而且弹层认的是 `pickElement` 的结果（重叠时恒为宿主），
        // 与刚刚轮换到的那一个根本不是同一个元素。「⌥ 只换选中」不给双击破例。
        if (e.altKey && !e.shiftKey) return
        const { fx, fy } = frac(e)
        doubleClickAt(fx, fy, e)
      })}
    >
      {band && (
        <div
          className="pointer-events-none absolute"
          style={{
            left: band.l,
            top: band.t,
            width: band.w,
            height: band.h,
            // 本层随世界 zoom 缩放，线宽反除才是屏幕上恒定的 1px。
            // 颜色是 sel：画布层的彩色线只有一种（2026-09-15 打磨 C2，与 OverlaySvg 的
            // 元素框 / 端点 / 手柄同源）
            // 图内框选也是实线（2026-10-07 设计审计 §10.1：虚线只给暂定的东西）
            border: `${1 / zoom}px solid var(--color-sel)`,
            background: 'color-mix(in srgb, var(--color-sel) 6%, transparent)',
          }}
        />
      )}
      {!interacting && spineHover && spineHover.zone !== 'neutral' && (
        <SpineZoneFeedback obj={obj} hover={spineHover} layout={layout} zoom={zoom} rot={rot} contentStyle={contentStyle} />
      )}
    </div>
  )
}

/** 指针悬在边框命中带上的那一刻：谁的、哪条边、哪个带、点下去会发生什么 */
interface SpineHover {
  gid: string
  /** 这条边那条轴的刻度组 gid（`axes_0.xticks`）；引擎没发那条轴的刻度元素时缺席 */
  tickGid: string | undefined
  side: SpineSide
  zone: SpineZone
  geom: SpineGeom
  plan: SidePlan | null
  widths: ZoneWidths
  /** 这个带对应的刻度此刻开着没有（neutral 时是这一边显不显示） */
  on: boolean
  /** 方向那一步会连带改到的同轴另一边 */
  coupledGeoms: { side: SpineSide; geom: SpineGeom }[]
}

/**
 * 状态文字相对带中点的位移（屏幕像素系，随 1/zoom 一起缩放）。**往框里推**：
 * 往外推会撞上刻度文字那一排、再往外就出了面板的裁剪框（面板内容
 * overflow hidden），实测下边的文字整个被裁掉。框里只在 hover 那一刻盖住一点
 * 数据，指针一走就没了。
 */
const LABEL_SHIFT: Record<SpineSide, string> = {
  top: 'translate(-50%, 90%)',
  bottom: 'translate(-50%, -130%)',
  left: 'translate(28px, -50%)',
  right: 'translate(calc(-100% - 28px), -50%)',
}

const sameSpineHover = (a: SpineHover | null, b: SpineHover | null) =>
  a === b ||
  (!!a &&
    !!b &&
    a.gid === b.gid &&
    a.side === b.side &&
    a.zone === b.zone &&
    a.on === b.on &&
    a.coupledGeoms.length === b.coupledGeoms.length)

const spineTip = (key: string, values?: Record<string, unknown>) =>
  translate(`spineZone.${key}`, { ns: 'workspace', ...(values ?? {}) })

/**
 * 边框命中带的 hover 反馈（Prompt 16 §四）：
 *   * 将被控制的那条带高亮（实心），方向那一步连带的同轴另一边浅色一起亮
 *     ——matplotlib 的方向是整条轴的，装作每边独立就是骗人；
 *   * 一行状态文字说清「哪边 · 向内 / 向外 · 现在开着 / 关着 · 点击会怎样」，
 *     不只靠 cursor；文字随面板旋转反转回来，180° 的面板上也读得正；
 *   * 没有任何过渡动画（reduced motion 下也不会闪），只随指针出现 / 消失；
 *   * 只在 hover 期间存在，不常驻遮挡图形。
 */
function SpineZoneFeedback({
  obj,
  hover,
  layout,
  zoom,
  rot,
  contentStyle,
}: {
  obj: PanelObject
  hover: SpineHover
  layout: Layout
  zoom: number
  rot: PanelRotation
  contentStyle: CSSProperties
}) {
  useLocale()
  const labelRef = useRef<HTMLDivElement>(null)
  const [feedbackRoot, setFeedbackRoot] = useState<HTMLElement | null>(null)
  useLayoutEffect(() => {
    // Stay in the same persistent canvas tab, outside this panel's stacking
    // context. A body portal would outlive the tab's CSS visibility boundary.
    setFeedbackRoot(labelRef.current?.closest('[data-object-id]')?.parentElement ?? null)
  }, [])
  const scale = { pxPerFracX: layout.width * zoom, pxPerFracY: layout.height * zoom }
  const zone = hover.zone as 'inner' | 'outer'
  const strip = (side: SpineSide, geom: SpineGeom, strong: boolean) => {
    const r = zoneRectFrac(side, geom, zone, scale, hover.widths)
    return (
      <div
        key={side}
        data-spine-zone={side}
        data-spine-zone-kind={zone}
        data-spine-zone-strong={strong ? 'true' : 'false'}
        className="pointer-events-none absolute"
        style={{
          left: r.x * layout.width,
          top: r.y * layout.height,
          width: r.w * layout.width,
          height: r.h * layout.height,
          // 同 C2：落点高亮也是画布层的指示物，与元素框同一种蓝
          background: strong
            ? 'color-mix(in srgb, var(--color-sel) 28%, transparent)'
            : 'color-mix(in srgb, var(--color-sel) 12%, transparent)',
          outline: strong ? `${1 / zoom}px solid var(--color-sel)` : undefined,
        }}
      />
    )
  }
  const e = hover.plan?.effect
  const sideName = translate(`tick.side.${hover.side}`, { ns: 'inspector' })
  const dirName = translate(`tick.dir.${zone === 'inner' ? 'in' : 'out'}`, { ns: 'inspector' })
  const state = spineTip(hover.on ? 'stateOn' : 'stateOff')
  const action = e
    ? spineTip(e.hides ? 'willHide' : e.on ? 'willOn' : 'willOff')
    : ''
  const coupled = e?.coupled.length
    ? spineTip('coupled', {
        sides: listJoin(e.coupled.map((sd) => translate(`tick.side.${sd}`, { ns: 'inspector' }))),
      })
    : ''
  const text = spineTip('label', { side: sideName, dir: dirName, state, action })
  // 文字锚在这条带的中点外侧一点；随面板旋转反转回来，并按 1/zoom 缩放保持字号
  const r = zoneRectFrac(hover.side, hover.geom, zone, scale, hover.widths)
  const cx = (r.x + r.w / 2) * layout.width
  const cy = (r.y + r.h / 2) * layout.height
  const label = (
    <div
      ref={labelRef}
      role="status"
      data-spine-zone-label={hover.side}
      className={cn(
        'pointer-events-none absolute z-sticky whitespace-nowrap rounded-sm bg-surface px-1.5 py-0.5',
        'text-xs leading-4 text-ink shadow-pop',
      )}
      style={{
        left: cx,
        top: cy,
        transform: `${LABEL_SHIFT[hover.side]} rotate(${-rot}deg) scale(${1 / zoom})`,
        transformOrigin: 'center',
      }}
    >
      {text}
      {coupled ? <span className="text-ink-3"> {coupled}</span> : null}
    </div>
  )
  return (
    <>
      {strip(hover.side, hover.geom, true)}
      {hover.coupledGeoms.map((c) => strip(c.side, c.geom, false))}
      {feedbackRoot ? createPortal(
        <div
          data-spine-feedback-layer={obj.id}
          className="pointer-events-none absolute z-sticky overflow-hidden"
          style={{ left: mmToWorld(obj.x), top: mmToWorld(obj.y), width: mmToWorld(obj.w), height: mmToWorld(obj.h) }}
        >
          {/* Mirror the existing clip/transform/crop wrappers, not a second coordinate formula. */}
          <div className="absolute overflow-hidden" style={contentStyle}>
            <div className="absolute" style={layout}>{label}</div>
          </div>
        </div>,
        feedbackRoot,
      ) : label}
    </>
  )
}

/** 渲染中 / 冷启动 / 失败 / 过期 的角标 */
/** runtime stale 状态 → 角标文案键与色调（fresh 不出角标） */
const RUNTIME_BADGE: Record<string, { key: string; tone: 'error' | 'stale' }> = {
  possibly_stale: { key: 'runtimePossiblyStale', tone: 'stale' },
  missing_source: { key: 'runtimeMissingSource', tone: 'error' },
  missing_environment: { key: 'runtimeMissingEnvironment', tone: 'error' },
  needs_rerun: { key: 'runtimeNeedsRerun', tone: 'stale' },
  rerun_failed: { key: 'runtimeRerunFailed', tone: 'error' },
}

/**
 * 这张图与 `tavotto run` 会话的关系（ADR 0021 §9）——**只在需要说话时说话**。
 *
 * 判据本体在 `nativeSessionStore.nativePanelState`（那里有完整的四格表与
 * 用例）；这里只是把两个 store 的读取接上去。
 *
 * 「脚本正在运行」与「会话已结束」都是**在用户动手之前**说的。不说的话，他
 * 点进图内编辑得到的是一条 409（`native_session_not_at_barrier` /
 * `native_session_offline`），而那两句话描述的是正常状态、不是故障——用错误
 * 弹窗讲正常状态最劝退。
 */
function useNativePanelState(obj: PanelObject, local: boolean, state?: RuntimeAssetState): NativePanelState {
  const profile = panelKind(obj) === 'runtime'
    ? obj.source?.captureSource === 'ggplot2' ? 'native' : state?.profile
    : undefined
  const sessions = useNativeSessionStore((s) => s.sessions)
  const inconsistent = useRenderStore((s) => !!s.inconsistent[obj.fileId])
  return nativePanelState(local ? sessions : {}, obj.fileId, profile, local && inconsistent)
}

const NATIVE_BADGE = {
  running: 'nativeRunning',
  offline: 'nativeOffline',
  inconsistent: 'nativeInconsistent',
} as const

/** 角标的内容。`hint` 只有需要解释的那一档才有（tooltip） */
type BadgeInfo = {
  tone: 'busy' | 'error' | 'stale' | 'info'
  text: string
  hint?: string
  /** 角标上唯一的动作钮（目前只有「运行已结束」那档的「重新运行」） */
  rerun?: string
  /** 「位图原件」那档的「用脚本重画」（T-005） */
  redraw?: boolean
  /** 构建中那档的「停止」：放弃这次构建（后端硬杀工作进程）；只在真有一次引擎渲染在等的那档给 */
  stop?: boolean
  /** 「已停止」那档的「重新运行」：清掉已停止、让同步器重新渲染这张图 */
  resume?: boolean
}

/**
 * 普通重渲染超过这么久还没画完，才亮「渲染中」。松手 → 新图在用户那张三联图上约
 * 260ms（本机 e2e 220–450ms）；阈值贴着它会在「刚好画完」时闪一下角标（实测 400ms
 * 时闪过一次），所以留足余量。
 */
const BUSY_BADGE_DELAY_MS = 700

/** `on` 连续为真满 `ms` 毫秒后返回 true；一旦变假立即复位 */
function useElapsed(on: boolean, ms: number): boolean {
  const [elapsed, setElapsed] = useState(false)
  useEffect(() => {
    if (!on) {
      setElapsed(false)
      return
    }
    const id = window.setTimeout(() => setElapsed(true), ms)
    return () => window.clearTimeout(id)
  }, [on, ms])
  return on && elapsed
}

/**
 * 角标放得下整枚吗（图小时，面板的屏幕宽度比整枚角标还窄）：放不下就收成只有图标，完整文字留在悬停提示里，
 * 而不是换行挤成竖排或伸出面板。判据 = 整枚角标自然宽度（最近一次完整渲染时量的）> 面板屏幕宽度（世界层宽度 × zoom）。
 * 高度不变（两种形态都是同一行）。
 */
function useCompactBadge(
  shown: BadgeInfo | null,
  zoom: number,
  panelW: number,
  mounted: boolean,
  locale: string,
) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const chipRef = useRef<HTMLSpanElement>(null)
  const [compact, setCompact] = useState(false)
  // 宿主在 obj.w 不变时也可能独立改宽（如从 display:none 隐藏标签页切回可见），由轻量 ResizeObserver 唤醒重测
  const [hostResizeTick, setHostResizeTick] = useState(0)
  const natural = useRef<{ key: string; w: number } | null>(null)
  const lastHostW = useRef<number | null>(null)
  const active = mounted && !!shown
  const key = shown
    ? `${shown.tone}|${shown.text}|${shown.redraw ? 1 : 0}|${shown.rerun ? 1 : 0}|${shown.stop ? 1 : 0}|${shown.resume ? 1 : 0}|${shown.hint ? 1 : 0}|${locale}`
    : ''
  // 未挂载角标时（绝大多数面板）屏蔽 zoom / panelW 依赖变化，避免无意义的 layoutEffect 调度
  const activeZoom = active ? zoom : 0
  const activePanelW = active ? panelW : 0

  useLayoutEffect(() => {
    const chip = chipRef.current
    const wrap = wrapRef.current
    if (!active || !chip || !wrap) return
    if (natural.current?.key !== key || natural.current.w <= 0) {
      // 内容变了（或上次在隐藏容器里量到 0）：先展开量一次自然宽度（下一轮再判）
      if (compact) return setCompact(false)
      natural.current = { key, w: chip.scrollWidth }
    }
    const host = wrap.offsetParent as HTMLElement | null
    const hostW = host ? host.clientWidth : 0
    lastHostW.current = hostW
    // 量不到（尚未布局 / 无布局的环境）：不收，照常显示整枚
    if (!host || hostW <= 0 || natural.current.w <= 0) return compact ? setCompact(false) : undefined
    // 外层 `p-1` 左右各 4 px
    const avail = hostW * activeZoom - 8
    const next = natural.current.w > avail + 0.5
    if (next !== compact) setCompact(next)
  }, [active, key, compact, activeZoom, activePanelW, hostResizeTick])

  useEffect(() => {
    if (!active || typeof ResizeObserver === 'undefined') return
    // 取 parentElement（就是角标的定位宿主）而不是 offsetParent：隐藏标签页（display:none）里后者为 null，
    // 角标在那时挂上就装不上观察者，切回可见后没人叫它重测
    const host = wrapRef.current?.parentElement
    if (!host) return
    const ro = new ResizeObserver(() => {
      const w = host.clientWidth
      if (w !== lastHostW.current) setHostResizeTick((n) => n + 1)
    })
    ro.observe(host)
    return () => ro.disconnect()
  }, [active])

  return { wrapRef, chipRef, compact }
}

function RenderStatusBadge({ obj, owner, runtimeState, tunePreview = false, approx = false, framePending = false, retainedAfterFailure = false, showsDiskOriginal = true }: { obj: PanelObject; owner: PreviewOwner; runtimeState?: RuntimeAssetState; tunePreview?: boolean; approx?: boolean; framePending?: boolean; retainedAfterFailure?: boolean; showsDiskOriginal?: boolean }) {
  // 角标文字在 useMemo 里成文：语言必须进依赖，否则切语言后停在旧语言（#2920）
  const locale = useLocale()
  const local = owner.pj === currentProjectId()
  const render = previewRenderForProject(usePanelRender(obj), owner.pj)
  // 冷启动/构建中是**文件级**的事实（一个 stem 一份 live figure），由 SSE 写；
  // 「这一份变体正在渲染」才是变体级的
  const building = useRenderStore((s) => local ? s.building[obj.fileId] : undefined)
  const editing = useUiStore((s) => s.elementPanelId === obj.id)
  const runtimeStatus = runtimeState?.status
  const nativeState = useNativePanelState(obj, local, runtimeState)
  // 用户在这个文件上点过「停止」、此后没人再叫它动过（文件级，与 `building` 同一粒度）
  const stoppedBuild = useRenderStore((s) => local && !!s.stopped[obj.fileId])
  // 原文件已不在素材清单里（清单加载过、预检的「素材缺失」同一判据）：近似预览的真正原因，要直说
  const sourceMissing = useAssetStore(
    (s) =>
      local && s.loaded &&
      !engineTransport() &&
      obj.fileKind !== 'runtime' &&
      !obj.chart &&
      obj.chartSource === undefined &&
      !needsFigureArchiveSource(obj) &&
      !s.byId[obj.fileId] &&
      s.originalSources[obj.fileId]?.id !== obj.fileId,
  )
  const rerunScript = obj.source?.runConfig ? '' : (obj.source?.script ?? '')
  const zoom = useViewportStore((s) => s.zoom)
  // 升级前按 figsize 放上排版的 tight 图（ADR 0098 §三）：信息级，一句话 + 提示去属性里切换
  const legacyFrame = frameSwitchAvailable(obj, useExactPanelManifest(obj))
  const frameLegacy = !!legacyFrame
  // 旧裁剪与脚本图幅不相交时属性里切不过去：提示改说要先调裁剪
  const frameBlocked = !!legacyFrame && !frameSwitchPatch(obj, legacyFrame)
  // 画布上挂的是有脚本的位图原件（T-005）：**只在单选这张图时**说，给「用脚本重画」。
  // 不在打开项目时跑任何东西（ADR 0013 §6）——点了才重画；常驻在每张 PNG 上只会教人忽略角标
  const soleSelected = useSelectionStore((s) => s.ids.length === 1 && s.ids[0] === obj.id)
  // 只有位图原件给「重新生成」。PDF 原件的字体（Type 3 / 缺字）不在画布上说：用户动手渲染时由引擎静默换成脚本重画
  // （`autoRedrawPdfOriginals`，ADR 0139 修订 2026-12-11）——这里不问后端字体事实、不读它
  // 角标描述的是**原件**，所以只在画布此刻真的显示着原件时才出（`showsDiskOriginal` 由面板按它自己的显示源算好传进来）
  const offerRedraw = soleSelected && !editing && showsDiskOriginal && obj.fileKind === 'raster' && redrawOffered(obj)

  // 角标画在世界层里，反向缩放保持屏幕上恒定大小
  const scale = 1 / zoom
  const runtimeBadge = runtimeStatus ? RUNTIME_BADGE[runtimeStatus] : undefined
  // 低内存编辑预览（ADR 0022）只在**编辑态**说一次：退出编辑后画布本来就走
  // 位图，没什么可解释的。
  const rasterEditing = editing && render?.preview?.mode === 'raster'
  // `building` 是文件级事实：文件在构建（用户可能已退出编辑、这张图也没动过）就要让「停止」够得着；
  // 非冷启动的普通渲染仍由下面的 `quietBusy` / `slowBusy` 压住，不闪角标
  const relevant =
    tunePreview ||
    editing ||
    !!building ||
    stoppedBuild ||
    obj.overrides.length > 0 ||
    render?.stale ||
    !!runtimeBadge ||
    !!nativeState ||
    rasterEditing ||
    approx ||
    sourceMissing ||
    offerRedraw
  // 一次普通的重渲染（松手、改一个值）画布上已经是用户要的样子了（预览平面 / 上一版
  // 留着），这时立刻亮「渲染中」只会让每次松手都闪一下角标（2026-09-25 用户反馈）。
  // 所以这一档**过了 BUSY_BADGE_DELAY_MS 还没画完**才说；冷启动本来就慢，挂着的是
  // 磁盘原图（approx）时画面与文档对不上——这两种照旧立刻说。
  // 注意 `building` 不等于冷启动：SSE 的 `render.started` 每一次渲染都会写一条
  // （`cold: false`），只有 `cold` 才是「要等很久」。
  const quietBusy =
    (render?.status === 'rendering' || !!building) && !building?.cold && !approx
  const slowBusy = useElapsed(quietBusy, BUSY_BADGE_DELAY_MS)
  const info = useMemo((): BadgeInfo | null => {
    if (!relevant) return null
    // 画布此刻显示的不是文档里的样子：先说它
    if (tunePreview) return { tone: 'info', text: badge('tunePreview') }
    // 出自原样运行、那次运行已经结束（软件重开过 / 脚本跑完了）：渲染被 409 `native_session_offline` 拒绝是**正常状态**，
    // 不是故障——不显示「渲染失败」，交给下面 native 那档说「运行已结束」并给「重新运行」（一份用户反馈：
    // 选中这张图触发的那次渲染把 offline 角标顶成了「渲染失败」）。别的失败码照旧是失败
    const offlineRefusal = nativeState === 'offline' && render?.code === 'native_session_offline'
    const failure: BadgeInfo | null = render?.status === 'error' && !offlineRefusal
      ? { tone: 'error', text: badge('error'),
          hint: render.code === 'artifact_source_unavailable' && render.error ? formatMessage(render.error) : undefined }
      : null
    if (framePending && failure) return failure
    // 图幅占位没有画面，不能像普通重绘一样等 700ms 才解释空白。
    if (framePending) return { tone: 'busy', text: badge('rendering') }
    if (quietBusy && !slowBusy) return null
    // 首次构建（冷启动 / 准备环境）不在图面上压标签：保留纸面预览，进度与「停止」在左栏「图内」的「正在准备图」里
    if (isFirstBuild(building)) return null
    if (render?.status === 'rendering' || building) {
      return {
        tone: 'busy',
        text: badge('rendering'),
        stop: true,
      }
    }
    // 用户停掉了构建：说一声并给「重新运行」。排在渲染中之后（新的一次起跑就清掉 `stopped`，不会同时出现）、
    // 失败 / 过期之前（停止后变体条目回到停止前的样子，不会是 error，但上一版可能 stale）
    if (stoppedBuild) return { tone: 'info', text: badge('stopped'), resume: true }
    // 原文件没了是渲染失败 / 近似预览的根因：先说它
    if (sourceMissing) {
      return { tone: 'info', text: badge('sourceMissing'), hint: badge('sourceMissingHint') }
    }
    if (failure) return failure
    // **阻塞性的压过信息性的。** native 的两句说的是「现在不能编辑」，而
    // `stale`（脚本已更新）/ runtime 的 stale 语义说的是「内容可能不是最新」
    // ——后者不妨碍用户动手，前者妨碍。把 `stale` 排在前面的表现是：native
    // 会话跑着的时候用户看到「脚本已更新」，以为可以重新渲染，点进去撞一条
    // 409；而那时真正该告诉他的是「停下来才能编辑」。
    //
    // 这一档也压过下面 raster 的低内存预览角标（那条同样是信息性的），
    // **同一条理由**：`'running'` / `'offline'` / `'inconsistent'` 都会让图内编辑撞 409
    // （`_NATIVE_STATUS` 把三个码都映射成 409，`enginesession.resolve()`
    // 在 profile=native、无活会话时直接抛，不一致的图由 `NativeSession` 拒绝换列表的
    // 渲染与导出），解锁动作不同但都失败。
    if (nativeState) {
      return {
        tone: 'stale',
        // 运行已结束且能重跑：角标就是「重新运行」四个字（整枚是按钮，用户拍板），不再另写一句状态。
        // 参数配置变体（`runConfig`）不给按钮：「打开并运行」沿用的是上次成功的配置，不一定是这一张的那份——那时照旧说「运行已结束」
        ...(nativeState === 'offline' && rerunScript
          ? { text: '', rerun: rerunScript }
          : { text: badge(NATIVE_BADGE[nativeState]) }),
      }
    }
    if (render?.stale) return { tone: 'stale', text: badge('stale') }
    // 画布上挂的还是磁盘原图，而这个面板的图内修改要求引擎产物（引擎图没
    // 落地 / 取图失败）——与布局版本预览的「近似预览」同一等级的诚实表达：
    // 不吵、可忽略，但**必须说出来**，否则用户以为看到的就是自己的修改。
    // 渲染中 / 失败已被上面的 busy / error 压过，这里只兜「静默挂着原图」那档。
    if (approx) {
      return {
        tone: 'info',
        text: badge('approxPreview'),
        hint: retainedAfterFailure || !showsDiskOriginal ? undefined : badge('approxPreviewHint'),
      }
    }
    // **不弹对话框、不责怪用户**：这是我们主动做出的一个显示决定，用户什么
    // 都没做错，而且导出质量一点没变（不变量 2）——所以是一枚可以忽略的
    // 角标 + 一句 tooltip，不是一次打断。
    if (rasterEditing) {
      return {
        tone: 'info',
        text: badge('memoryEfficientPreview'),
        hint: badge('memoryEfficientPreviewHint'),
      }
    }
    // runtime 的 stale 语义（诚实文案：说「可能已变化」，不说「数据未变」）
    if (runtimeBadge) {
      return { tone: runtimeBadge.tone, text: badge(runtimeBadge.key) }
    }
    if (frameLegacy) {
      return {
        tone: 'info',
        text: badge('frameLegacy'),
        hint: badge(frameBlocked ? 'frameLegacyBlockedHint' : 'frameLegacyHint'),
      }
    }
    if (offerRedraw) {
      return { tone: 'info', text: badge('bitmapOriginal'), hint: badge('redrawHint'), redraw: true }
    }
    return null
  }, [render, relevant, tunePreview, building, stoppedBuild, runtimeBadge, nativeState, rerunScript, rasterEditing, approx, sourceMissing, retainedAfterFailure, showsDiskOriginal, quietBusy, slowBusy, frameLegacy, frameBlocked, framePending, offerRedraw, locale])

  // 退场那 90ms 里 info 已经是 null 了，留住最后一版才播得完
  const last = useRef(info)
  useEffect(() => {
    if (info) last.current = info
  }, [info])
  const [hintOpen, setHintOpen] = useState(false)
  useEffect(() => {
    if (!info?.hint) setHintOpen(false)
  }, [info?.hint])
  const { mounted, state } = usePresence(!!info, DURATION.exit)
  const shown = info ?? last.current
  const { wrapRef, chipRef, compact } = useCompactBadge(shown, zoom, obj.w, mounted, locale)

  const live = (
    <span data-panel-render-live aria-live="polite" className="sr-only">
      {info?.tone === 'busy' || info?.tone === 'error' ? info.text : ''}
    </span>
  )
  if (!mounted || !shown) return live

  return (
    <>
    {live}
    <div
      ref={wrapRef}
      data-state={state}
      className={cn(
        'pointer-events-none absolute left-0 top-0 origin-top-left p-1',
        'data-[state=open]:animate-fade-in data-[state=closed]:animate-fade-out',
      )}
      // 角标按 1/zoom 反向缩放，所以可用宽度 = 面板宽度 × zoom（缩放之后恰好是面板的屏幕宽度）。放不下整枚（`useCompactBadge`）
      // 就收成只有图标、完整文字留在悬停提示里——不换行、不挤成竖排，高度不变
      style={{ transform: `scale(${scale})`, maxWidth: `${zoom * 100}%` }}
    >
      {/* 中性两档（构建中 / 提示）挂 `data-on-paper`：角标画在图（纸）上，ink / surface 换成纸上的墨与纸
          （index.css 末尾）——界面的 ink 在暗色里反成浅灰，浅灰底压在白图上几乎看不见（2026-10-13 UI 审计）。
          过期 / 出错两档不挂：它们的锚点色底与 -content 字是按界面 surface 配好的一对，换了 surface 就拆散了（Codex #995） */}
      <span
        ref={chipRef}
        {...(shown.tone === 'busy' || shown.tone === 'info' ? { 'data-on-paper': '' } : {})}
        data-panel-badge={shown.tone}
        {...(compact ? { 'data-badge-compact': '', title: [shown.text, shown.redraw ? badge('redraw') : '', shown.hint].filter(Boolean).join(' · ') } : {})}
        className={cn(
          // 角标是 chip：胶囊（圆角族 full）。三种语气三种颜色（2026-10-07 设计审计 §10.1：此前「过期」与
          // 「构建中」同为 ink 底，看不出哪个要处理）：构建中 = 墨 + 转圈；过期 = warn 字与描边；出错 = danger 字与描边。
          // 后两档与顶栏胶囊同一做法：底是界面 surface，不铺彩色底
          'relative flex max-w-full items-center gap-1 overflow-hidden whitespace-nowrap rounded-full px-1.5 py-0.5 text-xs',
          shown.tone === 'error'
            ? 'bg-surface font-medium text-danger-content inset-ring inset-ring-danger-border'
            : shown.tone === 'stale'
              ? 'bg-surface font-medium text-warn-content inset-ring inset-ring-warn-border'
              : shown.tone === 'info'
                ? 'bg-ink/70 text-surface'
                // 进行中不是选中：ink 底状态角标（蓝色不做任何大块背景，accent 只剩焦点 / 链接 / AI）
                : 'bg-ink text-surface',
        )}
      >
        {shown.tone === 'busy' && (
          <Spinner size={ICON_SIZE.xs} aria-hidden className="opacity-80" />
        )}
        {shown.tone === 'busy' && compact && <span className="sr-only">{shown.text}</span>}
        {/* 收成图标时留一根只占行高的细柱：两种形态同高，换形态不跳 */}
        {compact && <span aria-hidden className="inline-block w-0 overflow-hidden">{'\u00a0'}</span>}
        {!compact && shown.text}
        {!compact && shown.redraw && <span aria-hidden className="opacity-60">·</span>}
        {/* 只有这一小块接指针事件。整枚角标收回指针事件是不行的：外层刻意是
            `pointer-events-none`（角标画在面板左上角，图内标题常常就在那儿），
            而 raster 那一档的角标**整个编辑期间常驻**——89×19 的一块死区会让
            用户点不到自己的标题。实测撞见过。 */}
        {/* 说明钮是一颗真按钮（2026-10-07 设计审计 §10.1）：键盘能 Tab 到、读屏念得出那句说明；
            图标走图标集（此前是字符 ⓘ）。按下不冒到画布（不选中、不起拖） */}
        {shown.rerun && (
          // 与脚本库的「打开并运行」同一个入口：检查 → 认领 run_when_ready（原样运行照样先确认），跑完这张图回到可编辑。
          // 目标**明确不带参数**：有按钮的只有无参数配置的那张图（`runConfig` 为空）；不读参数草稿、也不沿用上次成功的参数——
          // 带参数跑出的是另一个资产 id，进入编辑会打开别的图，点的这张仍是「运行已结束」（Codex #2020）
          <button
            type="button"
            data-badge-rerun
            title={badge('nativeRerunHint')}
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation()
              void useProjectPreparationStore
                .getState()
                .open({ script: shown.rerun! }, { run: true })
            }}
            className="pointer-events-auto -mx-1.5 -my-0.5 shrink-0 rounded-full px-1.5 py-0.5 outline-none hover:opacity-80 focus-visible:focus-ring"
          >
            {compact ? <RefreshCw size={ICON_SIZE.xs} aria-label={badge('nativeRerun')} /> : badge('nativeRerun')}
          </button>
        )}
        {shown.stop && (
          // 停止构建：与「重新生成」同一种按钮形态（下划线文字、收成图标时换方块图标），整枚角标不加高、不另起一行；
          // 解释放 title，不堆说明文字
          <>
            {!compact && <span aria-hidden className="opacity-60">·</span>}
            <button
              type="button"
              data-badge-stop
              title={badge('stopHint')}
              onPointerDown={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation()
                stopBuildOf(obj.fileId)
              }}
              className="pointer-events-auto -my-0.5 shrink-0 rounded-full px-1.5 font-medium underline underline-offset-[3px] outline-none hover:opacity-80 focus-visible:focus-ring"
            >
              {compact ? <Square size={ICON_SIZE.xs} aria-label={badge('stop')} /> : badge('stop')}
            </button>
          </>
        )}
        {shown.resume && (
          <>
            {!compact && <span aria-hidden className="opacity-60">·</span>}
            <button
              type="button"
              data-badge-resume
              title={badge('resumeHint')}
              onPointerDown={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation()
                useRenderStore.getState().resumeBuild(obj.fileId)
              }}
              className="pointer-events-auto -my-0.5 shrink-0 rounded-full px-1.5 font-medium underline underline-offset-[3px] outline-none hover:opacity-80 focus-visible:focus-ring"
            >
              {compact ? <RefreshCw size={ICON_SIZE.xs} aria-label={badge('resume')} /> : badge('resume')}
            </button>
          </>
        )}
        {shown.redraw && (
          // 与进图内编辑同一套准入与对照确认（`redrawWithScript`）；按下不冒到画布（不取消选中、不起拖）
          <button
            type="button"
            data-badge-redraw
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation()
              void redrawWithScript(obj.id)
            }}
            className="pointer-events-auto -my-0.5 shrink-0 rounded-full px-1.5 font-medium underline underline-offset-[3px] outline-none hover:opacity-80 focus-visible:focus-ring"
          >
            {compact ? <RefreshCw size={ICON_SIZE.xs} aria-label={badge('redraw')} /> : badge('redraw')}
          </button>
        )}
        {compact && !shown.hint && !shown.redraw && !shown.rerun && !shown.resume && shown.tone !== 'busy' && (
          <Info size={ICON_SIZE.xs} aria-label={shown.text} className="opacity-80" />
        )}
        {shown.hint && (
          <Popover
            open={hintOpen}
            onOpenChange={setHintOpen}
            side="bottom"
            align="start"
            width={260}
            keepFocus
            ariaLabel={badge('hintLabel')}
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => e.stopPropagation()}
            onDoubleClick={(e) => e.stopPropagation()}
            trigger={
              <button
                type="button"
                data-badge-hint
                title={shown.hint}
                aria-label={badge('hintLabel')}
                aria-expanded={hintOpen}
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => e.stopPropagation()}
                onDoubleClick={(e) => e.stopPropagation()}
                onKeyDown={(e) => {
                  if (e.code === 'Space' || e.key === ' ') {
                    e.stopPropagation()
                    e.nativeEvent.stopPropagation()
                  }
                }}
                onKeyUp={(e) => {
                  if (e.code === 'Space' || e.key === ' ') {
                    e.stopPropagation()
                    e.nativeEvent.stopPropagation()
                  }
                }}
                className="pointer-events-auto -my-0.5 flex size-4 shrink-0 items-center justify-center rounded-full opacity-80 outline-none hover:opacity-100 focus-visible:focus-ring"
              >
                <Info size={ICON_SIZE.xs} aria-hidden />
              </button>
            }
          >
            <div data-badge-hint-popover className="text-xs leading-relaxed text-ink-2">
              {shown.hint}
            </div>
          </Popover>
        )}
      </span>
    </div>
    </>
  )
}
