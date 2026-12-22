import type { PointerEvent as ReactPointerEvent } from 'react'
import { perfInput, perfRelease, perfSpan } from '@/perf/core'
import { msg, t, type UiMessage } from '@/i18n'
import { emitActivity, type ActivityDetail } from '@/lib/activity'
// 元素名的措辞只有这一份（元素树 / 属性页 / 快速编辑都用它）：轮换的 toast
// 要说「子图 2（右轴）」，不能在画布层再拼一套。
import { engineLabel } from '@/components/inspector/roles/registry'
import {
  anchoredRect,
  endpointDelta,
  rectsIntersect,
  resizeRect,
  snapCandidates,
  snapEdge,
  snapMove,
  createSnapHold,
  snapMoveNearest,
  type SnapEdge,
  type SnapKind,
  type SnapLine,
  type SnapPick,
  type SnapLineCandidates,
  unrotateVecDeg,
  visualBounds,
  type Rect,
  type ResizeDir,
} from '@/lib/geometry'
import type { ElementGeometry, Manifest, ManifestElement } from '@/lib/api'
import {
  axesAspectLocked,
  flipY,
  lockedAxesResize,
  resizeGroup,
  round4,
  sameAfterRound4,
  unionBox,
  type Rect4,
} from '@/lib/axesLayout'
import { contentToPageVec, pageToContentVec, panelContentTransform } from '@/lib/panelTransform'
import { effectiveOverride } from '@/lib/effectiveOverride'
import {
  anchorOf,
  arrowEndpointsOf,
  LINE_POINTS_MAX,
  linePointsOf,
  axesCompanions,
  companionPatchesFor,
  crossFigurePair,
  crossFigureSnapCandidates,
  elementBoxOf,
  elementSnapCandidates,
  fracBoxToMm,
  geomTarget,
  groupBoxes,
  inFigureSnapCandidates,
  groupPatches,
  isElementHidden,
  panelFullRect,
  snapKindOf,
  patchContents,
  positionOf,
  type AlignEntry,
  type CarriedItem,
  type Group,
  groupBlockedMessage,
  type GroupBlockReason,
} from '@/lib/elementGeom'
import { newId } from '@/lib/id'
import { patchBoundsOf, patchMinSize, resizePatchBox } from '@/lib/patchResize'
import {
  boxAfterScale,
  clampLegendScale,
  legendScaleBases,
  legendScalePatches,
  scaledLegendBox,
  type LegendCorner,
} from '@/lib/legendScale'
import {
  geomAreaFrac,
  geomContains,
  geomDistMm,
  geomHitTolMm,
  geomInkAreaFrac,
  geomIsOpaqueFill,
  strokeDistBucket,
} from '@/lib/pathGeom'
import {
  createScaleHold,
  scaleAnchorsFor,
  scaledRect,
  scaleFixedPoint,
  scaleSnapCandidates,
  scaledAnchorRect,
  snapScaleNearest,
} from '@/lib/scaleSnap'
import { scaleDragStatus } from '@/lib/dragStatus'
import {
  applyAnnotationScale,
  annotationsInside,
  captureOrigins,
  withFollowers,
} from '@/lib/annotationScale'
import { drawnMinFontPt, panelScale, scaledFontPt } from '@/lib/preflight'
import { resolveCheckSpec } from '@/lib/specBinding'
import { FONT_FLOOR_TOL_PT } from '@/lib/profile'
import { clamp } from '@/lib/units'
import { svgPreviewTargets } from '@/lib/svgPreviewTargets'
import { captureDocumentLoad, setTxnAnchor, useDocumentStore } from '@/store/documentStore'
import { hasActiveGesture, hasActivePointerGesture, registerPointerCancel, subscribeGestureCoordinator } from '@/store/gestureCoordinator'
import { beginElementPress, useInteractionStore, type SnapFeedback } from '@/store/interactionStore'
import { feedbackFor } from '@/lib/snapFeedback'
import { displayedExactManifest } from '@/store/mountedSvgStore'
import { exactPanelManifest, renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore, type Tool } from '@/store/uiStore'
import { createPathText, pathSourceAt } from '@/store/pathTextActions'
import { DRAW_COLOR_DEFAULT } from '@/lib/drawDefaults'
import { toCatalog, useProfileStore } from '@/store/profileStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import {
  clientToMm,
  currentVisibleRectMm,
  getTransform,
  pxToMm,
  snapTolMm,
  useViewportStore,
} from '@/store/viewportStore'
import { exactFrameAuthority, setOverride, setOverrides } from '@/store/actions'
import { sourceFrameValue } from '@/lib/chartFrame'
import { resizePatch } from '@/store/patchResizeAction'
import {
  cancelQueuedTranslation, captureQueuedTranslationCommit, findPanelSvg,
  flushPreviewFrame, flushQueuedTranslation, markPreviewMove, prepareQueuedTranslationCommit,
  previewLine, previewScale, previewSession, previewTransform, queuedTranslation,
  rebaseQueuedTranslation, updateQueuedTranslation, type QueuedTranslation,
} from '@/store/svgPreviewStore'
import {
  beginElementPreview,
  cancelElementPreview,
  commitElementPreview,
} from './elementPreview'
import { pageDirInContent } from './elementGeometry'
import { settleLegendCorner } from './legendCornerSettle'
import {
  authorityFields,
  panelHash,
  readAuthority,
  recordDiagnosticEvent,
} from '@/diagnostics'
import {
  DEFAULT_STAR_POINTS,
  isLinear,
  lineEndpoints,
  isKnownObject,
  objectRotation,
  panelAspectLocked,
  panelRotation,
  rotationSwaps,
  type ArrowObject,
  type CanvasObject,
  type EndPoint,
  type PanelObject,
  type ShapeObject,
  type TextObject,
} from '@/types/document'
import { expandGroups, movableTargets, moveLabel, warnBlockedGroups } from '@/store/actions'
import { dataSnapPoints, pathSnapPoints } from '@/lib/smartGuides'

/** 历史标签描述符（与 store/actions.ts 同一命名空间） */
const hist = (key: string, values?: Record<string, unknown>): UiMessage =>
  msg(`history.${key}`, values, 'workspace')

/**
 * 画出来的那类对象叫什么——文字/箭头走对象类型名，其余走形状名。
 *
 * 两个分支各自收窄成自己的字面量联合：模板 key 的静态展开按**参数类型**走，
 * 传整个 `Tool` 进去会让提取器同时要求 `shape.text`、`objectType.rect` 这类
 * 根本不存在的条目。
 *
 * 回**描述符**而不是翻好的字符串：历史条目活得比一次渲染长，把「矩形」
 * 当场翻好塞进去，切到英文后历史面板只重翻外层模板，显示成「Add 矩形」，
 * 而且换不回来（原始 tool 已经没了）。
 */
/** 拖一下就落一个对象的工具（钢笔是多次点击的状态机，另走 `canvas/penController`） */
export type DrawTool = Exclude<Tool, 'select' | 'pen' | 'pencil' | 'eyedropper'>

const drawnToolMsg = (tool: DrawTool): UiMessage =>
  tool === 'text' || tool === 'arrow'
    ? msg(`objectType.${tool}`)
    : msg(`shape.${tool}`)

/* -------------------------------------------------------------------------- */
/*  指针追踪骨架                                                               */
/* -------------------------------------------------------------------------- */

/** 一次拖动是怎么结束的——**提交与取消必须分开**，见 TrackOptions.onEnd */
export interface TrackEnd {
  /**
   * true = pointercancel / lostpointercapture：系统把这次交互作废了
   * （手势被识别成滚动、笔离开数位板、别的元素抢走了指针捕获）。
   * 这**不是**用户完成了操作：一律取消——不写 override、不进历史、不渲染、
   * 不留临时 transform。旧实现把 cancel 与 up 走同一条路，于是一次被系统
   * 打断的拖动会静默落成一条真实改动。
   */
  cancelled: boolean
}

interface TrackOptions {
  onMove: (ev: PointerEvent, dxPx: number, dyPx: number) => void
  onEnd: (moved: boolean, ev: PointerEvent, end: TrackEnd) => void
  /** 超过该像素位移才算「真的动了」 */
  threshold?: number
}

/**
 * 指针追踪的监听挂在 window 上，只有 pointerup / pointercancel / lostpointercapture
 * 收得了它。键盘上的取消（Esc）够不着那几个闭包——于是拖动中按 Esc 退出图内编辑态，
 * 手势照样活着，松手在已经离开的画面里写文档（QA STATE-02-B1）。所以每次追踪都把「取消」
 * 登记成一个出口（`registerPointerCancel`），走的是与 pointercancel **同一条** `finish(true)`：
 * 还原 DOM、不写 override、不进历史、不渲染，各个 onEnd 早就按 `TrackEnd.cancelled` 分好了路。
 * 登记处与取消入口 `cancelActivePointerGesture` 在 `store/gestureCoordinator`：离开文档
 * （去 Picker / 换项目）的 store 层也要够得着它。
 */
export function trackPointer(e: ReactPointerEvent, { onMove, onEnd, threshold = 2 }: TrackOptions) {
  const startX = e.clientX
  const startY = e.clientY
  let moved = false
  let done = false
  let lastEv: PointerEvent | null = null

  const move = (ev: PointerEvent) => {
    const dx = ev.clientX - startX
    const dy = ev.clientY - startY
    if (!moved && Math.abs(dx) + Math.abs(dy) < threshold) return
    moved = true
    lastEv = ev
    // 性能探针（ADR 0075）：量业务处理 + 紧随其后的 React 同步重渲染；没录制时直接调用
    perfInput(() => onMove(ev, dx, dy))
  }
  const finish = (cancelled: boolean) => (ev: Event) => {
    if (done) return
    done = true
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', up)
    window.removeEventListener('pointercancel', cancel)
    window.removeEventListener('lostpointercapture', cancel)
    unregisterCancel()
    // 性能探针（ADR 0075）：松手那一下的同步提交与随后的 React 重渲染
    perfRelease(() => onEnd(moved, ev as PointerEvent, { cancelled }))
  }
  const up = finish(false)
  const cancel = finish(true)
  // 键盘取消没有自己的指针事件：交给 onEnd 的是最后一次 move（没有就是按下那一下），
  // 取消分支本来就不读它，给一个真实的指针事件只是免得有人读到 undefined
  const cancelByKey = () => cancel(lastEv ?? (e.nativeEvent as PointerEvent))
  const unregisterCancel = registerPointerCancel(cancelByKey)
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', up)
  window.addEventListener('pointercancel', cancel)
  // 指针捕获被别处抢走 = 后续 pointerup 再也不会到我们手里，按取消处理
  window.addEventListener('lostpointercapture', cancel)
}

const doc = () => useDocumentStore.getState().doc
const interaction = () => useInteractionStore.getState()

/** 当前吸附偏好；总开关关闭时返回 null，调用方据此完全跳过吸附 */
function snapPrefs() {
  const ui = useUiStore.getState()
  if (!ui.snapEnabled) return null
  return {
    objects: ui.snapToObjects,
    guides: ui.snapToGuides,
    grid: ui.snapToGrid,
    gridSize: ui.gridSize,
  }
}

export const candidatesFor = (exclude: Set<string>) => {
  const prefs = snapPrefs()
  if (!prefs) return null
  const cands = snapCandidates(doc().objects, exclude, doc().page, doc().guides, prefs)
  if (prefs.objects) {
    // 图内元素的中心线也参与：拖画布标注（箭头指向图里那行字）时能吸到
    // 图内文字 / 图例 / 子图的水平、垂直中心线上，参考线照常显示
    const rs = useRenderStore.getState()
    for (const o of doc().objects) {
      if (o.type !== 'panel' || o.hidden || exclude.has(o.id)) continue
      // 吸附到图内元素的中心线：拿的是墨迹框，必须是权威那一份，
      // 否则会吸到元素上一版的位置上（看起来就是「对不齐」）
      const manifest = exactPanelManifest(rs, o)
      if (!manifest) continue
      const extra = elementSnapCandidates(o, manifest)
      cands.xs.push(...extra.xs)
      cands.ys.push(...extra.ys)
      // 智能参考线（ADR 0185 M7）：图内的数据点（曲线顶点、散点中心）
      for (const [x, y] of dataSnapPoints(o, manifest)) {
        cands.xs.push(x)
        cands.ys.push(y)
      }
    }
    // 智能参考线：别的路径 / 形状 / 箭头的锚点与线段中点
    for (const o of doc().objects) {
      if (exclude.has(o.id)) continue
      for (const [x, y] of pathSnapPoints(o)) {
        cands.xs.push(x)
        cands.ys.push(y)
      }
    }
  }
  return cands
}

/**
 * shift 方向锁（Illustrator 语义）：位移投影到最近的水平 / 垂直 / 45° 方向，
 * 斜拖时也能顺着对角线走。cos(π/2) 是 6e-17 不是 0：轴向分量必须逐位归零，
 * 否则「锁垂直」仍带极小水平漂移。
 */
function axisLock(dx: number, dy: number): [number, number] {
  const ang = Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) * (Math.PI / 4)
  const ux = Math.abs(Math.cos(ang)) < 1e-9 ? 0 : Math.cos(ang)
  const uy = Math.abs(Math.sin(ang)) < 1e-9 ? 0 : Math.sin(ang)
  const proj = dx * ux + dy * uy
  return [ux * proj, uy * proj]
}

/**
 * 分数坐标位移的 shift 方向锁：fx / fy 分别除以内容宽高，45° 只有换算到
 * 内容像素系投影、再换算回去才是视觉上的 45°（水平 / 垂直不受比例影响）。
 */
function contentAxisLock(
  layout: { width: number; height: number },
  dfx: number,
  dfy: number,
): [number, number] {
  const [dx, dy] = axisLock(dfx * layout.width, dfy * layout.height)
  return [dx / layout.width, dy / layout.height]
}

/**
 * 拖动时排除锁定对象；成组对象整组跟着走，**组内有锁定成员则整组都不动**
 * （规则唯一出处是 actions 的 movableTargets，方向键微调走的是同一个）。
 * 移动的面板带上整个落在它里面的标注（`lib/annotationScale.withFollowers`，ADR 0161 修订 2026-11-04）。
 */
export function draggableSelection(): {
  targets: CanvasObject[]
  blockedGroups: number
  /** 用户自己选中、能动的个数（不含跟着面板走的标注）：历史标签按它说 */
  picked: number
} {
  const { objects, blockedGroups } = movableTargets(useSelectionStore.getState().ids)
  const moving = objects.filter((o) => !o.hidden)
  return { targets: withFollowers(doc().objects, moving), blockedGroups, picked: moving.length }
}

/* -------------------------------------------------------------------------- */
/*  移动                                                                       */
/* -------------------------------------------------------------------------- */

/** 画出来的矩形 / 椭圆两边差不到这么多（相对长边）算「差一点就是正的」 */
const NEAR_SQUARE = 0.1
/** 线 / 箭头离水平或竖直不到这么多度算「差一点就是直的」 */
const NEAR_AXIS_DEG = 4

/** 一次绘制的粗粒度形状（纯函数）：`vec` = 起点到终点，`box` = 落下来的包围盒 */
export function drawShape(
  tool: DrawTool,
  vec: { x: number; y: number },
  box: { w: number; h: number },
  shift: boolean,
): Extract<ActivityDetail, { kind: 'shape.drawn' }> {
  let near = false
  if (!shift) {
    if (tool === 'rect' || tool === 'ellipse') {
      const long = Math.max(box.w, box.h)
      const diff = Math.abs(box.w - box.h)
      near = long > 0 && diff > 0.05 && diff / long < NEAR_SQUARE
    } else if (tool === 'arrow' || tool === 'line') {
      const deg = (Math.atan2(Math.abs(vec.y), Math.abs(vec.x)) * 180) / Math.PI
      const off = Math.min(deg, 90 - deg)
      near = off > 0.2 && off < NEAR_AXIS_DEG
    }
  }
  return { kind: 'shape.drawn', near, snapped: shift }
}

/** 手走的路「几乎是一条横 / 竖线」：一个方向超过这么远… */
const STRAIGHT_MIN_MM = 10
/** …另一个方向偏了不到这么多 */
const STRAIGHT_DRIFT_MM = 1
/** 「挪得很小」的上限 */
const TINY_MOVE_MM = 2

/** 一次拖动的粗粒度形状（纯函数；只出枚举与布尔，没有位置） */
export function dragShape(
  rawDx: number,
  rawDy: number,
  ev: { shiftKey: boolean; metaKey: boolean; ctrlKey: boolean },
  snapped: boolean,
): Extract<ActivityDetail, { kind: 'object.dragged' }> {
  const ax = Math.abs(rawDx)
  const ay = Math.abs(rawDy)
  const meta = ev.metaKey || ev.ctrlKey
  return {
    kind: 'object.dragged',
    track: Math.max(ax, ay) >= STRAIGHT_MIN_MM && Math.min(ax, ay) < STRAIGHT_DRIFT_MM ? 'straight' : 'free',
    size: Math.hypot(rawDx, rawDy) < TINY_MOVE_MM ? 'tiny' : 'normal',
    mods: ev.shiftKey ? (meta ? 'both' : 'shift') : meta ? 'meta' : 'none',
    snapped,
  }
}

export function startMoveDrag(e: ReactPointerEvent, objectId: string) {
  const store = useDocumentStore.getState()
  const { targets, blockedGroups, picked } = draggableSelection()
  warnBlockedGroups(blockedGroups, targets.length > 0)
  if (!targets.length) return
  const primary = targets.find((o) => o.id === objectId) ?? targets[0]
  const origin = new Map(targets.map((o) => [o.id, { x: o.x, y: o.y }]))
  const primaryVisual = visualBounds(primary)
  const excluded = new Set(targets.map((o) => o.id))
  const cands = candidatesFor(excluded)

  interaction().begin('move')
  store.beginTxn(moveLabel(picked))
  // 给提示引擎的手势形状（ADR 0177）：手走的原始位移（吸附 / 锁向之前）与最后一帧有没有吸上
  let rawDx = 0
  let rawDy = 0
  let lastSnapped = false

  trackPointer(e, {
    onMove: (ev, dxPx, dyPx) => {
      const t = getTransform()
      let dx = pxToMm(dxPx, t)
      let dy = pxToMm(dyPx, t)
      rawDx = dx
      rawDy = dy
      if (ev.shiftKey) {
        ;[dx, dy] = axisLock(dx, dy)
      }

      let snapX: number[] = []
      let snapY: number[] = []
      if (cands && !ev.metaKey && !ev.ctrlKey) {
        // 吸附用看得见的外接框（旋转过的标注取转出来的盒），随平移原样位移
        const moving: Rect = {
          x: primaryVisual.x + dx,
          y: primaryVisual.y + dy,
          w: primaryVisual.w,
          h: primaryVisual.h,
        }
        const snap = perfSpan('snap.compute', () => snapMove(moving, cands, snapTolMm(t)))
        dx += snap.dx
        dy += snap.dy
        snapX = snap.guideXs
        snapY = snap.guideYs
      }
      interaction().setSnap(snapX, snapY)
      lastSnapped = snapX.length > 0 || snapY.length > 0

      store.txnUpdate((d) => {
        for (const o of d.objects) {
          const start = origin.get(o.id)
          if (!start) continue
          o.x = start.x + dx
          o.y = start.y + dy
        }
      })
    },
    onEnd: (moved, ev, end) => {
      interaction().end()
      // pointercancel = 这次交互被系统作废，一律丢弃：不留位移、不进历史
      store.endTxn({ discard: !moved || end.cancelled })
      if (moved && !end.cancelled) emitActivity(dragShape(rawDx, rawDy, ev, lastSnapped))
    },
  })
}

/* -------------------------------------------------------------------------- */
/*  缩放                                                                       */
/* -------------------------------------------------------------------------- */

const isCornerDir = (dir: ResizeDir) =>
  (dir.includes('e') || dir.includes('w')) && (dir.includes('n') || dir.includes('s'))

/** 当前期刊 / 规范的"图内文字最小有效字号"（pt）；规范库没载入、或这一项读不到 = null（不判） */
function minEffectiveFontPt(): number | null {
  const ps = useProfileStore.getState()
  if (!ps.loaded) return null
  const { profile } = resolveCheckSpec(doc().profile, toCatalog(ps.specs))
  const v = profile.min_effective_font_size_pt
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

/**
 * 面板角缩放的状态句数据（`interaction.dragStatus`）：缩放 a% → b%、图内文字等效 pt、是否低于规范下限。
 * 缩放比 = `preflight.panelScale`；图内文字 = 图里**真实画出来的最小字号**（`preflight.drawnMinFontPt`，
 * 起手从 manifest 取一次）× 缩放比，下限判的也是它——与预检同一来源，不按固定 9 pt 估；
 * 读不到 manifest / 图里没有文字就不报 pt（只说缩放百分比），也不判下限，不拿估计值冒充事实；
 * `box` 是此刻的包围盒，其余字段取 `panel` 起手时的样子。位图源（按 dpi 评质量）不报 pt。
 */
function scaleReadout(
  panel: PanelObject,
  box: Rect,
  followOn: boolean,
  followCount: number,
  minSrcPt: number | null,
) {
  const at = (r: { w: number; h: number }) => {
    const p = { ...panel, w: r.w, h: r.h } as PanelObject
    const pt = panel.fileKind === 'raster' || minSrcPt == null ? null : scaledFontPt(minSrcPt, p)
    return { pct: Math.round(panelScale(p) * 100), pt }
  }
  const from = at(panel)
  const to = at(box)
  const floorPt = minEffectiveFontPt()
  return scaleDragStatus({
    fromPct: from.pct,
    toPct: to.pct,
    fromPt: from.pt,
    toPt: to.pt,
    low: floorPt != null && to.pt != null && to.pt < floorPt - FONT_FLOOR_TOL_PT,
    follow: { on: followOn, count: followCount },
    box: { x: box.x, y: box.y, w: box.w, h: box.h },
  })
}

/**
 * 拖八个缩放手柄。对象可能带任意角度 rotationDeg（x/y/w/h 恒为未旋转包围盒，
 * 旋转只由 ObjectView 的 CSS rotate 呈现），所以：
 * 1. 屏幕位移先反旋转回对象局部系，手柄方向才与 resizeRect 的 e/w/n/s 对得上；
 * 2. 局部系里算出的新包围盒再经 anchoredRect 落位，保证被拖手柄对面那个锚点
 *    在页面上不动（否则中心一变，图形会先整体跳一段）；
 * 3. 旋转后不再做吸附——候选线是页面 x/y 轴的，而旋转对象的可见边根本不平行于
 *    它们，硬吸只会把用户往一个看不出所以然的位置上拽。
 */
export function startResizeDrag(e: ReactPointerEvent, objectId: string, dir: ResizeDir) {
  e.stopPropagation()
  const store = useDocumentStore.getState()
  const target = doc().objects.find((o) => o.id === objectId)
  if (!target || target.locked) return
  const orig: Rect = { x: target.x, y: target.y, w: target.w, h: target.h }
  // 多图排版里拖面板的角：整个落在图里的标注（ADR 0161 修订 2026-11-04）按同一固定点、同一比例一起缩。
  // 起手定下跟随的集合与它们的起手快照（整个手势里不变）；它们随面板一起动，所以不当吸附候选
  const layoutCorner =
    target.type === 'panel' &&
    isCornerDir(dir) &&
    useWorkspaceStore.getState().mode === 'layout'
  const followOrigins = layoutCorner
    ? captureOrigins(annotationsInside(doc().objects, target as PanelObject))
    : []
  const excluded = new Set([objectId, ...followOrigins.map((f) => f.id)])
  const cands = candidatesFor(excluded)
  const isText = target.type === 'text'
  const vertical = target.type === 'text' && target.writingMode === 'vertical'
  const rot = objectRotation(target)
  // 面板的等比与否由它自己的宽高比锁定开关决定，形状仍是默认等比
  const keepRatio = target.type === 'panel' ? panelAspectLocked(target) : !isText
  // 等比缩放吸附（ADR 0128 §三）：锚点与候选在手势开始时定下，整个手势里下标不变（hold 靠它）
  const prefs = snapPrefs()
  const scaleSnap =
    prefs && !rot && !isText
      ? {
          fixed: scaleFixedPoint(orig, dir),
          anchors: scaleAnchorsFor(
            target,
            target.type === 'panel' ? exactPanelManifest(useRenderStore.getState(), target) : null,
            prefs.objects,
          ),
          cands: scaleSnapCandidates({
            objects: doc().objects,
            exclude: excluded,
            page: doc().page,
            guides: doc().guides,
            prefs,
            manifestOf: (p) => exactPanelManifest(useRenderStore.getState(), p),
          }),
          hold: createScaleHold(),
        }
      : null

  let lastPlacedX = orig.x
  interaction().begin('resize')
  const minSrcPt =
    layoutCorner && target.type === 'panel'
      ? drawnMinFontPt(exactPanelManifest(useRenderStore.getState(), target))
      : null
  if (layoutCorner) {
    interaction().setDragStatus(
      scaleReadout(target as PanelObject, orig, true, followOrigins.length, minSrcPt),
    )
  }
  store.beginTxn(hist('resizeObjects'))
  // 被拖手柄的对侧手柄：图幅在手势中途变了时，收尾换算绕这一点伸缩（面板恒无任意角
  // 旋转）。角柄 = 对角；边柄只提到一个轴，另一轴取中点（对边手柄的中心）——取
  // orig.x / orig.y 会把锚点落在对边的一个角上，两轴图幅同时变时对边手柄会上下 / 左右漂
  if (target.type === 'panel') {
    setTxnAnchor(objectId, {
      x: dir.includes('w') ? orig.x + orig.w : dir.includes('e') ? orig.x : orig.x + orig.w / 2,
      y: dir.includes('n') ? orig.y + orig.h : dir.includes('s') ? orig.y : orig.y + orig.h / 2,
    })
  }

  trackPointer(e, {
    onMove: (ev, dxPx, dyPx) => {
      const t = getTransform()
      const [dx, dy] = unrotateVecDeg(pxToMm(dxPx, t), pxToMm(dyPx, t), rot)
      // 角点按锁定状态等比，Alt 反转；shift 强制等比（Illustrator 语义，
      // 边柄按住 shift 也等比缩放）；文字只改宽度、不参与等比
      const corner = (dir.includes('e') || dir.includes('w')) && (dir.includes('n') || dir.includes('s'))
      const proportional =
        !isText && (corner ? ev.shiftKey || keepRatio !== ev.altKey : ev.shiftKey)
      let next = resizeRect(orig, dir, dx, dy, proportional)

      if (isText) {
        // 文字只改行长：横排改 x / w（y / h 还原），竖排改 y / h（x / w 还原——w 由列数撑开，x 随右边缘，
        // 都是 `TextView` 量出来写回的，拖动不碰）
        next = vertical
          ? { ...next, x: orig.x, w: orig.w }
          : { ...next, y: orig.y, h: orig.h }
      }

      // 缩放时只吸附正在移动的边
      const tol = snapTolMm(t)
      const snapX: number[] = []
      const snapY: number[] = []
      let feedback: SnapFeedback[] = []
      if (cands && !rot && !ev.metaKey && !ev.ctrlKey && !proportional) {
        if (dir.includes('e')) {
          const hit = snapEdge(next.x + next.w, cands.xs, tol)
          if (hit != null) {
            next.w = Math.max(3, hit - next.x)
            snapX.push(hit)
          }
        } else if (dir.includes('w')) {
          const hit = snapEdge(next.x, cands.xs, tol)
          if (hit != null) {
            next.w = Math.max(3, next.x + next.w - hit)
            next.x = hit
            snapX.push(hit)
          }
        }
        if (dir.includes('s')) {
          const hit = snapEdge(next.y + next.h, cands.ys, tol)
          if (hit != null) {
            next.h = Math.max(2, hit - next.y)
            snapY.push(hit)
          }
        } else if (dir.includes('n')) {
          const hit = snapEdge(next.y, cands.ys, tol)
          if (hit != null) {
            next.h = Math.max(2, next.y + next.h - hit)
            next.y = hit
            snapY.push(hit)
          }
        }
      }
      if (scaleSnap) {
        if (proportional && !ev.metaKey && !ev.ctrlKey) {
          const hit = snapScaleNearest({
            ...scaleSnap,
            size: orig,
            s0: next.w / orig.w,
            tol,
          })
          if (hit) {
            next = scaledRect(orig, dir, hit.s)
            ;(hit.axis === 'x' ? snapX : snapY).push(hit.line.v)
            // 反馈：胜出锚点所属的框（外框锚点 = 外框，子图 / 色条锚点 = 那个元素），吸附后的位置
            feedback = [
              feedbackFor(
                hit.axis,
                hit.line,
                scaledAnchorRect(hit.anchor, scaleSnap.fixed, hit.s),
                objectId,
              ),
            ]
          }
        } else {
          scaleSnap.hold.held = null
        }
      }
      interaction().setSnap(snapX, snapY, feedback)

      const placed = anchoredRect(orig, next, dir, rot)
      // 标注只在等比缩放时跟着走（一个比例才说得清）；这一帧非等比（面板解锁比例）就留在原处
      const following = followOrigins.length > 0 && proportional && orig.w > 0
      const factor = following ? placed.w / orig.w : 1
      if (layoutCorner) {
        interaction().setDragStatus(
          scaleReadout(
            target as PanelObject,
            placed,
            following,
            followOrigins.length,
            minSrcPt,
          ),
        )
      }
      store.txnUpdate((d) => {
        const o = d.objects.find((x) => x.id === objectId)
        if (!o) return
        if (vertical) {
          // 竖排文字只写行长一侧（y / h）：x / w 归 `TextView` 的写回，这里重写会把它量出来的值盖回按下时的
          o.y = placed.y
          o.h = placed.h
          // 旋转后「固定对侧不动」要把 x 也挪（anchoredRect）：只加这一帧相对上一帧的位移，不覆盖量出来的 x
          if (placed.x !== lastPlacedX) {
            o.x += placed.x - lastPlacedX
            lastPlacedX = placed.x
          }
        } else {
          o.x = placed.x
          o.y = placed.y
          o.w = placed.w
          if (!isText) o.h = placed.h
        }
        if (followOrigins.length) {
          // 固定点 = 被拖角的对角（面板恒无任意角旋转，anchoredRect 与 scaleFixedPoint 同口径）
          applyAnnotationScale(d.objects, followOrigins, scaleFixedPoint(orig, dir), factor)
        }
      })
    },
    onEnd: (moved, _ev, end) => {
      interaction().end()
      // pointercancel = 这次交互被系统作废，一律丢弃：不留位移、不进历史
      store.endTxn({ discard: !moved || end.cancelled })
    },
  })
}

/* -------------------------------------------------------------------------- */
/*  线状对象端点（箭头 / 直线形状）                                             */
/* -------------------------------------------------------------------------- */

/**
 * 拖动端点：端点存的是包围盒内的比例坐标，拖动时先算出两端的绝对 mm
 * 位置，再由两点重新推出包围盒，保证包围盒始终贴合线段。
 * 箭头与直线形状共用这条路径（端点字段同构，见 types/document.isLinear）。
 *
 * 带 rotationDeg 时，屏幕位移经 endpointDelta 解成局部位移（不是简单反旋转：
 * 包围盒随端点变，旋转支点也跟着动，详见 geometry.endpointDelta），之后整条
 * 链路仍在局部系里跑。15° 吸附因此吸的是局部角度——旋转角按 15° 步进（属性面板
 * 的默认档）时，屏幕上看到的仍是 15° 的整数倍。页面参考线吸附与缩放同理，
 * 旋转后不再参与：候选线是页面 x/y 轴的，与旋转后的可见方向对不上。
 */
export function startEndpointDrag(e: ReactPointerEvent, objectId: string, which: 'start' | 'end') {
  e.stopPropagation()
  const store = useDocumentStore.getState()
  const target = doc().objects.find((o) => o.id === objectId)
  if (!target || !isLinear(target) || target.locked) return

  const ends = lineEndpoints(target)
  const abs = (p: EndPoint) => ({
    x: target.x + p.rx * target.w,
    y: target.y + p.ry * target.h,
  })
  const fixed = abs(which === 'start' ? ends.end : ends.start)
  const movingStart = abs(which === 'start' ? ends.start : ends.end)
  const rot = objectRotation(target)
  const cands = candidatesFor(new Set([objectId]))

  interaction().begin('endpoint')
  store.beginTxn(hist(target.type === 'arrow' ? 'arrowEndpoint' : 'lineEndpoint'))

  trackPointer(e, {
    onMove: (ev, dxPx, dyPx) => {
      const t = getTransform()
      const [ldx, ldy] = endpointDelta(pxToMm(dxPx, t), pxToMm(dyPx, t), rot)
      let px = movingStart.x + ldx
      let py = movingStart.y + ldy

      if (ev.shiftKey) {
        // 15° 吸附，画示意箭头时很有用
        const dx = px - fixed.x
        const dy = py - fixed.y
        const len = Math.hypot(dx, dy)
        const ang = Math.round(Math.atan2(dy, dx) / (Math.PI / 12)) * (Math.PI / 12)
        px = fixed.x + Math.cos(ang) * len
        py = fixed.y + Math.sin(ang) * len
      }

      const snapX: number[] = []
      const snapY: number[] = []
      if (cands && !rot && !ev.metaKey && !ev.ctrlKey && !ev.shiftKey) {
        const tol = snapTolMm(t)
        const hx = snapEdge(px, cands.xs, tol)
        if (hx != null) {
          px = hx
          snapX.push(hx)
        }
        const hy = snapEdge(py, cands.ys, tol)
        if (hy != null) {
          py = hy
          snapY.push(hy)
        }
      }
      interaction().setSnap(snapX, snapY)

      const a = which === 'start' ? { x: px, y: py } : fixed
      const b = which === 'start' ? fixed : { x: px, y: py }
      const x = Math.min(a.x, b.x)
      const y = Math.min(a.y, b.y)
      const w = Math.max(Math.abs(b.x - a.x), 0.01)
      const h = Math.max(Math.abs(b.y - a.y), 0.01)

      store.txnUpdate((d) => {
        const o = d.objects.find((x) => x.id === objectId)
        if (!o || !isLinear(o)) return
        o.x = x
        o.y = y
        o.w = w
        o.h = h
        o.start = { rx: (a.x - x) / w, ry: (a.y - y) / h }
        o.end = { rx: (b.x - x) / w, ry: (b.y - y) / h }
      })
    },
    onEnd: (moved, _ev, end) => {
      interaction().end()
      // pointercancel = 这次交互被系统作废，一律丢弃：不留位移、不进历史
      store.endTxn({ discard: !moved || end.cancelled })
    },
  })
}

/* -------------------------------------------------------------------------- */
/*  框选                                                                       */
/* -------------------------------------------------------------------------- */

export function startMarquee(e: ReactPointerEvent) {
  const additive = e.shiftKey
  const base = additive ? [...useSelectionStore.getState().ids] : []
  const start = clientToMm(e.clientX, e.clientY)
  if (!additive) useSelectionStore.getState().clear()
  interaction().begin('marquee')

  trackPointer(e, {
    onMove: (ev) => {
      const cur = clientToMm(ev.clientX, ev.clientY)
      const rect: Rect = {
        x: Math.min(start.x, cur.x),
        y: Math.min(start.y, cur.y),
        w: Math.abs(cur.x - start.x),
        h: Math.abs(cur.y - start.y),
      }
      interaction().setMarquee(rect)
      const hit = doc()
        .objects.filter((o) => !o.hidden && isKnownObject(o) && rectsIntersect(o, rect))
        .map((o) => o.id)
      useSelectionStore.getState().set(expandGroups([...new Set([...base, ...hit])]))
    },
    onEnd: () => interaction().end(),
  })
}

/* -------------------------------------------------------------------------- */
/*  平移                                                                       */
/* -------------------------------------------------------------------------- */

export function startPan(e: ReactPointerEvent) {
  const { panX, panY } = useViewportStore.getState()
  interaction().begin('pan')
  trackPointer(e, {
    threshold: 0,
    onMove: (_ev, dx, dy) => useViewportStore.getState().setPan(panX + dx, panY + dy),
    onEnd: (moved, _ev, end) => {
      interaction().end()
      if (moved && !end.cancelled) emitActivity({ kind: 'view.drag_panned' })
    },
  })
}

/* -------------------------------------------------------------------------- */
/*  绘制新对象                                                                 */
/* -------------------------------------------------------------------------- */

/**
 * 新画出来的标注的默认颜色：**文档数据**（落进对象的 `color`），不是界面色——所以它不是 token。
 * 覆盖层的草稿预览（`OverlaySvg.DraftLinePreview`）读同一个常量：预览即成品。
 */
export const DRAW_COLOR = DRAW_COLOR_DEFAULT

const DEFAULT_DRAW: Record<string, { w: number; h: number }> = {
  text: { w: 40, h: 5 },
  arrow: { w: 30, h: 14 },
  rect: { w: 30, h: 20 },
  ellipse: { w: 30, h: 20 },
  line: { w: 30, h: 0.01 },
  // 三角形 / 菱形 / 多边形 / 大括号（2026-11-14 起也是拖画工具）：单击不拖时落的默认尺寸与原来「插入形状」相同
  triangle: { w: 20, h: 16 },
  diamond: { w: 20, h: 16 },
  polygon: { w: 20, h: 16 },
  brace: { w: 6, h: 24 },
  star: { w: 20, h: 20 },
  arc: { w: 20, h: 16 },
}

/**
 * 用当前工具拖出一个新对象；只是点一下则落一个默认尺寸的对象。
 * 完成后工具自动回到选择态（与 Figma / Illustrator 一致）。
 *
 * 箭头 / 直线拖动中把真实端点写进 draft：OverlaySvg 按最终样式实时预览
 * 那条线（不是包围盒虚线框），松手也用同一对端点落对象——吸附与 shift
 * 角度锁在预览里是什么样，落下来就是什么样。
 * shift（Illustrator 语义）：矩形 / 椭圆锁成正方形 / 正圆（锚在起点），
 * 箭头 / 直线锁 15° 角（与端点拖拽同一档）。
 */
export function startDraw(e: ReactPointerEvent, tool: DrawTool) {
  const store = useDocumentStore.getState()
  const start = clientToMm(e.clientX, e.clientY)
  const cands = candidatesFor(new Set())
  const linear = tool === 'arrow' || tool === 'line'
  interaction().begin('draw')

  trackPointer(e, {
    onMove: (ev) => {
      const t = getTransform()
      let cur = clientToMm(ev.clientX, ev.clientY, t)
      // shift 角度锁优先于吸附（与端点拖拽一致：锁角时不再吸附，两者会互相拆台）
      if (ev.shiftKey && linear) {
        const dx = cur.x - start.x
        const dy = cur.y - start.y
        const len = Math.hypot(dx, dy)
        const ang = Math.round(Math.atan2(dy, dx) / (Math.PI / 12)) * (Math.PI / 12)
        cur = { x: start.x + Math.cos(ang) * len, y: start.y + Math.sin(ang) * len }
        interaction().setSnap([], [])
      } else {
        if (cands && !ev.metaKey && !ev.ctrlKey) {
          const tol = snapTolMm(t)
          const hx = snapEdge(cur.x, cands.xs, tol)
          const hy = snapEdge(cur.y, cands.ys, tol)
          cur = { x: hx ?? cur.x, y: hy ?? cur.y }
          interaction().setSnap(hx != null ? [hx] : [], hy != null ? [hy] : [])
        }
        if (ev.shiftKey && tool !== 'text') {
          const dx = cur.x - start.x
          const dy = cur.y - start.y
          const side = Math.max(Math.abs(dx), Math.abs(dy))
          cur = {
            x: start.x + (dx < 0 ? -side : side),
            y: start.y + (dy < 0 ? -side : side),
          }
        }
      }
      interaction().setDraft({
        tool,
        x: Math.min(start.x, cur.x),
        y: Math.min(start.y, cur.y),
        w: Math.abs(cur.x - start.x),
        h: Math.abs(cur.y - start.y),
        ...(linear ? { start: { x: start.x, y: start.y }, end: cur } : {}),
      })
    },
    onEnd: (moved, ev, fin) => {
      const draft = interaction().draft
      // 优先用 draft 里的端点：吸附 / shift 锁角只作用于 onMove，
      // 直接读松手坐标会让最终对象与预览差一口气
      const end = draft?.end ?? clientToMm(ev.clientX, ev.clientY)
      interaction().end()
      // pointercancel：草稿丢掉，不落对象（工具也不该切回选择）
      if (fin.cancelled) return

      // 文字工具点在一条路径 / 形状的轮廓上（不拖）= 在它上面放路径文字，起点就在点的地方（ADR 0190）
      if (tool === 'text' && !moved) {
        const onPath = pathSourceAt([start.x, start.y], snapTolMm(getTransform()))
        if (onPath) {
          useUiStore.getState().setTool('select')
          createPathText(onPath.src, onPath.offset)
          return
        }
      }
      const fallback = DEFAULT_DRAW[tool]
      // 大括号竖直方向的拖动 w 可以很小（几乎垂直拖）：只要拖出了长度就认，不退回默认尺寸
      const dragged = moved && !!draft && (draft.w > 0.5 || (tool === 'brace' && draft.h > 0.5))
      const rect: Rect =
        dragged && draft ? draft : { x: start.x, y: start.y, w: fallback.w, h: fallback.h }
      // 大括号的几何永远朝竖直方向开口（「{」）：横向拖动 = 转 90° 摆，拖出的长度是括号的跨度、
      // 深度取默认深度与竖向位移里大的一个（否则拖成 1 mm 厚的细条）。包围盒仍是未旋转的，绕中心转。
      const horizontalBrace = tool === 'brace' && dragged && rect.w > rect.h
      let braceBox: Rect | null = null
      if (horizontalBrace) {
        const depth = Math.max(rect.h, DEFAULT_DRAW.brace.w)
        const cx = rect.x + rect.w / 2
        const cy = rect.y + depth / 2
        braceBox = { x: cx - depth / 2, y: cy - rect.w / 2, w: depth, h: rect.w }
      }

      const id = newId(tool[0])
      let created: CanvasObject
      if (tool === 'text') {
        const text: TextObject = {
          id,
          type: 'text',
          x: rect.x,
          y: rect.y,
          w: Math.max(rect.w, 12),
          h: 5,
          text: t('objectType.text'),
          sizePt: 10,
          bold: false,
          color: '#000000',
          align: 'left',
        }
        created = text
      } else if (tool === 'arrow' || tool === 'line') {
        // 箭头 / 直线沿实际拖动方向，而不是永远左上到右下（直线也不再永远水平）。
        // 点一下不拖时按 DEFAULT_DRAW 落一条：箭头默认斜向、直线默认水平。
        const sx = moved ? start.x : rect.x
        const sy = moved ? start.y : rect.y + (tool === 'arrow' ? rect.h : 0)
        const ex = moved ? end.x : rect.x + rect.w
        const ey = moved ? end.y : rect.y
        const x = Math.min(sx, ex)
        const y = Math.min(sy, ey)
        // 正好水平 / 竖直时另一边钳到 0.01：包围盒不能是零厚度（比例坐标要除它）
        const w = Math.max(Math.abs(ex - sx), 0.01)
        const h = Math.max(Math.abs(ey - sy), 0.01)
        const ends = {
          start: { rx: (sx - x) / w, ry: (sy - y) / h },
          end: { rx: (ex - x) / w, ry: (ey - y) / h },
        }
        created =
          tool === 'arrow'
            ? ({
                id,
                type: 'arrow',
                x,
                y,
                w,
                h,
                ...ends,
                strokePt: 1,
                color: DRAW_COLOR,
                head: 'end',
              } satisfies ArrowObject)
            : ({
                id,
                type: 'shape',
                shape: 'line',
                x,
                y,
                w,
                h,
                ...ends,
                strokePt: 1,
                color: DRAW_COLOR,
                fill: null,
              } satisfies ShapeObject)
      } else {
        const shape: ShapeObject = {
          id,
          type: 'shape',
          shape: tool,
          x: braceBox ? braceBox.x : rect.x,
          y: braceBox ? braceBox.y : rect.y,
          w: Math.max(braceBox ? braceBox.w : rect.w, 1),
          h: Math.max(braceBox ? braceBox.h : rect.h, 1),
          strokePt: 1,
          color: DRAW_COLOR,
          fill: null,
          ...(braceBox ? { rotationDeg: 90 } : {}),
          ...(tool === 'polygon' ? { sides: 6 } : {}),
          ...(tool === 'star' ? { sides: DEFAULT_STAR_POINTS } : {}),
        }
        created = shape
      }

      store.commit(hist('addShape', { shape: drawnToolMsg(tool) }), (d) => {
        d.objects.push(created)
      })
      // 给提示引擎（ADR 0177）：真拖出来的形状 / 线，差一点就规整却没按 ⇧
      if (moved && draft && draft.w > 0.5 && tool !== 'text') {
        emitActivity(drawShape(tool, { x: end.x - start.x, y: end.y - start.y }, draft, ev.shiftKey))
      }
      const ui = useUiStore.getState()
      // 在图内编辑态画标注：新对象属于画布层，必须先退出图内编辑，
      // 属性页才会跟到新对象上（否则它的属性根本改不了）
      if (ui.elementPanelId) ui.setElementPanel(null)
      useSelectionStore.getState().set([id])
      ui.setTool('select')
      if (tool === 'text') ui.setEditingText(id)
    },
  })
}

/* -------------------------------------------------------------------------- */
/*  参考线                                                                     */
/* -------------------------------------------------------------------------- */

/** 从标尺拖出新参考线；index 非空表示拖动已有参考线（拖回标尺则删除） */
export function startGuideDrag(e: ReactPointerEvent, axis: 'x' | 'y', index: number | null) {
  e.stopPropagation()
  const store = useDocumentStore.getState()
  const page = doc().page
  interaction().begin('guide')

  const posOf = (ev: PointerEvent | ReactPointerEvent) => {
    const p = clientToMm(ev.clientX, ev.clientY)
    return Math.round((axis === 'x' ? p.x : p.y) * 10) / 10
  }
  const inRange = (pos: number) => pos >= -2 && pos <= (axis === 'x' ? page.w : page.h) + 2

  if (index != null) store.beginTxn(hist('moveGuide'))

  trackPointer(e, {
    threshold: 0,
    onMove: (ev) => {
      const pos = posOf(ev)
      if (index == null) {
        interaction().setPendingGuide({ axis, pos })
      } else {
        store.txnUpdate((d) => {
          if (d.guides[index]) d.guides[index].pos = pos
        })
      }
    },
    onEnd: (moved, ev, end) => {
      const pos = posOf(ev)
      interaction().end()
      // pointercancel：参考线既不新增也不删除，正在拖的那条回到原位
      if (end.cancelled) {
        if (index != null) store.endTxn({ discard: true })
        return
      }
      if (index == null) {
        if (moved && inRange(pos)) {
          store.commit(hist('addGuide'), (d) => {
            d.guides.push({ axis, pos })
          })
        }
        return
      }
      store.endTxn({ discard: !moved })
      if (!inRange(pos)) {
        store.commit(hist('deleteGuide'), (d) => {
          d.guides.splice(index, 1)
        })
      }
    },
  })
}

/* -------------------------------------------------------------------------- */
/*  裁剪                                                                       */
/* -------------------------------------------------------------------------- */

export type CropHandle = ResizeDir

/**
 * 裁剪框以归一化比例存储（内容坐标系，与旋转 / 翻转无关）；拖动时限制在 0–1 内并
 * 保证最小 5% 边长。旋转 / 翻转的面板：屏幕位移与手柄先经画布画这张图的变换的逆
 * （`pageToContentVec` / `pageDirInContent`：先反转旋转、再反翻转）回到内容坐标系，再套同一套
 * 边缘逻辑；包围盒以「未裁剪整图的画布中心」为锚重算，偏移经同一个变换（`contentToPageVec`）
 * 落回页面——内容在画布上纹丝不动，动的只是取景窗（恒等变换时与旧公式逐项等价）。只认旋转的话，
 * 翻转面板上拖右边缘动的是左边缘、整张图还会跳开（#833）。
 */
export function startCropDrag(
  e: ReactPointerEvent,
  objectId: string,
  handle: CropHandle | 'move',
) {
  e.stopPropagation()
  const store = useDocumentStore.getState()
  const panel = doc().objects.find((o) => o.id === objectId)
  if (!panel || panel.type !== 'panel') return
  const crop = panel.crop ?? { x: 0, y: 0, w: 1, h: 1 }
  const rot = panelRotation(panel)
  const tf = panelContentTransform(panel)
  const swap = rotationSwaps(rot)
  // 未裁剪整图的显示尺寸（内容坐标系：90/270 时与包围盒长宽互换）
  const fullW = (swap ? panel.h : panel.w) / crop.w
  const fullH = (swap ? panel.w : panel.h) / crop.h
  const cHandle = handle === 'move' ? handle : pageDirInContent(panel, handle)
  // 取景窗中心相对整图中心的偏移（内容系）翻转、旋转到画布系，得到整图的画布锚点
  const [anchorDx, anchorDy] = contentToPageVec(
    tf,
    fullW * ((1 - crop.w) / 2 - crop.x),
    fullH * ((1 - crop.h) / 2 - crop.y),
  )
  const anchorX = panel.x + panel.w / 2 + anchorDx
  const anchorY = panel.y + panel.h / 2 + anchorDy

  interaction().begin('crop')
  store.beginTxn(hist('adjustCrop'))
  // 整图锚点：图幅在手势中途变了时，收尾换算绕它伸缩，整图在画布上仍然不动
  setTxnAnchor(objectId, { x: anchorX, y: anchorY })

  trackPointer(e, {
    onMove: (_ev, dxPx, dyPx) => {
      const t = getTransform()
      const [dxc, dyc] = pageToContentVec(tf, pxToMm(dxPx, t), pxToMm(dyPx, t))
      const du = dxc / fullW
      const dv = dyc / fullH
      let { x, y, w, h } = crop

      if (cHandle === 'move') {
        x = clamp(crop.x + du, 0, 1 - crop.w)
        y = clamp(crop.y + dv, 0, 1 - crop.h)
      } else {
        const MIN = 0.05
        if (cHandle.includes('w')) {
          const nx = clamp(crop.x + du, 0, crop.x + crop.w - MIN)
          w = crop.x + crop.w - nx
          x = nx
        } else if (cHandle.includes('e')) {
          w = clamp(crop.w + du, MIN, 1 - crop.x)
        }
        if (cHandle.includes('n')) {
          const ny = clamp(crop.y + dv, 0, crop.y + crop.h - MIN)
          h = crop.y + crop.h - ny
          y = ny
        } else if (cHandle.includes('s')) {
          h = clamp(crop.h + dv, MIN, 1 - crop.y)
        }
      }

      store.txnUpdate((d) => {
        const o = d.objects.find((x2) => x2.id === objectId)
        if (!o || o.type !== 'panel') return
        o.crop = { x, y, w, h }
        // 整图锚死在画布上，包围盒围着新取景窗重算
        const cw = fullW * w
        const ch = fullH * h
        const [offX, offY] = contentToPageVec(
          tf,
          fullW * ((1 - w) / 2 - x),
          fullH * ((1 - h) / 2 - y),
        )
        o.w = swap ? ch : cw
        o.h = swap ? cw : ch
        o.x = anchorX - offX - o.w / 2
        o.y = anchorY - offY - o.h / 2
      })
    },
    onEnd: (moved, _ev, end) => {
      interaction().end()
      // pointercancel = 这次交互被系统作废，一律丢弃：不留位移、不进历史
      store.endTxn({ discard: !moved || end.cancelled })
    },
  })
}

/* -------------------------------------------------------------------------- */
/*  图内元素编辑                                                               */
/* -------------------------------------------------------------------------- */

/**
 * 用 manifest bbox 做命中测试：面积小者优先，「图表外壳」类降权，
 * 边缘留 0.4% 容差。不依赖 SVG 内部结构，因此换 matplotlib 版本也不会失效。
 */
// isElementHidden 已随 manifest 几何一起收进 lib/elementGeom；原调用点从这里继续拿
export { isElementHidden }

/**
 * 命中评分的角色权重：重叠时谁该让路。
 *
 * 子图是容器，刻度与刻度标签是子图的外壳 —— 它们都不是「盖在别人上面」的
 * 内容，用户点到重叠区时想要的几乎总是那个内容元素。刻度标签尤其危险：
 * 它的 bbox 常常只有千分之几，纯比面积必赢，而 matplotlib 即使没把它画出来
 * （比如那条只放「CMP only」的窄条轴）也照样报一个 bbox，于是变成一块看不见
 * 的挡板，把真实文字标签的点击偷走。
 *
 * 降权而不是排除：单独摆在空白处的刻度标签仍然选得中，只是不再抢别人的。
 */
const HIT_PENALTY: Record<string, number> = {
  axes: 10,
  axes3d: 10,
  ticks: 20,
  ticklabel: 20,
}

/**
 * 沿**路径**命中的容差（mm，路径两侧各留这么宽）。图内独立箭头、曲线、
 * 填充/多边形的边线共用同一档——它们在用户眼里都是「点线本身」。
 */
export const PATH_HIT_MM = 1.5

/** 点到线段的距离，mm 系：分数坐标 x/y 分别乘以图宽图高，距离才是视觉距离 */
function arrowDistMm(
  size: [number, number],
  fx: number,
  fy: number,
  a: [number, number],
  b: [number, number],
): number {
  const px = fx * size[0]
  const py = fy * size[1]
  const ax = a[0] * size[0]
  const ay = a[1] * size[1]
  const bx = b[0] * size[0]
  const by = b[1] * size[1]
  const dx = bx - ax
  const dy = by - ay
  const len2 = dx * dx + dy * dy
  const t = len2 ? clamp(((px - ax) * dx + (py - ay) * dy) / len2, 0, 1) : 0
  return Math.hypot(px - (ax + dx * t), py - (ay + dy * t))
}

/**
 * 命中评分后的**全部候选**，按「谁该赢」升序排；`pickElement` 取的就是 `[0]`。
 *
 * 为什么要一张表：`pickElement` 只回答得了「点这儿选谁」。重叠到**评分逐位
 * 相同**时它给不出第二个答案——twinx 的孪生轴与宿主 bbox 一模一样、role 同为
 * `axes`，面积与降权都相等，先登记的宿主恒胜，twin 容器在画布上永远点不中
 * （issue #216）。两个 bbox 之间没有任何空间信号可用，唯一的出路是让用户说
 * 一句「换下一个」（⌥ 点击 / 命令面板轮换），而轮换要的正是这张有序候选表。
 *
 * 排序：先比评分，评分相同按 **manifest 里的登记序**——这与旧实现（严格
 * 小于才换优胜者）逐位相同，所以「**不轮换时**点这儿选谁」一个字节没变。
 * 评分相同的候选因此在表里**相邻**：宿主的下一个永远是它的孪生轴，轮换
 * 一步到位，不会先绕过一堆曲线。
 *
 * `figure` 不进这张表：它是 `pickElement` 的兜底命中，不是「压在这儿的候选」。
 */
export function pickElementStack(
  manifest: Manifest | null | undefined,
  fx: number,
  fy: number,
  lockedGids?: readonly string[],
): ManifestElement[] {
  if (!manifest) return []
  const PAD = 0.004
  /**
   * 分层（ADR 0086 修订，「看得见的墨迹在哪，就选谁」）：
   *  0 = 描边命中——在容差内的曲线 / 空心路径 / 填充元素的边线 / 箭头 / 字（字本身就是墨迹），
   *      且没有被画在它上面的**不透明**填充盖住；
   *  1 = 其余按旧规则（面积评分）：仅落在填充内部、bbox 命中的背景类元素（子图、图像、色条…）；
   *  2 = 被上层不透明填充盖住的候选（线或填充）：看不见，只留给 ⌥ 轮换。
   */
  type Tier = 0 | 1 | 2
  interface Hit {
    el: ManifestElement
    i: number
    tier: Tier
    /** 旧评分（面积），tier 1/2 用它排；tier 0 里作为墨迹面积 */
    score: number
    /** tier 0：光标离可见墨迹边缘的量化档（mm 档，0 = 落在墨迹上） */
    bucket: number
    /** 真实绘制次序；未知 = -1 */
    order: number
    /** 被盖判据的两个输入：是否参与遮挡检查，以及有效的盖住者 */
    geom?: ElementGeometry
    inside: boolean
  }
  const hits: Hit[] = []
  // 能盖住别人的不透明填充：光标落在它里面。锁定的也算——它在画面上照样盖着
  // （只是不参与被选）；隐藏的不算（画面上没有）
  const covers: { gid: string; order: number }[] = []
  for (const [i, el] of manifest.elements.entries()) {
    if (el.gid === 'figure') continue
    if (isElementHidden(el)) continue // 隐藏的元素不该再挡住点击
    const locked = lockedGids?.includes(el.gid) ?? false // 锁定元素只能从元素树选中
    // 图内独立箭头按线本身命中（与画布箭头同语义，见 hitTest.test 的沿线命中）：
    // 斜箭头的 bbox 是一大块空白矩形，按矩形命中会让远离线的点击也选中箭头、
    // 还把底下元素的点击偷走。评分用线的「墨迹面积」（长 × 2×容差，换算回
    // 分数系），与其余元素的 bbox 面积同一量纲。
    if (el.arrow_endpoints && el.arrow_endpoints.length >= 2) {
      if (locked) continue
      const [a, b] = el.arrow_endpoints
      const [sw, sh] = manifest.size_mm
      const d = arrowDistMm(manifest.size_mm, fx, fy, a, b)
      if (d > PATH_HIT_MM) continue
      const lenMm = Math.hypot((b[0] - a[0]) * sw, (b[1] - a[1]) * sh)
      hits.push({
        el,
        i,
        tier: 0,
        score: (lenMm * 2 * PATH_HIT_MM) / (sw * sh),
        bucket: strokeDistBucket(null, d),
        order: el.paint_order ?? -1,
        inside: false,
      })
      continue
    }
    // 有真实路径的元素（曲线 / 填充 / 独立形状）按**路径**命中，不用 bbox：
    // 一条斜曲线的 bbox 是一大块空白矩形，按矩形命中会让离线很远的点击也选中
    // 它，还把底下元素的点击偷走。填充区域内部照旧算命中（点进去就是选它），
    // 空心的只在描边附近命中。裁剪框之外一律不命中（那儿本来就看不见）。
    if (el.geometry) {
      const geom = el.geometry
      // 容差要把**画出来的那条粗线**算进去：固定 1.5mm 只覆盖中心线，
      // 粗线的边缘像素会落在容差之外（geomHitTolMm 的注释里有账）
      const tol = geomHitTolMm(geom, PATH_HIT_MM)
      const inside = geomContains(geom, fx, fy)
      const order = geom.paint_order ?? -1
      if (inside && geomIsOpaqueFill(geom) && order >= 0) covers.push({ gid: el.gid, order })
      if (locked) continue
      // 离路径多远：填充内部且自己没画边线的，不需要算（只有 `inside` 才是命中）
      const dist =
        inside && geom.fill && !geom.stroke ? Infinity : geomDistMm(geom, manifest.size_mm, fx, fy)
      const near = dist <= tol
      if (!inside && !near) continue
      // 描边命中：空心路径靠近路径；填充元素只有**自己画了边线**才算（没边线的半透明幕墙，
      // 边界上什么也看不到）。填充外沿的容差带照旧是命中，但只算「填充类」（tier 1，
      // 旧的墨迹面积评分），不升到描边层
      if (near && (!geom.fill || geom.stroke)) {
        // 描边命中：墨迹面积评分（一条线的墨迹极小，因此总能从子图容器手里把点击拿回来），
        // 同一量纲；再按离墨迹的远近分档
        hits.push({
          el,
          i,
          tier: 0,
          score: geomInkAreaFrac(geom, manifest.size_mm, tol),
          bucket: strokeDistBucket(geom, dist),
          order,
          geom,
          inside,
        })
      } else {
        // 仅落在填充内部（或外沿容差带）：评分用真实面积（小的赢），沿用旧规则
        hits.push({
          el,
          i,
          tier: 1,
          score: inside
            ? geomAreaFrac(geom) * (HIT_PENALTY[el.role] ?? 1)
            : geomInkAreaFrac(geom, manifest.size_mm, tol),
          bucket: 0,
          order,
          geom,
          inside,
        })
      }
      continue
    }
    if (locked) continue
    const [x, y, w, h] = el.bbox
    if (fx < x - PAD || fx > x + w + PAD || fy < y - PAD || fy > y + h + PAD) continue
    // 字 / 图例本身就是墨迹：命中它的框 = 点在可见的东西上，和线同一层（落在 0 档、按面积比，
    // 与旧评分逐位相同）。背景类（子图、图像、色条、刻度外壳、散点退回的 bbox…）留在 tier 1
    // 只有**次序已知**的字 / 图例才升到 tier 0：次序未知就没法判它是否被后画的不透明填充
    // 盖住，留在 tier 1 按旧面积评分（逐位回到旧行为）
    const order = el.paint_order ?? -1
    hits.push({
      el,
      i,
      tier: INK_BBOX_ROLES.has(el.role) && order >= 0 ? 0 : 1,
      score: w * h * (HIT_PENALTY[el.role] ?? 1),
      bucket: 0,
      order,
      inside: false,
    })
  }
  // 被上层不透明填充盖住的候选（几何元素与端点箭头）降到 tier 2（次序未知不判遮挡）
  for (const h of hits) {
    if (h.order < 0 || h.tier === 2) continue
    if (covers.some((c) => c.gid !== h.el.gid && c.order > h.order)) h.tier = 2
  }
  // 次序：先分层。tier 0 里先比离墨迹的远近档，再比墨迹面积（短网格段不能因为面积小就
  // 抢走正落在长曲线上的点击），同档再看谁画在上层；其余层按旧面积评分。
  // 全部打平时按登记序：这一条就是 twin 与宿主的次序，也是「不轮换时行为不变」
  // 的兑现点。别改成纯 `a.score - b.score` 靠 sort 的稳定性兜着——那是隐含依赖，
  // 而这里正是重叠候选唯一的次序来源。
  hits.sort((a, b) => {
    if (a.tier !== b.tier) return a.tier - b.tier
    if (a.tier === 0) {
      return a.bucket - b.bucket || a.score - b.score || b.order - a.order || a.i - b.i
    }
    return a.score - b.score || a.i - b.i
  })
  return hits.map((h) => h.el)
}

/** 本身就是墨迹的 bbox 元素（字、图例）：点中它们的框就是点在可见的东西上 */
const INK_BBOX_ROLES = new Set(['text', 'title', 'axis_label', 'legend', 'legend_text'])

export function pickElement(
  manifest: Manifest | null | undefined,
  fx: number,
  fy: number,
  lockedGids?: readonly string[],
): ManifestElement | null {
  return (
    pickElementStack(manifest, fx, fy, lockedGids)[0] ??
    manifest?.elements.find((e) => e.gid === 'figure') ??
    null
  )
}

/**
 * 轮换的一步：在 `pickElementStack` 里从 `currentGid` 往后走一格（到头绕回）。
 *
 * `currentGid` 不在这堆里（刚从别处点过来、选的是元素树里另一个东西）时从
 * **第一名**开始——也就是普通点击会选中的那一个。⌥ 的第一下不该跳过用户
 * 本来就要的那个元素。
 *
 * `anchor` = 「无论如何都要在表里的那一个」，给**没有指针**的入口用：那条路
 * 拿元素 bbox 的中心当探针，而 **bbox 中心不一定落在那个元素身上**——U 形
 * 曲线的中心落在杯口里，离描边十几毫米。不兜住的话第一下就跳到底下的容器上，
 * 而且此后再也回不来（表里根本没有它），「轮换」变成单程票。bbox 一定包含
 * 自己的中心，所以把它排在表首既恒成立、也保住了「走一圈回到原地」。命中真的
 * 落在它身上时它本来就在表里，这一步什么都不做。
 */
export function cycleElementAt(
  manifest: Manifest | null | undefined,
  fx: number,
  fy: number,
  lockedGids: readonly string[] | undefined,
  currentGid: string | null,
  anchor?: ManifestElement | null,
): { el: ManifestElement; index: number; total: number } | null {
  const hits = pickElementStack(manifest, fx, fy, lockedGids)
  const stack =
    anchor && !hits.some((e) => e.gid === anchor.gid) ? [anchor, ...hits] : hits
  if (!stack.length) return null
  const at = currentGid ? stack.findIndex((e) => e.gid === currentGid) : -1
  const next = at < 0 ? 0 : (at + 1) % stack.length
  return { el: stack[next], index: next + 1, total: stack.length }
}

/**
 * ⌥ 点击 / 命令面板的「在重叠元素间轮换」：把选中挪到同一个点上的下一个候选，
 * 并把**现在选中的是谁**说出来。
 *
 * 为什么必须说出来：孪生轴与宿主的选择框逐像素重合，只换 `selectedGids` 的话
 * 画布上一个像素都不变，轮换在用户眼里就成了「随机换了个选中项」。措辞用元素树 /
 * 属性页那一份（`engineLabel`，「子图 2（右轴）」），不另造第二套；toast 自带
 * `aria-live`，读屏器也听得到。
 *
 * 几何权威按 ADR 0017：命中测试只认 `displayedExactManifest`，权威没就位就什么都
 * 不动（调用方去说「正在同步」）。
 */
export function cycleOverlapAt(
  panel: PanelObject,
  fx: number,
  fy: number,
  anchor?: ManifestElement | null,
): boolean {
  const manifest = displayedExactManifest(panel)
  if (!manifest) return false
  const ui = useUiStore.getState()
  const current = ui.selectedGids.length === 1 ? ui.selectedGids[0] : null
  const step = cycleElementAt(manifest, fx, fy, panel.lockedGids, current, anchor)
  if (!step) return false
  ui.setSelectedGid(step.el.gid)
  ui.setStatus(
    msg(
      'status.elementCycled',
      { label: engineLabel(step.el.label), index: step.index, total: step.total },
      'workspace',
    ),
    'info',
  )
  return true
}

/**
 * 连着按同一条命令时**探针不动**的记账。
 *
 * 指针那条路的探针是固定的（用户按住不动的那一点），所以它天然是个环：走一圈
 * 回到原地。键盘这条路每次现从「当前选中元素 bbox 中心」取点，而选中项每按一
 * 下就变——探针跟着漂走，第三下就落到另一组候选里去了，「轮换」变成单程票，
 * 出得去回不来（U 形曲线走到子图之后再也回不到曲线上）。
 *
 * 所以一轮连续轮换里探针只取一次，anchor 也只认起手那个元素。**自失效**：
 * 同一轮必须仍在同一次打开、同一份已显示的几何上，选区还是上次轮换写下的那一份。
 * 选到别处又回来时 gid 可以相同。以清单作弱键，探针不延长图形的寿命。
 */
const cycleProbe = new WeakMap<Manifest, {
  panelId: string
  selection: readonly string[]
  still: () => boolean
  /** 起手那个元素：整轮的 anchor 都是它，否则第二下就把它挤出候选表了 */
  anchorGid: string
  fx: number
  fy: number
}>()

/** ⌥ 轮换在键盘上可不可用：图内编辑态 + 恰好选中一个非 figure 的元素。 */
export function canCycleOverlapSelection(): boolean {
  const ui = useUiStore.getState()
  if (!ui.elementPanelId || ui.selectedGids.length !== 1) return false
  return ui.selectedGids[0] !== 'figure'
}

/**
 * 键盘 / 命令面板入口：没有指针，就拿**当前选中元素 bbox 的中心**当那个点。
 *
 * 这不是第二套判据——轮换仍然是 `cycleOverlapAt` 那一份，只是换了个取点方式。
 * 孪生轴与宿主的 bbox 逐位相同，中心自然同时落在两者里，所以从宿主出发一步
 * 就到孪生轴（评分相同 ⇒ 表里相邻）。
 */
export function cycleOverlapSelection(): boolean {
  const ui = useUiStore.getState()
  if (!canCycleOverlapSelection()) return false
  const panel = doc().objects.find((o) => o.id === ui.elementPanelId)
  if (panel?.type !== 'panel') return false
  const gid = ui.selectedGids[0]
  const manifest = displayedExactManifest(panel)
  if (!manifest) return false
  const el = manifest.elements.find((e) => e.gid === gid)
  if (!el) return false
  const [x, y, w, h] = el.bbox
  // 同一轮里探针不动（见 cycleProbe）；新的一轮才从 bbox 中心取点
  const prior = cycleProbe.get(manifest)
  const run = prior?.panelId === panel.id && prior.selection === ui.selectedGids && prior.still()
    ? prior : { anchorGid: gid, fx: x + w / 2, fy: y + h / 2 }
  // anchor 认**起手那个元素**，不是此刻选中的那个：认后者的话第二下就把起手的
  // 元素挤出候选表，环从 3 缩成 2，还是回不去
  const anchor = manifest.elements.find((e) => e.gid === run.anchorGid) ?? el
  if (!cycleOverlapAt(panel, run.fx, run.fy, anchor)) return false
  const now = useUiStore.getState().selectedGids
  cycleProbe.set(manifest, {
    panelId: panel.id, selection: now, still: captureDocumentLoad().still,
    anchorGid: run.anchorGid, fx: run.fx, fy: run.fy,
  })
  return true
}

/**
 * 拖动图内可拖元素：先直接平移 SVG 里对应的 <g> 做乐观预览，
 * 松手才把新锚点写成 override 触发真渲染。
 */
/**
 * 拖动类操作的诊断记录（ADR 0016 §6 的表：**只记录，不阻断**）。
 *
 * 拖动的输入是用户对着**看得见的像素**拖指针，操作与所见自洽；中途弹一个
 * 拒绝反而是伤害。所以这里不拦，只把三个变体身份留在 trace 里——真出了
 * 「拖完位置不对」的 issue，`exact_authority: false` 就是第一条线索。
 *
 * `anchorFromDocument` 单独记一笔：基准锚点取自文档已有 override（安全）
 * 还是取自 manifest（几何过期时就是错的基准）。
 */
/**
 * 文档里**真的**写着这条 override 吗。
 *
 * 不能用 `anchorOf(...) != null` / `positionOf(...) != null` 代替：那两个函数
 * 在没有 override 时会退回 manifest 的值（`el.anchor` / editable 的 position），
 * 于是判据恒真——`anchor_from_document` 会永远报 true，把它本来要诊断的那个
 * 区别（基准取自文档 还是 取自可能过期的 manifest）恰好藏了起来。
 */
function hasOverride(panel: PanelObject, gid: string, prop: string): boolean {
  return panel.overrides.some((o) => o.gid === gid && o.prop === prop)
}

function noteDragBegin(
  type: 'element.drag.begin' | 'axes.drag.begin' | 'resize.begin',
  panel: PanelObject,
  gid: string,
  prop: string,
  anchorFromDocument: boolean,
): void {
  const view = readAuthority(panel)
  recordDiagnosticEvent({
    type,
    panel: panelHash(panel.id),
    gid,
    prop,
    ...authorityFields(view),
    exact_authority: view.exact,
    anchor_from_document: anchorFromDocument,
  })
}

function noteDragCommit(
  type: 'element.drag.commit' | 'axes.drag.commit' | 'resize.commit',
  panelId: string,
  gid: string,
  prop: string,
  patchCount: number,
): void {
  // 收尾时**从文档现取**：闭包里那份 panel 可能已经是上一帧的了
  const panel = useDocumentStore.getState().doc.objects.find((o) => o.id === panelId)
  if (panel?.type !== 'panel') return
  const view = readAuthority(panel)
  const fields = authorityFields(view)
  recordDiagnosticEvent({
    type,
    panel: panelHash(panelId),
    gid,
    prop,
    patch_count: patchCount,
    document_variant: fields.document_variant,
    authority_variant: fields.authority_variant,
    exact_authority: view.exact,
  })
}

/**
 * 拖形状时「带着内容走」的开关：**按住 ⌘ / Ctrl = 只拖它自己**。与拖动时临时关吸附
 * 是同一个修饰键、同一种语义（按住时关掉那个聪明的默认行为），⇧ 锁向与 ⌥ 轮换各有
 * 所属；拖动途中随时按下 / 松开都生效。**提交按松手那个 pointerup 上的修饰键**
 * （#553 评审）：停住不动时按下 / 松开 ⌘ 然后立刻松手，中间不一定有 pointermove，
 * 拿最后一帧 move 的状态就会提交错的跟随集合。
 */
const carriesContents = (ev: { metaKey: boolean; ctrlKey: boolean }) => !ev.metaKey && !ev.ctrlKey

/**
 * 被带着走的内容的乐观预览：整体平移的（文字、形状、两端都在框里的箭头）平移 SVG 组；
 * 只有一端跟随的箭头形状变了，交给覆盖层画虚线（`previewLine`，预览平面的一部分：
 * 松手后留到权威渲染换上来）。`on=false`（按住了 ⌘）时全部归位。
 */
function previewCarried(items: CarriedItem[], dfx: number, dfy: number, on: boolean): void {
  for (const it of items) {
    const whole = !it.ends || (it.ends[0] && it.ends[1])
    if (whole) previewTransform(it.gid, on ? dfx : 0, on ? dfy : 0)
    else if (on) {
      const [a, b] = it.endpointsAt(dfx, dfy)!
      previewLine(it.gid, { a, b })
    } else previewLine(it.gid, null)
  }
}

/* -------------------------------------------------------------------------- */
/*  图内平移：拖动与方向键微调共用的一份移动规则（ADR 0093）                    */
/* -------------------------------------------------------------------------- */

/**
 * 图内一次**平移**：起手时量好基准（锚点 / position / 端点 / 组框）、随行元素与形状
 * 装着的内容，之后只接「累计的内容分数位移」（y 向下）。
 *
 * 指针拖动（`trackInFigureMove`）与方向键微调（`canvas/nudge.ts`）是它仅有的两个输入端：
 * 谁能动、带谁走、贴边怎么钳、拖回原处不写（GEO-07）、一次提交写哪几条 override，
 * 只在这里算一遍——两边各写一份的话，迟早一边带着随行元素走、另一边不带。
 *
 * 构造时就开预览会话（`beginElementPreview`），之后必须以 `commit` 或 `cancel` 收尾。
 */
export interface InFigureMove {
  /** 吸附用：被移动的框（内容分数、top-origin）；null = 这类移动不吸附 */
  snapBox: Rect4 | null
  /**
   * 被移动元素的吸附语义类型（`snapKindOf`），跨图只配同类（ADR 0128 §二）；
   * 缺省 = 不跨图（多选整组、箭头），只吸本图与参考线
   */
  snapKind?: SnapKind
  /** 吸附候选里要排除的：被移动的元素、它们的后代、随行元素与被带着走的内容 */
  moving: (gid: string) => boolean
  /** 按住 / 松开 ⌘ / Ctrl 时要切换预览的那些被带着走的内容（`trackInFigureMove` 的 `frame` 按键重算） */
  carryPreview: CarriedItem[]
  /**
   * 累计位移在落点处被钳位后的**实际**位移（子图被钳在图框内）；缺省 = 不钳位。吸附反馈的自身框取它，
   * 免得虚线框跑到子图实际够不着的线上
   */
  settle?: (dfx: number, dfy: number) => [number, number]
  /** 落点会被钳在面板内（子图 / 色条平移）：吸附候选只留面板范围内的线 */
  clampedToPanel?: boolean
  /** 预览到累计位移：只改 SVG DOM 与覆盖层，不写文档、不进历史、不发后端 */
  preview: (dfx: number, dfy: number, carry: boolean) => void
  /** 以累计位移提交：一条撤销、一次权威渲染。净位移为零时与取消同样处理，回 false */
  commit: (dfx: number, dfy: number, carry: boolean) => boolean
  /** 还原预览、不写文档；`cancelled` = 被系统 / Esc 作废（诊断用） */
  cancel: (cancelled: boolean) => void
}

/**
 * 单个图内元素按哪一种平移走。PanelView 按下时的分派与方向键微调都认这一处：
 * 能缩放的（子图、位图经 geom 代理到宿主子图）挪 position，独立箭头整体平移端点，
 * 其余可拖的挪锚点；都不是 = 这个元素不能移动。
 */
export function inFigureMoveOf(
  panel: PanelObject,
  manifest: Manifest | null | undefined,
  el: ManifestElement,
): InFigureMove | null {
  if (el.resizable) return axesMove(panel, geomTarget(manifest, el))
  if (el.arrow_endpoints) return arrowMove(panel, el)
  // 可逐段编辑的线：整条平移也写 points_frac（方向键 / 多选整组走这里；按下拖的是一段，见 startLineEdit）
  if (el.draggable && el.line_points) return lineMove(panel, el)
  if (el.draggable && el.anchor) return elementMove(panel, el)
  // 框里的文字：拖的是外框（引擎报的 `drag_host`）；外框自己拖不动（像素坐标的插框）就照旧说「拖不动」；
  // 外框在元素树里锁了就不借道拖它（文字自己没锁，指针与方向键都会走到这里，不拦就绕过了锁）
  if (el.drag_host && !panel.lockedGids?.includes(el.drag_host)) {
    const host = manifest?.elements.find((m) => m.gid === el.drag_host)
    if (host && host.gid !== el.gid && !host.drag_host) return inFigureMoveOf(panel, manifest, host)
  }
  return null
}

/**
 * 按下这一刻，图内指针手势的依据（处理器闭包里的 panel 与它那一帧的 manifest）是否已经过期。
 *
 * 命中层与选中框手柄的处理器拿的是上一次 React 渲染时的 obj / manifest；同一个 pointerdown
 * 先经过 window 捕获阶段的监听——方向键微调在那里收尾（`finishNudge`），可能刚提交了一条
 * override、让几何权威失效，而 React 还没来得及重渲染。照闭包里的旧基线起拖，松手会把刚提交
 * 的位移盖掉，随行元素也在没有权威的时候算（Codex #671）。判据：文档里这份面板的 overrides
 * 已经不是闭包那一份，或它此刻没有挂上画面的几何权威（ADR 0017）。过期时调用方吞掉这一下：
 * React 随即把命中层重渲染成「等权威」的停摆层、手柄收掉，与权威缺席时同一个表现。
 */
export function inFigureBasisStale(panel: PanelObject): boolean {
  const live = useDocumentStore.getState().doc.objects.find((o) => o.id === panel.id)
  return live?.type !== 'panel' || live.overrides !== panel.overrides || !displayedExactManifest(live)
}

/**
 * 图内指针处理器的统一包装：`inFigureBasisStale(panel)` 为真时吞掉这一下（`stopPropagation`；
 * 右键再 `preventDefault`，不让系统菜单冒出来），否则照常交给 `handler`。
 *
 * 闭包里读 obj / manifest 的指针处理器一律经它（清单，新增处理器照此登记）：
 *   - 命中层（PanelView `ElementHitLayer`）：主键 `pointerdown`（选中 / ⌥ 轮换 / 切刻度 /
 *     框选 / 起拖）、`contextmenu`（命中 → 选中 → 快速编辑）、`dblclick`（命中 → 快速改字）；
 *   - 选中框手柄（OverlaySvg `ElementBoxes`）：组缩放 / 子图缩放 / 图例缩放 / 箭头端点的 `pointerdown`。
 * 不经它的，理由写在这里：
 *   - 命中层非主键 `pointerdown`：处理器直接 return、不读几何，而且必须冒到画布（中键平移）；
 *     右键真正读几何的是随后的 `contextmenu`；
 *   - 命中层 `pointermove` / `pointerleave`：只改悬停高亮与光标，不改选中、不弹出；权威一走
 *     命中层就重渲染成停摆层，悬停随之清掉；
 *   - 命中层与手柄都没有 `wheel` 处理器（滚轮缩放在画布层，只读视口）；
 *   - OverlaySvg 的画布对象手柄（参考线 / 缩放 / 端点 / 裁剪）：按 id 从 store 现取，不读闭包。
 */
export function guardStale<E extends { type: string; stopPropagation(): void; preventDefault(): void }>(
  panel: PanelObject,
  handler: (e: E) => void,
): (e: E) => void {
  return (e) => {
    if (inFigureBasisStale(panel)) {
      e.stopPropagation()
      if (e.type === 'contextmenu') e.preventDefault()
      return
    }
    handler(e)
  }
}

/**
 * `inFigureMoveOf` 回 null 时，**为什么**不能移动（ADR 0100）。用户说「拖不动」多半是
 * 这一刻什么都没发生：按下、拖、松手，画面一动不动、也没有一句话。判据紧挨着
 * `inFigureMoveOf`、只读同一份 manifest 事实，别在别处另写一份「谁能拖」。
 *
 * - `series`：数据系列（曲线、散点、柱、误差棒、等值线……）——位置就是数据，按设计不拖；
 * - `annotationArrow`：带文字的标注的箭头（manifest `arrow_of`）——尖钉在数据点上、尾巴跟着
 *   文字走，拖文字；别的给不出端点的箭头归 `unsupported`；
 * - `legendEntry`：图例项跟着图例走；`ticks`：刻度文字跟着刻度走；
 * - `axisLabel3d`：3D 轴标题的位置由视角算，属性页调它离轴的距离；
 * - `pixelCoords`：按像素 / 字号单位或别的对象定位的文字，换分辨率导出时会漂，不宣称可拖；
 * - `hostPlaced`：次坐标轴 / 寄生轴，落位由宿主子图决定（引擎给了 `position` 的理由码）；
 * - `unsupported`：其余（认不出来的 Artist）——暂不支持，说实话。
 */
export type ImmovableReason =
  | 'series'
  | 'annotationArrow'
  | 'legendEntry'
  | 'ticks'
  | 'axisLabel3d'
  | 'pixelCoords'
  | 'hostPlaced'
  | 'unsupported'

const SERIES_ROLES = new Set([
  'line',
  'scatter',
  'bar',
  'bar_series',
  'errorbar',
  'stem_series',
  'fill',
  'collection',
  'linecoll',
])

export function inFigureImmovableReason(el: ManifestElement): ImmovableReason {
  if (SERIES_ROLES.has(el.role)) return 'series'
  // 只有「属于一段有字的标注」的箭头才是拖文字的那回事；给不出端点的独立箭头
  // （`FancyArrowPatch(path=…)`）、坐标系逆算不回去的纯箭头注释都没有文字可拖
  if (el.role === 'arrow_patch') return el.arrow_of ? 'annotationArrow' : 'unsupported'
  if (el.role === 'legend_text') return 'legendEntry'
  if (el.role === 'ticks' || el.role === 'ticklabel') return 'ticks'
  if (el.role === 'axis_label') return 'axisLabel3d'
  if (el.role === 'text' || el.role === 'title') return 'pixelCoords'
  if (el.role === 'axes' || el.role === 'axes3d' || el.role === 'colorbar') return 'hostPlaced'
  return 'unsupported'
}

/** 「为什么拖不动」那句话（toast 走 `setStatus`，`StatusToasts` 自带 aria-live） */
export function immovableMessage(el: ManifestElement): UiMessage {
  return msg(
    `status.dragNotMovable.${inFigureImmovableReason(el)}`,
    { label: engineLabel(el.label) },
    'workspace',
  )
}

/**
 * 选中的组不能整体变换（`elementGeom.groupTransformBlocked`），又在组里按下：点一下照常钻进去
 * 选中点到的那个（`onTap`）；**真的拖起来**才按原因说一句，一次手势只说一次。不写文档、不进
 * 历史，也不落到单选分派把能动的那个成员单独拖走——与 `explainImmovableDrag` 同一个形状，
 * 方向键微调说的是同一句。
 */
export function explainBlockedGroupDrag(
  e: ReactPointerEvent,
  reason: GroupBlockReason,
  onTap: () => void,
) {
  let told = false
  trackPointer(e, {
    onMove: () => {
      if (told) return
      told = true
      useUiStore.getState().setStatus(groupBlockedMessage(reason), 'info')
    },
    onEnd: (moved, _ev, end) => {
      if (!moved && !end.cancelled) onTap()
    },
  })
}

/** 按下图内元素开始拖动（PanelView 的单选分派）。回 false = 这个元素不能移动 */
export function startInFigureDrag(
  e: ReactPointerEvent,
  panel: PanelObject,
  manifest: Manifest | null | undefined,
  el: ManifestElement,
  layout: { width: number; height: number },
): boolean {
  const mv = inFigureMoveOf(panel, manifest, el)
  if (!mv) {
    explainImmovableDrag(e, el)
    return false
  }
  trackInFigureMove(e, panel, layout, mv)
  return true
}

/**
 * 按下的是不能移动的元素：点一下照常只是选中；**真的拖起来**（过了阈值）才说一句为什么，
 * 一次手势只说一次。不写文档、不进历史、不占 `interactionStore.kind`。
 */
function explainImmovableDrag(e: ReactPointerEvent, el: ManifestElement) {
  let told = false
  trackPointer(e, {
    onMove: () => {
      if (told) return
      told = true
      useUiStore.getState().setStatus(immovableMessage(el), 'info')
    },
    onEnd: () => {},
  })
}

/**
 * 指针这一端：屏幕位移 → 内容分数（旋转、倍率变化见 `contentDelta`）→ shift 锁向 →
 * 吸附 → 交给 move。松手写 onMove 最后一次的位移：shift 锁向只作用于 onMove，
 * 重读松手坐标的话 shift 先于抬指松开时落点会与预览差一口气。
 */
function trackInFigureMove(
  e: ReactPointerEvent,
  panel: PanelObject,
  layout: { width: number; height: number },
  mv: InFigureMove,
  /** 按下又松开、没拖动（也没被作废）时调用 */
  onTap?: () => void,
) {
  e.stopPropagation()
  const finishPress = beginElementPress(panel.id)
  const toContent = contentDelta(panel, layout)
  // raw = 未吸附的原始位移（含 ⇧ 锁向）；last = 按当前修饰键算出的最终位移（松手提交它）。
  // 吸上后手不动、只按下 / 松开 ⌘ / Ctrl 没有新的 pointermove，预览与提交都得按此刻的修饰键重算
  // （与 startAxesDrag 同一做法）；带着走的内容预览也在 frame 里随修饰键换
  let raw: [number, number] = [0, 0]
  // raw 是按最后一次 pointermove 的 ⇧ 锁向算的；重算时 ⇧ 沿用它，只换 ⌘ / Ctrl（否则松手前先松 ⇧
  // 会让吸附放开被锁的那一轴、提交与最后的预览不一致，Codex #1069）
  let rawShift = false
  let last: [number, number] = [0, 0]
  let started = false
  const box0 = mv.snapBox
  const snapper = box0 ? inFigureSnapper(panel, mv.moving, mv.snapKind, mv.clampedToPanel) : null
  const frame = (ev: { metaKey: boolean; ctrlKey: boolean }) => {
    const mods = { metaKey: ev.metaKey, ctrlKey: ev.ctrlKey, shiftKey: rawShift }
    let [dfx, dfy] = raw
    if (snapper && box0) {
      const [sx, sy] = snapper([box0[0] + dfx, box0[1] + dfy, box0[2], box0[3]], mods, [dfx, dfy])
      dfx += sx
      dfy += sy
      const [rx, ry] = mv.settle ? mv.settle(dfx, dfy) : [dfx, dfy]
      snapper.report([box0[0] + rx, box0[1] + ry, box0[2], box0[3]])
    }
    last = [dfx, dfy]
    mv.preview(dfx, dfy, carriesContents(mods))
  }
  const onKey = (ev: KeyboardEvent) => {
    if (started && (ev.key === 'Meta' || ev.key === 'Control')) frame(ev)
  }
  window.addEventListener('keydown', onKey)
  window.addEventListener('keyup', onKey)

  trackPointer(e, {
    onMove: (ev, dxPx, dyPx) => {
      let [dfx, dfy] = toContent(dxPx, dyPx)
      if (ev.shiftKey) [dfx, dfy] = contentAxisLock(layout, dfx, dfy)
      raw = [dfx, dfy]
      rawShift = ev.shiftKey
      const first = !started
      if (first) finishPress(false)
      started = true
      frame(ev)
      // 首次越过起拖阈值时，整组目标都已按吸附后的同一位移排好。先画这一帧，
      // 后续高频输入仍由原来的 rAF 合帧。松手、取消和撤销共用原来的预览账本。
      if (first) flushPreviewFrame()
    },
    onEnd: (moved, ev, end) => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('keyup', onKey)
      // 吸附与跟随集合都按松手那一下的修饰键定（见 carriesContents）；先重算再 end（end 收掉吸附线 / 反馈）
      if (moved && !end.cancelled) frame(ev)
      finishPress(!moved && !end.cancelled)
      interaction().end()
      if (!moved || end.cancelled) {
        mv.cancel(end.cancelled)
        if (!moved && !end.cancelled) onTap?.()
      } else {
        mv.commit(last[0], last[1], carriesContents(ev))
      }
    },
  })
}

type DeferredIntent = {
  delta: [number, number]
  shift: boolean
  metaKey: boolean
  ctrlKey: boolean
  complete: boolean
}

type DeferredMove = {
  panelId: string
  gid: string
  role: string
  dragProp: string
  identity: string
  expectedKey: string
  documentId: string | null
  loadSeq: number
  canvasId: string
  basis: string
  layout: { width: number; height: number }
  intents: DeferredIntent[]
  committed: boolean
  internal: boolean
  preview: QueuedTranslation
  cleanups: (() => void)[]
}

let deferredMove: DeferredMove | null = null

const deferredBasis = (panel: PanelObject) => JSON.stringify([
  panel.x, panel.y, panel.w, panel.h, panel.crop, panelContentTransform(panel),
])

function deferredContextValid(d: DeferredMove): boolean {
  const ds = useDocumentStore.getState()
  const panel = ds.doc.objects.find((o) => o.id === d.panelId)
  const ui = useUiStore.getState()
  return ds.documentId === d.documentId && ds.loadSeq === d.loadSeq && ds.activeCanvasId === d.canvasId &&
    panel?.type === 'panel' && renderKeyOf(panel) === d.expectedKey &&
    !panel.hidden && !panel.locked && deferredBasis(panel) === d.basis &&
    ui.elementPanelId === d.panelId && ui.selectedGids.length === 1 && ui.selectedGids[0] === d.gid
}

/** DOM 只是位移预览；正式锚点和吸附候选都在对应版本渲染完后重取。 */
function drawDeferredMove(d: DeferredMove) {
  const [dx, dy] = d.intents.reduce<[number, number]>(
    (sum, intent) => [sum[0] + intent.delta[0], sum[1] + intent.delta[1]], [0, 0],
  )
  updateQueuedTranslation(d.preview, [dx, dy])
}

function endDeferredMove(d: DeferredMove, explain = false) {
  if (deferredMove !== d) return
  deferredMove = null
  for (const cleanup of d.cleanups) cleanup()
  cancelQueuedTranslation(d.preview)
  if (explain && d.intents.some((i) => i.complete)) {
    useUiStore.getState().setStatus(msg('status.dragSyncCancelled', undefined, 'workspace'), 'error')
  }
}

/** 在 SVG 挂载、前一预览认领之后执行；每次只用当前权威提交一条手势。 */
export function resumeDeferredInFigureDrag(panelId: string) {
  const d = deferredMove
  if (!d || d.panelId !== panelId || d.internal) return
  const ds = useDocumentStore.getState()
  const panel = ds.doc.objects.find((o) => o.id === d.panelId)
  if (!deferredContextValid(d) || panel?.type !== 'panel') {
    endDeferredMove(d, true)
    return
  }
  const own = useRenderStore.getState().byKey[d.expectedKey]
  if (own?.status === 'error') {
    endDeferredMove(d, true)
    return
  }
  const manifest = displayedExactManifest(panel)
  if (!manifest) return
  const el = manifest.elements.find((entry) => entry.gid === d.gid)
  if (!el || el.role !== d.role || el.drag_prop !== d.dragProp ||
      JSON.stringify(el.identity ?? null) !== d.identity || panel.lockedGids?.includes(d.gid)) {
    endDeferredMove(d, true)
    return
  }
  if (d.committed) {
    // 同一 SVG 字符串可能复用同一个节点；复位那次已被权威接管的预览。
    rebaseQueuedTranslation(d.preview)
    d.committed = false
  }
  const next = d.intents[0]
  if (!next) return endDeferredMove(d)
  if (!next.complete) return drawDeferredMove(d)
  // 这次提交来自渲染回包，不得结束或并入另一个正在进行的用户手势。
  if (ds.txn || hasActiveGesture() || hasActivePointerGesture() || interaction().kind !== 'none') {
    return drawDeferredMove(d)
  }

  // 已挂的临时位移不能成为新预览的 base，否则每次交接都会翻倍。
  prepareQueuedTranslationCommit(d.preview)
  const mv = inFigureMoveOf(panel, manifest, el)
  if (!mv) return endDeferredMove(d, true)
  let [dx, dy] = next.delta
  const mods = { metaKey: next.metaKey, ctrlKey: next.ctrlKey, shiftKey: next.shift }
  if (mv.snapBox) {
    const box = mv.snapBox
    const snapper = inFigureSnapper(panel, mv.moving, mv.snapKind, mv.clampedToPanel)
    if (snapper) {
      const [sx, sy] = snapper([box[0] + dx, box[1] + dy, box[2], box[3]], mods, [dx, dy])
      dx += sx
      dy += sy
    }
  }
  mv.preview(dx, dy, carriesContents(mods))
  flushPreviewFrame()
  interaction().end()
  d.internal = true
  const changed = mv.commit(dx, dy, carriesContents(mods))
  d.intents.shift()
  const current = useDocumentStore.getState().doc.objects.find((o) => o.id === d.panelId)
  if (current?.type === 'panel') d.expectedKey = renderKeyOf(current)
  d.internal = false
  captureQueuedTranslationCommit(d.preview)
  if (changed) {
    d.committed = true
    drawDeferredMove(d)
  } else {
    rebaseQueuedTranslation(d.preview)
    resumeDeferredInFigureDrag(panelId)
  }
}

/** 同步中只接已经精确命中过的同一元素，保存指针位移而不读取旧 manifest。 */
export function startDeferredInFigureDrag(
  e: ReactPointerEvent,
  panel: PanelObject,
  layout: { width: number; height: number },
): boolean {
  const ui = useUiStore.getState()
  const prior = previewSession()
  let d = deferredMove
  const move = prior?.move
  const gid = d?.panelId === panel.id ? d.gid : move?.gid
  const targets = gid ? svgPreviewTargets(findPanelSvg(panel.id), gid, 'transform') : null
  // 这里只识别已选元素的可见目标以暂存意图；正式几何仍等 displayedExactManifest。
  // 分散目标之间的空白不属于该元素，不能用它们的 union bbox 接管未绑定装饰。
  const hit = targets?.nodes.some((node) => {
    const rect = node.getBoundingClientRect()
    return e.clientX >= rect.left && e.clientX <= rect.right &&
      e.clientY >= rect.top && e.clientY <= rect.bottom
  })
  if (!gid || !hit || ui.selectedGids.length !== 1 || ui.selectedGids[0] !== gid) return false
  if (!d) {
    if (!move || !prior?.pendingCommit?.some((p) => p.gid === gid && p.prop === move.dragProp) ||
        prior.awaitKey !== renderKeyOf(panel)) return false
    const ds = useDocumentStore.getState()
    d = {
      panelId: panel.id, gid, role: move.role, dragProp: move.dragProp,
      identity: JSON.stringify(move.identity ?? null), expectedKey: prior.awaitKey,
      documentId: ds.documentId, loadSeq: ds.loadSeq, canvasId: ds.activeCanvasId,
      basis: deferredBasis(panel),
      layout, intents: [], committed: false, internal: false,
      preview: queuedTranslation(panel.id, gid), cleanups: [],
    }
    deferredMove = d
    const mine = d
    const check = () => {
      if (mine.internal || deferredMove !== mine) return
      // 撤销时先收排队预览，再让既有账本还原已提交的上一笔。
      if (!deferredContextValid(mine)) return endDeferredMove(mine, true)
      queueMicrotask(() => resumeDeferredInFigureDrag(mine.panelId))
    }
    d.cleanups.push(useDocumentStore.subscribe(check), useRenderStore.subscribe(check),
      useUiStore.subscribe(check), useInteractionStore.subscribe(check), subscribeGestureCoordinator(check))
  }
  if (d.panelId !== panel.id || d.gid !== gid || d.intents.some((i) => !i.complete)) return false
  e.stopPropagation()
  e.preventDefault()
  const intent: DeferredIntent = { delta: [0, 0], shift: false, metaKey: false, ctrlKey: false, complete: false }
  d.intents.push(intent)
  const mine = d
  const toContent = contentDelta(panel, layout)
  interaction().begin('element')
  trackPointer(e, {
    onMove: (ev, dxPx, dyPx) => {
      if (deferredMove !== mine) return
      let [dx, dy] = toContent(dxPx, dyPx)
      if (ev.shiftKey) [dx, dy] = contentAxisLock(layout, dx, dy)
      intent.delta = [dx, dy]
      intent.shift = ev.shiftKey
      intent.metaKey = ev.metaKey
      intent.ctrlKey = ev.ctrlKey
      drawDeferredMove(mine)
    },
    onEnd: (moved, ev, end) => {
      interaction().end()
      if (deferredMove !== mine) return
      if (!moved || end.cancelled) {
        mine.intents = mine.intents.filter((i) => i !== intent)
        drawDeferredMove(mine)
        flushQueuedTranslation(mine.preview)
        if (!mine.intents.length && !mine.committed) endDeferredMove(mine)
        return
      }
      intent.metaKey = ev.metaKey
      intent.ctrlKey = ev.ctrlKey
      intent.complete = true
      flushQueuedTranslation(mine.preview)
      resumeDeferredInFigureDrag(mine.panelId)
    },
  })
  return true
}

/** N5 第 4 步：/2 面板的拖动基准。
 *
 * override 里存的是源坐标 S；手势位移（dfx/dfy、方向键步长）在显示帧 F 的
 * 分数空间。起手锚点若来自 override，先经唯一适配器换到 F，再叠加位移——
 * 写入侧 `setOverride/setOverrides` 会把它换回 S 一次。缺精确配对帧时保持
 * 原值：提交侧会拒绝写入（零正文 + 可见提示），不会把 F 分数落进 S。
 */
function frameBaseline(panel: PanelObject, value: [number, number]): [number, number] {
  const authority = panel.chartFrame === undefined ? undefined : exactFrameAuthority(panel)
  return authority === undefined ? value : sourceFrameValue(value, authority, authority.inputIdentity)
}

/** 可拖的图内文字 / 图例 / 形状：挪锚点（`drag_prop`，pos_frac / loc_frac …） */
export function elementMove(panel: PanelObject, element: ManifestElement): InFigureMove | null {
  if (!element.anchor || !element.drag_prop) return null
  const dragProp = element.drag_prop
  // 基准走 anchorOf：它优先取文档里已写下的 override（见那边的说明）。
  // /2 面板的 override 锚点在 S 空间，先换到 F 再加手势位移。
  const stored = anchorOf(panel, element) ?? element.anchor
  const anchor = effectiveOverride(panel.overrides, element.gid, dragProp) !== undefined
    ? frameBaseline(panel, stored)
    : stored
  // 形状带着装在里面的字 / 形状 / 箭头端点一起走（`patchContents`）——读的是几何，
  // 只认权威那一份 manifest
  const manifest =
    element.role === 'patch' ? exactPanelManifest(useRenderStore.getState(), panel) : null
  const carried = manifest ? patchContents(panel, manifest, [element.gid]) : []

  beginElementPreview(panel)
  markPreviewMove({ gid: element.gid, role: element.role, dragProp, identity: element.identity })
  noteDragBegin(
    'element.drag.begin',
    panel,
    element.gid,
    dragProp,
    hasOverride(panel, element.gid, dragProp),
  )
  const noteCancel = (cancelled: boolean) =>
    recordDiagnosticEvent({
      type: 'element.drag.cancel',
      panel: panelHash(panel.id),
      gid: element.gid,
      cancelled,
    })

  return {
    // 吸附：被拖的框 = 起手时的墨迹框；图例的条目是它的后代、形状装着的内容跟着它走，都不出线
    snapBox: elementBoxOf(panel, element),
    snapKind: snapKindOf(element),
    moving: underAny([element.gid, ...carried.map((c) => c.gid)]),
    carryPreview: carried,
    preview: (dfx, dfy, carry) => {
      previewTransform(element.gid, dfx, dfy)
      if (carried.length) previewCarried(carried, dfx, dfy, carry)
      interaction().setGidDrag({ gid: element.gid, dfx, dfy })
    },
    commit: (dfx, dfy, carry) => {
      const own = { gid: element.gid, prop: dragProp, value: [anchor[0] + dfx, anchor[1] + dfy] }
      // 拖出去又拖回原处：终点没有可表示的位移 = 与点一下同样处理（GEO-07）。写一条
      // 等于原锚点的 pos_frac 会把标题 / 轴标签钉出 matplotlib 的自动布局
      if (sameAfterRound4(own.value, anchor)) {
        cancelElementPreview()
        noteCancel(false)
        return false
      }
      const followers = carry ? carried.map((c) => c.shift(dfx, dfy)) : []
      // 带着内容走时一次 setOverrides = 一条撤销 = 一次权威渲染
      const written = followers.length
        ? setOverrides(panel.id, hist('moveElement', { label: element.label }), [own, ...followers], true)
        : setOverride(panel.id, element.gid, dragProp, own.value, true)
      // /2 面板缺精确配对帧：写入侧拒绝（零正文 + 提示），预览平面回弹
      if (!written) {
        cancelElementPreview()
        noteCancel(false)
        return false
      }
      commitElementPreview(panel.id)
      noteDragCommit('element.drag.commit', panel.id, element.gid, dragProp, 1 + followers.length)
      return true
    },
    cancel: (cancelled) => {
      cancelElementPreview()
      noteCancel(cancelled)
    },
  }
}

export function startElementDrag(
  e: ReactPointerEvent,
  panel: PanelObject,
  element: ManifestElement,
  layout: { width: number; height: number },
) {
  const mv = elementMove(panel, element)
  if (mv) trackInFigureMove(e, panel, layout, mv)
}

/**
 * 可逐段编辑的线（manifest `line_points`）整条平移：所有顶点同走一个位移，写 points_frac。
 * 与拖一段 / 一个点写同一条 override（全部顶点），一条线只会有这一条位置 override。
 */
export function lineMove(panel: PanelObject, element: ManifestElement): InFigureMove | null {
  const pts = linePointsOf(panel, element)
  if (!pts) return null
  beginElementPreview(panel)
  const at = (dfx: number, dfy: number) => pts.flatMap((p) => [p[0] + dfx, p[1] + dfy])
  return {
    // 线不是块，不参与吸附（与独立箭头同一取舍）
    snapBox: null,
    moving: underAny([element.gid]),
    carryPreview: [],
    preview: (dfx, dfy) => {
      previewTransform(element.gid, dfx, dfy)
      interaction().setGidDrag({ gid: element.gid, dfx, dfy })
    },
    commit: (dfx, dfy) => {
      const v = at(dfx, dfy)
      if (sameAfterRound4(v, pts.flat())) {
        cancelElementPreview()
        return false
      }
      if (!setOverride(panel.id, element.gid, 'points_frac', v.map(round4), true)) {
        cancelElementPreview()
        return false
      }
      commitElementPreview(panel.id)
      return true
    },
    cancel: () => cancelElementPreview(),
  }
}

/**
 * 指针落点（figure 分数）离哪一段最近：按内容像素量（x、y 分别乘图宽图高），斜段与短段都公平。
 * 返回段号 i（顶点 i → i+1）。
 */
export function nearestLineSegment(
  pts: [number, number][],
  fx: number,
  fy: number,
  layout: { width: number; height: number },
): number {
  const W = layout.width
  const H = layout.height
  let best = 0
  let bestD = Infinity
  for (let i = 0; i + 1 < pts.length; i++) {
    const ax = pts[i][0] * W
    const ay = pts[i][1] * H
    const bx = pts[i + 1][0] * W
    const by = pts[i + 1][1] * H
    const px = fx * W
    const py = fy * H
    const dx = bx - ax
    const dy = by - ay
    const len2 = dx * dx + dy * dy
    const t = len2 > 0 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2)) : 0
    const d = Math.hypot(px - (ax + t * dx), py - (ay + t * dy))
    if (d < bestD) {
      bestD = d
      best = i
    }
  }
  return best
}

/**
 * 双击引线的一段 = 在双击处加一个拐点（用户 2026-11-19「做一下加拐点」）。
 * 点投影到那一段上再插进去：画面先不变，接着拖这个新拐点就能折出新的弯。到上限（64）不加。
 * 回 true = 写了一条 override（一条撤销）。
 */
export function insertLineBend(
  panel: PanelObject,
  element: ManifestElement,
  fx: number,
  fy: number,
  layout: { width: number; height: number },
): boolean {
  const pts = linePointsOf(panel, element)
  if (!pts || pts.length >= LINE_POINTS_MAX) return false
  const i = nearestLineSegment(pts, fx, fy, layout)
  const [a, b] = [pts[i], pts[i + 1]]
  const W = layout.width
  const H = layout.height
  const dx = (b[0] - a[0]) * W
  const dy = (b[1] - a[1]) * H
  const len2 = dx * dx + dy * dy
  const t =
    len2 > 0 ? Math.max(0, Math.min(1, ((fx - a[0]) * W * dx + (fy - a[1]) * H * dy) / len2)) : 0.5
  const at: [number, number] = [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]
  const next = [...pts.slice(0, i + 1), at, ...pts.slice(i + 1)]
  return setOverride(panel.id, element.gid, 'points_frac', next.flat().map(round4), true)
}

/** 双击引线的一个拐点 = 删掉它（至少留两个点）。回 true = 写了一条 override。 */
export function removeLineBend(panel: PanelObject, element: ManifestElement, index: number): boolean {
  const pts = linePointsOf(panel, element)
  if (!pts || pts.length <= 2 || index < 0 || index >= pts.length) return false
  const next = pts.filter((_, k) => k !== index)
  return setOverride(panel.id, element.gid, 'points_frac', next.flat().map(round4), true)
}

/**
 * 拖引线的一段或一个顶点（用户 2026-11-19：「拖动某一段，当成自由线段一样拖」）。
 *
 * 拖一段 = 那一段两个端点同走一个位移，相邻的段跟着伸缩、整条线不断开；拖一个顶点 = 只动它。
 * shift 锁水平 / 垂直（按起手以来哪个方向走得多）——直角引线拖竖段左右挪、横段上下挪，
 * 相邻段仍然横平竖直。形状变了，平移 SVG 会骗人：预览是覆盖层的虚线折线（linePreview），
 * 松手写 points_frac（全部顶点）。拖回原处不写（GEO-07）。
 */
export function startLineEdit(
  e: ReactPointerEvent,
  panel: PanelObject,
  element: ManifestElement,
  layout: { width: number; height: number },
  pick: { kind: 'segment' | 'vertex'; index: number },
) {
  const pts = linePointsOf(panel, element)
  if (!pts) return
  const moving =
    pick.kind === 'segment' ? [pick.index, pick.index + 1] : [pick.index]
  if (moving.some((i) => i < 0 || i >= pts.length)) return
  e.stopPropagation()

  interaction().begin('element')
  beginElementPreview(panel)
  const toContent = contentDelta(panel, layout)
  const W = layout.width
  const H = layout.height

  const compute = (dfx: number, dfy: number, shift: boolean): [number, number][] => {
    let ox = dfx
    let oy = dfy
    if (shift) {
      if (Math.abs(dfx * W) >= Math.abs(dfy * H)) oy = 0
      else ox = 0
    }
    return pts.map((p, i) => (moving.includes(i) ? [p[0] + ox, p[1] + oy] : [p[0], p[1]]))
  }

  let last: [number, number][] | null = null
  trackPointer(e, {
    onMove: (ev, dxPx, dyPx) => {
      const [dfx, dfy] = toContent(dxPx, dyPx)
      last = compute(dfx, dfy, ev.shiftKey)
      interaction().setLinePreview({ gid: element.gid, pts: last })
    },
    onEnd: (moved, _ev, end) => {
      interaction().end()
      if (!moved || !last || end.cancelled || sameAfterRound4(last.flat(), pts.flat())) {
        cancelElementPreview()
        return
      }
      if (!setOverride(panel.id, element.gid, 'points_frac', last.flat().map(round4), true)) {
        cancelElementPreview()
        return
      }
      commitElementPreview(panel.id)
    },
  })
}

/** 图内独立箭头（FancyArrowPatch）的整体平移：两个端点同走一个位移，写 endpoints_frac */
export function arrowMove(panel: PanelObject, element: ManifestElement): InFigureMove | null {
  const storedPts = arrowEndpointsOf(panel, element)
  if (!storedPts) return null
  // /2 面板的 override 端点在 S 空间；先换到 F 再加手势位移
  const pts = effectiveOverride(panel.overrides, element.gid, 'endpoints_frac') !== undefined
    ? [frameBaseline(panel, storedPts[0]), frameBaseline(panel, storedPts[1])]
    : storedPts
  beginElementPreview(panel)
  const at = (dfx: number, dfy: number) => [
    pts[0][0] + dfx,
    pts[0][1] + dfy,
    pts[1][0] + dfx,
    pts[1][1] + dfy,
  ]
  return {
    // 箭头是线不是块，不参与吸附（与拖端点同一取舍）
    snapBox: null,
    moving: underAny([element.gid]),
    carryPreview: [],
    preview: (dfx, dfy) => {
      previewTransform(element.gid, dfx, dfy)
      interaction().setGidDrag({ gid: element.gid, dfx, dfy })
    },
    commit: (dfx, dfy) => {
      const v = at(dfx, dfy)
      // 终点净位移为零（拖回原处）同样不写（GEO-07）
      if (sameAfterRound4(v, [...pts[0], ...pts[1]])) {
        cancelElementPreview()
        return false
      }
      if (!setOverride(panel.id, element.gid, 'endpoints_frac', v.map(round4), true)) {
        cancelElementPreview()
        return false
      }
      commitElementPreview(panel.id)
      return true
    },
    cancel: () => cancelElementPreview(),
  }
}

/**
 * 拖动图内独立箭头（FancyArrowPatch）：整体平移或拖单个端点。
 * 整体平移走 `arrowMove`（顺带平移 SVG <g> 做乐观预览）；单端拖动改变形状，SVG 预览
 * 会骗人，改在覆盖层画一条虚线（OverlaySvg 读 arrowPreview），松手写 endpoints_frac。
 *
 * shift（Illustrator 语义，与画布箭头同一套档位）：整体拖动锁水平 / 垂直 / 45°，
 * 拖单端点相对固定端锁 15° 角。端点是 figure 分数坐标（x/y 分别除以图宽图高），
 * 角度必须换算到内容像素系再算，锁出来的才是视觉角度。
 */
export function startArrowDrag(
  e: ReactPointerEvent,
  panel: PanelObject,
  element: ManifestElement,
  layout: { width: number; height: number },
  which: 'both' | 'start' | 'end',
) {
  if (which === 'both') {
    const mv = arrowMove(panel, element)
    if (mv) trackInFigureMove(e, panel, layout, mv)
    return
  }
  const pts = arrowEndpointsOf(panel, element)
  if (!pts) return
  e.stopPropagation()

  interaction().begin('element')
  beginElementPreview(panel)
  const toContent = contentDelta(panel, layout)
  const W = layout.width
  const H = layout.height

  const compute = (dfx: number, dfy: number, shift: boolean) => {
    const fixed = pts[which === 'start' ? 1 : 0] as [number, number]
    const moving = pts[which === 'start' ? 0 : 1]
    let mx = moving[0] + dfx
    let my = moving[1] + dfy
    if (shift) {
      // 15° 锁角（与画布箭头端点拖拽同一档），在内容像素系里取角
      const dx = (mx - fixed[0]) * W
      const dy = (my - fixed[1]) * H
      const len = Math.hypot(dx, dy)
      const ang = Math.round(Math.atan2(dy, dx) / (Math.PI / 12)) * (Math.PI / 12)
      mx = fixed[0] + (Math.cos(ang) * len) / W
      my = fixed[1] + (Math.sin(ang) * len) / H
    }
    const moved: [number, number] = [mx, my]
    return which === 'start' ? { a: moved, b: fixed } : { a: fixed, b: moved }
  }

  // 松手写 onMove 最后一次的结果：shift 锁角只作用于 onMove，重读松手坐标会
  // 让落点与预览差一口气（与 startDraw 读 draft 同一取舍）
  let last: ReturnType<typeof compute> | null = null

  trackPointer(e, {
    onMove: (ev, dxPx, dyPx) => {
      const [dfx, dfy] = toContent(dxPx, dyPx)
      const r = compute(dfx, dfy, ev.shiftKey)
      last = r
      // 单端拖动改的是形状，平移 SVG 会骗人：预览交给覆盖层的虚线
      interaction().setArrowPreview({ gid: element.gid, a: r.a, b: r.b })
    },
    onEnd: (moved, _ev, end) => {
      interaction().end()
      // 终点净位移为零（拖回原处）同样不写（GEO-07）
      if (
        !moved ||
        !last ||
        end.cancelled ||
        sameAfterRound4([...last.a, ...last.b], [...pts[0], ...pts[1]])
      ) {
        cancelElementPreview()
        return
      }
      if (
        !setOverride(
          panel.id,
          element.gid,
          'endpoints_frac',
          [last.a[0], last.a[1], last.b[0], last.b[1]].map(round4),
          true,
        )
      ) {
        cancelElementPreview()
        return
      }
      commitElementPreview(panel.id)
    },
  })
}

/**
 * 屏幕像素位移 → 面板内容的分数位移。
 * layout 是世界像素（未旋转的内容尺寸），换算到屏幕要乘 zoom；
 * 面板带 90° 步进旋转时先把位移反向旋转回内容坐标系。
 */
function contentDelta(panel: PanelObject, layout: { width: number; height: number }) {
  // 屏幕位移折回内容坐标：画布画这张图的变换（先翻转再旋转）的逆——翻转面板上往右拖，元素在画面上也往右走
  const tf = panelContentTransform(panel)
  const toFrac = (dxPx: number, dyPx: number, zoom: number): [number, number] => {
    const [dx, dy] = pageToContentVec(tf, dxPx, dyPx)
    return [dx / (layout.width * zoom), dy / (layout.height * zoom)]
  }
  // 拖动途中视图倍率变了（⌘= / ⌘− / 捏合）：**以倍率变化那一刻为新基准**。
  // 传进来的是「从按下起累计的屏幕位移」，一直按此刻的倍率整段换算的话，倍率一变，
  // 之前走过的那段屏幕位移就被按新倍率重算一遍——下一次 move 元素凭空跳 Δ×(k−1)
  // （QA STATE-07-B1）。改成：变化前走过的那段按**当时的**倍率折成内容位移存起来，
  // 之后只把新增的屏幕位移按新倍率换算。元素在倍率变化时随画布一起缩放（内容位置
  // 不变），此后逐帧跟着指针的增量走，不跳位；抓取点相对指针的偏移随缩放变化，
  // 这是「重建基准」的定义本身，不是缺陷。
  let zoom0 = useViewportStore.getState().zoom
  let base: [number, number] = [0, 0] // 倍率变化之前已走过的内容位移
  let origin: [number, number] = [0, 0] // 上一次倍率变化时的累计屏幕位移
  let lastPx: [number, number] = [0, 0]
  return (dxPx: number, dyPx: number): [number, number] => {
    const { zoom } = useViewportStore.getState()
    if (zoom !== zoom0) {
      // 在倍率变化前看到的最后一个指针位置处结账：那之后的位移都发生在新倍率下
      const [bx, by] = toFrac(lastPx[0] - origin[0], lastPx[1] - origin[1], zoom0)
      base = [base[0] + bx, base[1] + by]
      origin = lastPx
      zoom0 = zoom
    }
    lastPx = [dxPx, dyPx]
    const [cx, cy] = toFrac(dxPx - origin[0], dyPx - origin[1], zoom)
    return [base[0] + cx, base[1] + cy]
  }
}

/**
 * 图内手势在本图候选之外再加的线（ADR 0128 §二，手势起手算一次、整个手势同一份数组）：
 * - 别的图里的同类元素——只在排版模式（快速编辑里别的图让开了）、且被拖的是单个元素（`selfKind`）；
 * - 页面参考线——「吸附到参考线」开着时（快速编辑里参考线照样画在画布上，所以照吸）。
 */
function crossAndGuideLines(
  panel: PanelObject,
  selfKind: SnapKind | undefined,
  clampToPanel: boolean,
): SnapLineCandidates {
  const xs: SnapLine[] = []
  const ys: SnapLine[] = []
  if (selfKind && useWorkspaceStore.getState().mode !== 'fast_edit') {
    const rs = useRenderStore.getState()
    const cross = crossFigureSnapCandidates(
      doc().objects,
      (o) => exactPanelManifest(rs, o),
      panel.id,
      currentVisibleRectMm(),
    )
    xs.push(...cross.xs)
    ys.push(...cross.ys)
  }
  if (snapPrefs()?.guides) {
    for (const g of doc().guides)
      (g.axis === 'x' ? xs : ys).push({ v: g.pos, kind: 'guide', edge: null })
  }
  // 只有会被钳在面板里的路径（子图 / 色条的平移与缩放手柄）才过滤：范围外的线它们够不着，吸附线与反馈不能指向它。
  // 图例 / 标题 / 文字提交的是未钳位的锚点，够得着图外的参考线与相邻图的元素（Codex #1036），由调用方显式传，不按 kind 猜
  if (!clampToPanel) return { xs, ys }
  // 按面板**可见**范围（裁剪后的 x/y/w/h）过滤：整图矩形含被裁掉的部分，线落在裁掉区域里同样够不着
  const within = (v: number, lo: number, size: number) => v >= lo - 1e-6 && v <= lo + size + 1e-6
  return {
    xs: xs.filter((l) => within(l.v, panel.x, panel.w)),
    ys: ys.filter((l) => within(l.v, panel.y, panel.h)),
  }
}

/**
 * 图内子图缩放手柄的吸附（ADR 0128 §二）：正在动的那条边（角柄两条）吸本图其他子图的同一条边、
 * 整图四边、别的图子图的同一条边与参考线，不动的边不吸。复用图内拖动的容差、吸住后保持
 * （两个方向各一份 hold）与 ⌘ / Ctrl 临时不吸。返回要**额外加上**的内容分数位移（y 向下）；
 * 吸附总开关 / 「吸附到对象」关、旋转 / 翻转、几何权威不在时返回 null。
 */
function axesResizeSnapper(panel: PanelObject, element: ManifestElement, dir: ResizeDir) {
  const prefs = snapPrefs()
  if (!prefs?.objects) return null
  const manifest = exactPanelManifest(useRenderStore.getState(), panel)
  if (!manifest) return null
  const own = inFigureSnapCandidates(panel, manifest, underAny([element.gid]))
  if (!own) return null
  const selfKind = snapKindOf(element)
  const extra = crossAndGuideLines(panel, selfKind, true)
  const cands: SnapLineCandidates = { xs: [...own.xs, ...extra.xs], ys: [...own.ys, ...extra.ys] }
  const crossPair = crossFigurePair(selfKind, panel.id, cands.xs)
  const pair = (selfEdge: SnapEdge, line: SnapLine) => {
    if (line.kind === 'guide') return true
    if (line.panelId === panel.id) {
      // 本图：整图的四边（不要中线），其他子图 / 色条只配同一条边
      if (line.kind === 'figure') return line.edge !== 1
      return (line.kind === 'axes' || line.kind === 'colorbar') && line.edge === selfEdge
    }
    return crossPair(selfEdge, line)
  }
  const full = panelFullRect(panel)
  const holdX = createSnapHold()
  const holdY = createSnapHold()
  // 本帧吸上的线；反馈要等调用方算出钳位后的最终框才能发（`report`）
  let pending: { guideXs: number[]; guideYs: number[]; x?: SnapPick; y?: SnapPick } | null = null
  const snapper = (
    pos: Rect4,
    ev: { metaKey: boolean; ctrlKey: boolean },
  ): [number, number] => {
    pending = null
    if (ev.metaKey || ev.ctrlKey) {
      holdX.x = holdY.y = null
      interaction().setSnap([], [])
      return [0, 0]
    }
    const tol = snapTolMm(getTransform())
    const guideXs: number[] = []
    const guideYs: number[] = []
    let sx = 0
    let sy = 0
    let lineX: SnapPick | undefined
    let lineY: SnapPick | undefined
    if (dir.includes('e') || dir.includes('w')) {
      const e: SnapEdge = dir.includes('e') ? 2 : 0
      const f = e === 2 ? pos[0] + pos[2] : pos[0]
      const r = snapMoveNearest(
        { x: full.x + f * full.w, y: 0, w: 0, h: 0 },
        { xs: cands.xs, ys: [] },
        tol,
        { pair: (se, l) => se === e && pair(e, l), hold: holdX },
      )
      sx = r.dx / full.w
      guideXs.push(...r.guideXs)
      lineX = r.x ?? undefined
    }
    if (dir.includes('n') || dir.includes('s')) {
      // position 是左下角原点：上沿 = y + h，下沿 = y；换成页面（top-origin）
      const e: SnapEdge = dir.includes('n') ? 0 : 2
      const f = e === 0 ? 1 - (pos[1] + pos[3]) : 1 - pos[1]
      const r = snapMoveNearest(
        { x: 0, y: full.y + f * full.h, w: 0, h: 0 },
        { xs: [], ys: cands.ys },
        tol,
        { pair: (se, l) => se === e && pair(e, l), hold: holdY },
      )
      sy = r.dy / full.h
      guideYs.push(...r.guideYs)
      lineY = r.y ?? undefined
    }
    pending = { guideXs, guideYs, x: lineX, y: lineY }
    return [sx, sy]
  }
  /** 发吸附线与反馈：`rect` = 调用方钳位后的最终子图框（position，左下角原点） */
  snapper.report = (rect: Rect4) => {
    if (!pending) return
    const self = fracBoxToMm(panel, flipY(rect))
    const fb: SnapFeedback[] = []
    let { guideXs, guideYs } = pending
    // 被钳位够不着的轴：吸附线与反馈都不发
    if (pending.x) {
      if (reached(self, 'x', pending.x.selfEdge, pending.x.line.v)) fb.push(feedbackFor('x', pending.x.line, self, panel.id))
      else guideXs = []
    }
    if (pending.y) {
      if (reached(self, 'y', pending.y.selfEdge, pending.y.line.v)) fb.push(feedbackFor('y', pending.y.line, self, panel.id))
      else guideYs = []
    }
    interaction().setSnap(guideXs, guideYs, fb)
  }
  return snapper
}

/**
 * 图内拖动的吸附（2026-09-25 用户反馈：拖「Vacuum」吸不到「Superconductor」、轴标题
 * 也不吸）。起手时量一次候选线（别的元素的三线 + 整图四边与中线，见
 * `inFigureSnapCandidates`），每帧把被拖的框换算到页面 mm，与画布对象的吸附同一把
 * 容差、同一套参考线。返回的是要**额外加上**的分数位移。
 *
 * 吸附总开关或「吸附到对象」关掉、面板旋转 / 翻转、几何权威不在时返回 null——
 * 与画布层一样，按住 ⌘ / Ctrl 临时不吸。shift 锁成水平 / 垂直时只在仍在走的那个轴上吸；
 * 锁成 45° 时修正沿锁定方向投影——否则一吸就把锁拆了。
 */
function inFigureSnapper(
  panel: PanelObject,
  moving: (gid: string) => boolean,
  selfKind?: SnapKind,
  clampToPanel = false,
) {
  const prefs = snapPrefs()
  if (!prefs?.objects) return null
  const manifest = exactPanelManifest(useRenderStore.getState(), panel)
  if (!manifest) return null
  const own = inFigureSnapCandidates(panel, manifest, moving)
  if (!own) return null
  const extra = crossAndGuideLines(panel, selfKind, clampToPanel)
  const cands: SnapLineCandidates = { xs: [...own.xs, ...extra.xs], ys: [...own.ys, ...extra.ys] }
  // 配对过滤只在有跨图候选时才需要；多选整组（selfKind 缺省）没有跨图线，本图线全收
  const pair = selfKind ? crossFigurePair(selfKind, panel.id, cands.xs) : undefined
  const full = panelFullRect(panel)
  // 吸住后保持（ADR 0128 §一）：一次手势一份，手势结束随闭包丢弃
  const hold = createSnapHold()
  // 本帧吸上的线；反馈要等调用方算出钳位后的最终框才能发（`report`，与子图缩放手柄同一做法）
  let pending: { guideXs: number[]; guideYs: number[]; x?: SnapPick; y?: SnapPick } | null = null
  const snapper = (
    box: Rect4,
    ev: { metaKey: boolean; ctrlKey: boolean; shiftKey: boolean },
    locked: [number, number],
  ): [number, number] => {
    pending = null
    if (ev.metaKey || ev.ctrlKey) {
      hold.x = hold.y = null
      interaction().setSnap([], [])
      return [0, 0]
    }
    const snap = perfSpan('snap.compute', () =>
      snapMoveNearest(fracBoxToMm(panel, box), cands, snapTolMm(getTransform()), { hold, pair }),
    )
    const report = (
      guideXs: number[],
      guideYs: number[],
      useX: boolean,
      useY: boolean,
      out: [number, number],
    ) => {
      pending = { guideXs, guideYs, x: useX ? (snap.x ?? undefined) : undefined, y: useY ? (snap.y ?? undefined) : undefined }
      return out
    }
    const sx = snap.dx / full.w
    const sy = snap.dy / full.h
    if (ev.shiftKey && locked[0] !== 0 && locked[1] !== 0) {
      // 斜向（45°）锁定：修正只能沿锁定方向走，否则只吸一个轴就把 45° 拆了（#575 评审）。
      // 两个轴各自要走多少个「锁定方向的单位」，取走得少的那一条，另一轴按同一比例跟着动
      const kx = snap.guideXs.length ? sx / locked[0] : null
      const ky = snap.guideYs.length ? sy / locked[1] : null
      const useX = kx != null && (ky == null || Math.abs(kx) <= Math.abs(ky))
      const k = useX ? kx : ky
      // 没被采用的轴不算吸着，别让它悄悄留在 hold 里
      if (k == null || !useX) hold.x = null
      if (k == null || useX) hold.y = null
      if (k == null) {
        interaction().setSnap([], [])
        return [0, 0]
      }
      return report(useX ? snap.guideXs : [], useX ? [] : snap.guideYs, useX, !useX, [
        k * locked[0],
        k * locked[1],
      ])
    }
    const freeX = !ev.shiftKey || locked[0] !== 0
    const freeY = !ev.shiftKey || locked[1] !== 0
    if (!freeX) hold.x = null
    if (!freeY) hold.y = null
    return report(freeX ? snap.guideXs : [], freeY ? snap.guideYs : [], freeX, freeY, [
      freeX ? sx : 0,
      freeY ? sy : 0,
    ])
  }
  /** 发吸附线与反馈：`finalBox` = 调用方钳位后实际落下的框（内容分数、top-origin） */
  snapper.report = (finalBox: Rect4) => {
    if (!pending) return
    const self = fracBoxToMm(panel, finalBox)
    const fb: SnapFeedback[] = []
    let { guideXs, guideYs } = pending
    // 被钳位够不着的轴：吸附线与反馈都不发
    if (pending.x) {
      if (reached(self, 'x', pending.x.selfEdge, pending.x.line.v)) fb.push(feedbackFor('x', pending.x.line, self, panel.id))
      else guideXs = []
    }
    if (pending.y) {
      if (reached(self, 'y', pending.y.selfEdge, pending.y.line.v)) fb.push(feedbackFor('y', pending.y.line, self, panel.id))
      else guideYs = []
    }
    interaction().setSnap(guideXs, guideYs, fb)
  }
  return snapper
}

/**
 * 吸附是否真的落在了最终框上：框的 `edge`（0/1/2 = 左中右 / 上中下）沿 `axis` 的位置与线重合。
 * 元素被钳在图内时位移已被钳位，够不着的线不能再画吸附线 / 反馈（Codex #1036）。
 */
function reached(self: Rect, axis: 'x' | 'y', edge: SnapEdge, v: number): boolean {
  const at = axis === 'x' ? self.x + (self.w * edge) / 2 : self.y + (self.h * edge) / 2
  return Math.abs(at - v) <= 1e-6
}

/** `gid` 是 roots 之一或其后代 */
const underAny = (roots: readonly string[]) => (gid: string) =>
  roots.some((r) => gid === r || gid.startsWith(`${r}.`))

/* -------------------------------------------------------------------------- */
/*  axes 拖动 / 缩放子图占比                                                   */
/* -------------------------------------------------------------------------- */

/**
 * 整个子图的平移，改的是 matplotlib 的 axes position（figure 占比）。顺带平移 SVG 里的
 * <g> 做预览，并带上随行元素（被手动摆过的标签、色条轴、孪生轴，见 `axesCompanions`）
 * ——设置里可关。贴到画布边上钳住；随行元素照着钳位后的净位移走，不照原始位移。
 *
 * element 必须已经过 geomTarget 解析：点位图时传进来的是它的宿主子图。
 */
export function axesMove(panel: PanelObject, element: ManifestElement): InFigureMove | null {
  const start = positionOf(panel, element)
  if (!start) return null
  // 随行元素的落点由 manifest 的 follow_gids 与 override 共同决定 —— 几何写操作，
  // 只认权威那一份
  const manifest = exactPanelManifest(useRenderStore.getState(), panel)
  const companions =
    manifest && useUiStore.getState().dragAxesWithCompanions
      ? axesCompanions(panel, manifest, element.gid)
      : []
  beginElementPreview(panel)
  // 基准是 positionOf(panel, element)——它优先取文档里已写下的 position override
  noteDragBegin(
    'axes.drag.begin',
    panel,
    element.gid,
    'position',
    hasOverride(panel, element.gid, 'position'),
  )
  const [x0, y0, w, h] = start
  // 屏幕向下 = bottom-origin 的 y 变小
  const rectAt = (dfx: number, dfy: number): Rect4 => [
    clamp(x0 + dfx, 0, 1 - w),
    clamp(y0 - dfy, 0, 1 - h),
    w,
    h,
  ]
  /**
   * 落在子图上的**净位移**（内容分数、y 向下）。
   * 取钳位后的结果反推，而不是用光标的原始位移：贴到画布边上时子图停了，
   * 随行元素要是照着原始位移继续走，一组东西就被拆散了。
   */
  const netDelta = (rect: Rect4): [number, number] => [rect[0] - x0, y0 - rect[1]]

  return {
    snapBox: flipY(start),
    snapKind: snapKindOf(element),
    settle: (dfx, dfy) => netDelta(rectAt(dfx, dfy)),
    clampedToPanel: true,
    // 随行元素一起动，不出线
    moving: underAny([element.gid, ...(element.follow_gids ?? []), ...companions.map((c) => c.gid)]),
    carryPreview: [],
    preview: (dfx, dfy) => {
      const rect = rectAt(dfx, dfy)
      interaction().setElementPreview({ boxes: { [element.gid]: flipY(rect) } })
      const [ndx, ndy] = netDelta(rect)
      previewTransform(element.gid, ndx, ndy)
      // 后代不单独平移：它们嵌在宿主的 <g> 里，已经跟着动了
      for (const c of companions) {
        if (c.previewsSeparately) previewTransform(c.gid, ndx, ndy)
      }
    },
    commit: (dfx, dfy) => {
      const rect = rectAt(dfx, dfy)
      // 终点净位移为零（拖回原处 / 贴边钳回原位）同样不写（GEO-07）
      if (sameAfterRound4(rect, start)) {
        cancelElementPreview()
        return false
      }
      const patches = [
        { gid: element.gid, prop: 'position', value: rect.map(round4) },
        ...companions.map((c) => c.shift(...netDelta(rect))),
      ]
      // 一次 setOverrides = 一条撤销 = 一次权威渲染
      const written = patches.length > 1
        ? setOverrides(panel.id, hist('moveElement', { label: element.label }), patches, true)
        : setOverride(panel.id, element.gid, 'position', rect.map(round4), true)
      if (!written) {
        cancelElementPreview()
        return false
      }
      commitElementPreview(panel.id)
      noteDragCommit('axes.drag.commit', panel.id, element.gid, 'position', patches.length)
      return true
    },
    cancel: () => cancelElementPreview(),
  }
}

/**
 * 拖动整个子图（`axesMove`）或它的八个手柄（缩放子图占比）。
 * 缩放不做 SVG 预览——matplotlib 重排后刻度和字号并不会跟着线性缩放，假预览会骗人，
 * 只给一个覆盖层线框；也不带随行元素：它们该缩到哪里没有可信答案，matplotlib
 * 自己重排出来的才算数。
 *
 * element 必须已经过 geomTarget 解析：点位图时传进来的是它的宿主子图。
 */
export function startAxesDrag(
  e: ReactPointerEvent,
  panel: PanelObject,
  element: ManifestElement,
  layout: { width: number; height: number },
  mode: 'move' | ResizeDir,
) {
  if (mode === 'move') {
    const mv = axesMove(panel, element)
    if (mv) trackInFigureMove(e, panel, layout, mv)
    return
  }
  const start = positionOf(panel, element)
  if (!start) return
  e.stopPropagation()

  // Colour scales are often narrower than 5% of the page. Dragging their
  // edge inward must never enlarge the strip, including an already thin one.
  const MIN = element.is_colorbar ? Math.min(0.001, start[2], start[3]) : 0.05
  interaction().begin('element')
  beginElementPreview(panel)
  noteDragBegin(
    'resize.begin',
    panel,
    element.gid,
    'position',
    hasOverride(panel, element.gid, 'position'),
  )
  const toContent = contentDelta(panel, layout)

  const snapper = axesResizeSnapper(panel, element, mode)

  // 锁比例的子图（imshow / equal）：宽高同比缩放，否则重渲时 apply_aspect 把框缩回原比例、
  // 线框与吸附都对不上结果（见 `lockedAxesResize`）
  const locked = axesAspectLocked(element)
  const full = panelFullRect(panel)

  const compute = (dfx: number, dfy: number, by?: 'x' | 'y'): Rect4 => {
    if (locked) return lockedAxesResize(start, mode, dfx, dfy, MIN, by)
    let [x, y, w, h] = start
    if (mode.includes('e')) w = clamp(w + dfx, MIN, 1 - x)
    else if (mode.includes('w')) {
      const nx = clamp(x + dfx, 0, x + w - MIN)
      w = x + w - nx
      x = nx
    }
    if (mode.includes('s')) {
      const ny = clamp(y - dfy, 0, y + h - MIN)
      h = y + h - ny
      y = ny
    } else if (mode.includes('n')) {
      h = clamp(h - dfy, MIN, 1 - y)
    }
    return [x, y, w, h]
  }

  // 松手写最后一次的框（与 trackInFigureMove 同一取舍）。吸附要按**此刻**的修饰键重算：
  // 吸上后手不动、只按下 / 松开 ⌘ / Ctrl，没有新的 pointermove，预览与提交都得跟着退回 / 回到吸附
  let raw: [number, number] | null = null
  let last: Rect4 | null = null
  const frame = (mods: { metaKey: boolean; ctrlKey: boolean }) => {
    if (!raw) return
    let [dfx, dfy] = raw
    let rect = compute(dfx, dfy)
    // 吸附只改最终框（写法不变：仍是一条 position）；吸的是钳位后正在动的那条边
    if (snapper) {
      const [sx, sy] = snapper(rect, mods)
      if (locked && (sx || sy)) {
        // 等比：倍数只能由一轴定——角柄两轴都吸上时取修正小的那一轴（mm），另一轴跟着比例走
        // （够不着的那条线 report 不发）。修正是相对**等比框**的边，不是相对原始位移
        const by = sx && (!sy || Math.abs(sx * full.w) <= Math.abs(sy * full.h)) ? 'x' : 'y'
        const dw = rect[2] - start[2]
        const dh = rect[3] - start[3]
        rect = compute(
          (mode.includes('w') ? -dw : dw) + sx,
          (mode.includes('n') ? -dh : dh) + sy,
          by,
        )
      } else if (sx || sy) {
        dfx += sx
        dfy += sy
        rect = compute(dfx, dfy)
      }
    }
    last = rect
    snapper?.report(rect)
    // 只给覆盖层线框：缩放要 matplotlib 重排（刻度、字号、图例都不会跟着线性缩放），
    // 假装缩放只会画出一张必然被纠正的图——线框如实表达「框会变成这么大」，
    // 成图由权威渲染说了算
    interaction().setElementPreview({ boxes: { [element.gid]: flipY(rect) } })
  }
  const onKey = (ev: KeyboardEvent) => {
    if (ev.key === 'Meta' || ev.key === 'Control') frame(ev)
  }
  window.addEventListener('keydown', onKey)
  window.addEventListener('keyup', onKey)

  trackPointer(e, {
    onMove: (ev, dxPx, dyPx) => {
      raw = toContent(dxPx, dyPx)
      frame(ev)
    },
    onEnd: (moved, ev, end) => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('keyup', onKey)
      if (moved && !end.cancelled) frame(ev)
      interaction().end()
      // 终点净位移为零（拖回原处 / 贴边钳回原位）同样不写（GEO-07）
      if (!moved || !last || end.cancelled || sameAfterRound4(last, start)) {
        cancelElementPreview()
        return
      }
      if (!setOverride(panel.id, element.gid, 'position', last.map(round4), true)) {
        cancelElementPreview()
        return
      }
      commitElementPreview(panel.id)
      noteDragCommit('resize.commit', panel.id, element.gid, 'position', 1)
    },
  })
}

/**
 * 独立矩形 / 圆角框的八方向改尺寸。只预览目标线框，线宽、圆角、文字与箭头都
 * 不做线性缩放；松手由引擎原生重建形状。取消或终点回到原框时不写任何 override。
 */
export function startPatchResize(
  e: ReactPointerEvent,
  panel: PanelObject,
  element: ManifestElement,
  layout: { width: number; height: number },
  dir: ResizeDir,
) {
  const manifest = exactPanelManifest(useRenderStore.getState(), panel)
  if (manifest?.elements.find((el) => el.gid === element.gid) !== element) return
  const start = patchBoundsOf(element)
  if (!start) return
  e.stopPropagation()
  interaction().begin('element')
  beginElementPreview(panel)
  noteDragBegin('resize.begin', panel, element.gid, 'size_frac', hasOverride(panel, element.gid, 'size_frac'))
  const toContent = contentDelta(panel, layout)
  const min = patchMinSize(element)
  let last: Rect4 | null = null
  trackPointer(e, {
    onMove: (_ev, dx, dy) => {
      const [dfx, dfy] = toContent(dx, dy)
      last = resizePatchBox(start, dir, dfx, dfy, min)
      interaction().setElementPreview({ boxes: { [element.gid]: last }, resizingGid: element.gid })
    },
    onEnd: (moved, _ev, end) => {
      interaction().end()
      if (!moved || !last || end.cancelled || !resizePatch(panel, element, last)) {
        cancelElementPreview()
        return
      }
      commitElementPreview(panel.id)
      noteDragCommit('resize.commit', panel.id, element.gid, 'size_frac', 2)
    },
  })
}

/**
 * 拖图例的四个角 = 图例**整体缩放**（对角不动）。2026-09-25 用户反馈：图例只能在
 * 属性页一格一格改字号和间距，缺一个像子图那样直接拖的手柄。
 *
 * 落成哪几条 override 由 `lib/legendScale` 决定（字号与标题字号乘一个倍数；以字号为
 * 单位的间距由引擎随字号等比）；再加一条 `loc_frac` 把不动的那个角钉住——图例的 `loc_frac`
 * 是它左下角的位置，不写的话缩放会绕 loc 预设的那个角进行，而不是用户按住的对角。
 *
 * 预览：与子图缩放不同，这里**做** SVG 预览——字号一变整个图例盒按同一倍数走，matplotlib
 * 画出来几乎就是线性缩放（只差标记大小与边框线宽），比只给一个线框更「无感」。
 * 松手一次 setOverrides = 一条撤销 = 一次权威渲染。
 */
export function startLegendScale(
  e: ReactPointerEvent,
  panel: PanelObject,
  element: ManifestElement,
  layout: { width: number; height: number },
  corner: LegendCorner,
) {
  const bases = legendScaleBases(panel, element)
  const box0 = elementBoxOf(panel, element)
  const storedAnchor = anchorOf(panel, element)
  const anchor = storedAnchor && effectiveOverride(panel.overrides, element.gid, 'loc_frac') !== undefined
    ? frameBaseline(panel, storedAnchor)
    : storedAnchor
  if (!bases.length || !box0 || !anchor || element.drag_prop !== 'loc_frac') return
  e.stopPropagation()
  interaction().begin('element')
  beginElementPreview(panel)
  noteDragBegin('resize.begin', panel, element.gid, 'fontsize', hasOverride(panel, element.gid, 'fontsize'))
  const toContent = contentDelta(panel, layout)
  // loc_frac 与墨迹框左下角之间的差（正常情况下是 0），缩放后照样加回去
  const off: [number, number] = [anchor[0] - box0[0], anchor[1] - (box0[1] + box0[3])]
  let last: { s: number; fixed: [number, number] } | null = null

  trackPointer(e, {
    onMove: (_ev, dxPx, dyPx) => {
      const [dfx, dfy] = toContent(dxPx, dyPx)
      const r = scaledLegendBox(box0, corner, dfx, dfy, layout)
      const s = clampLegendScale(bases, r.s)
      last = { s, fixed: r.fixed }
      interaction().setElementPreview({
        boxes: { [element.gid]: boxAfterScale(box0, r.fixed, s) },
      })
      previewScale(element.gid, s, r.fixed[0], r.fixed[1])
    },
    onEnd: (moved, _ev, end) => {
      interaction().end()
      if (!moved || !last || end.cancelled || Math.abs(last.s - 1) < 1e-3) {
        cancelElementPreview()
        return
      }
      const nb = boxAfterScale(box0, last.fixed, last.s)
      const patches = [
        ...legendScalePatches(element.gid, bases, last.s),
        {
          gid: element.gid,
          prop: 'loc_frac',
          value: [round4(nb[0] + off[0]), round4(nb[1] + nb[3] + off[1])],
        },
      ]
      if (!setOverrides(panel.id, hist('scaleLegend'), patches, true)) {
        cancelElementPreview()
        return
      }
      commitElementPreview(panel.id)
      noteDragCommit('resize.commit', panel.id, element.gid, 'fontsize', patches.length)
      // 成图的倍数与预览不完全相同（往小缩尤甚）：第一版到了按实测把对角钉回去
      const entry = useDocumentStore.getState().past.at(-1)
      if (entry) {
        settleLegendCorner({
          panelId: panel.id,
          gid: element.gid,
          corner,
          fixed: last.fixed,
          entry,
        })
      }
    },
  })
}

/**
 * 图内多选整组平移：全体按同一位移走。
 *
 * 每个成员写自己的那条 override —— 子图与位图（经 geom 代理）写 position、
 * 文字写 pos_frac、图例写 loc_frac —— 具体写法由 alignEntries 的 write 决定，
 * 这里只负责把「同一个分数位移」发给每个成员。提交一次 setOverrides =
 * 一条撤销 = 一次渲染。
 *
 * 不把成员钳进画布：一旦有成员贴边，钳位会让整组卡住、相对布局也被拆散，
 * 与成组缩放（resizeGroup）的取舍一致，超出部分由 matplotlib 自己裁掉。
 *
 * 选区里的形状照样带着装在里面的内容走（`patchContents`，与单拖一个形状同一判据、
 * 同一个 ⌘ / Ctrl 出口），全部进这同一次 setOverrides。
 */
export function groupMove(panel: PanelObject, entries: AlignEntry[]): InFigureMove {
  // 纯平移的乐观预览是准的（不像缩放会触发 matplotlib 重排），SVG 一起跟手
  beginElementPreview(panel)
  // 选区里的形状照样带着各自的内容走（与单拖一个形状同一判据）；已经在选区里的
  // 不重复算——它们按选区的位移走
  const manifest = exactPanelManifest(useRenderStore.getState(), panel)
  const carried = manifest
    ? patchContents(
        panel,
        manifest,
        entries.map((en) => en.key),
        new Set(entries.map((en) => en.key)),
      )
    : []
  // 选区里的子图也要带上它们的随行元素（色条轴、孪生轴、被挪过的标签），与单个
  // 子图拖动同一套：以前整组平移只写选中的那几条，挪过的「(a)」就留在原地
  const companionManifest = useUiStore.getState().dragAxesWithCompanions ? manifest : null
  const keys = new Set(entries.map((en) => en.key))
  const previewCompanions = companionManifest
    ? [
        ...new Set(
          entries
            .filter((en) => en.resizable)
            .flatMap((en) => axesCompanions(panel, companionManifest, en.key))
            .filter((c) => c.previewsSeparately && !keys.has(c.gid))
            .map((c) => c.gid),
        ),
      ]
    : []

  const shifted = (dfx: number, dfy: number): Rect4[] =>
    entries.map((en) => [en.box[0] + dfx, en.box[1] + dfy, en.box[2], en.box[3]])

  // 祖先也在选区里的成员不单独平移 SVG（GEO-03）：它的 <g> 嵌在祖先的 <g> 里，祖先一平移
  // 它已经跟着动了，再来一次就是 2Δ、权威图一到又跳回 Δ。与 axesMove 的
  // `previewsSeparately` 同一个前提：gid 前缀 = SVG 嵌套。只管预览——提交照样每个成员
  // 写自己那条（子图写 position、文字写 figure 锚定的 pos_frac），引擎里各走一次 Δ
  const keyList = [...keys]
  const nestedInSelection = (gid: string) => keyList.some((k) => gid.startsWith(`${k}.`))
  const previewKeys = keyList.filter((k) => !nestedInSelection(k))
  // 随行元素同一个前提：嵌在某个选中成员 <g> 里的，交给祖先
  const previewedCompanions = previewCompanions.filter((gid) => !nestedInSelection(gid))
  // 被带着走的内容同理：整体平移的那些若嵌在选中的子图里，也交给祖先的 <g>
  const previewedCarried = carried.filter(
    (c) => !(nestedInSelection(c.gid) && (!c.ends || (c.ends[0] && c.ends[1]))),
  )

  return {
    // 整组的包围框参与吸附；组员、它们的后代、随行元素与形状装着的内容一起动，不出线
    snapBox: unionBox(entries.map((en) => en.box)),
    moving: underAny([
      ...keys,
      ...previewCompanions,
      ...carried.map((c) => c.gid),
      ...entries.flatMap((en) =>
        companionManifest
          ? (companionManifest.elements.find((el) => el.gid === en.key)?.follow_gids ?? [])
          : [],
      ),
    ]),
    carryPreview: previewedCarried,
    preview: (dfx, dfy, carry) => {
      const boxes = shifted(dfx, dfy)
      interaction().setElementPreview({
        boxes: Object.fromEntries(entries.map((en, i) => [en.key, boxes[i]])),
        group: unionBox(boxes) ?? undefined,
      })
      for (const k of previewKeys) previewTransform(k, dfx, dfy)
      for (const gid of previewedCompanions) previewTransform(gid, dfx, dfy)
      if (previewedCarried.length) previewCarried(previewedCarried, dfx, dfy, carry)
    },
    commit: (dfx, dfy, carry) => {
      const boxes = shifted(dfx, dfy)
      // 终点净位移为零（拖回原处）同样不写（GEO-07）：位移是全组共用的，看一个框就够
      if (entries.every((en, i) => sameAfterRound4(boxes[i], en.box))) {
        cancelElementPreview()
        return false
      }
      const patches = entries.map((en, i) => en.write(boxes[i]))
      const written = setOverrides(panel.id, hist('moveElements', { count: entries.length }), [
        ...patches,
        ...(companionManifest ? companionPatchesFor(panel, companionManifest, patches) : []),
        ...(carry ? carried.map((c) => c.shift(dfx, dfy)) : []),
      ])
      if (!written) {
        cancelElementPreview()
        return false
      }
      commitElementPreview(panel.id)
      return true
    },
    cancel: () => cancelElementPreview(),
  }
}

/** 拖动多选里的任一成员 = 整组平移（`groupMove`），且不改动选择 */
export function startElementGroupMove(
  e: ReactPointerEvent,
  panel: PanelObject,
  entries: AlignEntry[],
  layout: { width: number; height: number },
  /** 按下又松开、没拖动时调用（选中的是组时 = 钻进去选中点到的成员） */
  onTap?: () => void,
) {
  trackInFigureMove(e, panel, layout, groupMove(panel, entries), onTap)
}

/**
 * 拖组包围框的手柄，成组缩放多个子图：组框按手柄方向缩放，每个成员再线性
 * 重映射进新组框，组内相对布局因此保持不变。松手一次性提交全部 position——
 * 一条撤销、一次引擎渲染。
 */
export function startGroupResize(
  e: ReactPointerEvent,
  panel: PanelObject,
  group: Group,
  layout: { width: number; height: number },
  dir: ResizeDir,
) {
  e.stopPropagation()
  interaction().begin('element')
  beginElementPreview(panel)
  // 成组缩放的基准 group.box 是从 manifest 量出来的包围框——几何过期时它就是
  // 错的基准。**不阻断**（用户拖的是看得见的线框），但 trace 里留下这一笔
  noteDragBegin('resize.begin', panel, group.entries[0]?.key ?? 'group', 'position', false)

  const toContent = contentDelta(panel, layout)
  const nextGroup = (dxPx: number, dyPx: number) => {
    const [dfx, dfy] = toContent(dxPx, dyPx)
    return resizeGroup(group.box, dir, dfx, dfy)
  }
  // shift 锁向不作用于成组缩放，松手重读坐标与预览一致；但仍记下最后一帧，
  // 免得 onEnd 与 onMove 各算一遍
  let last: Rect4 | null = null

  trackPointer(e, {
    onMove: (_ev, dxPx, dyPx) => {
      const box = nextGroup(dxPx, dyPx)
      last = box
      // 缩放不做 SVG 预览（见 startAxesDrag 的同一条取舍）：
      // 手柄、线框与最终 patch 是准的，像素由 matplotlib 重排后说了算
      interaction().setElementPreview({
        boxes: Object.fromEntries(groupBoxes(group, box)),
        group: box,
      })
    },
    onEnd: (moved, ev, end) => {
      interaction().end()
      const box = last ?? nextGroup(ev.clientX - e.clientX, ev.clientY - e.clientY)
      // 终点净位移为零（拖回原处）同样不写（GEO-07）
      if (!moved || end.cancelled || sameAfterRound4(box, group.box)) {
        cancelElementPreview()
        return
      }
      const patches = groupPatches(group, box)
      if (!setOverrides(panel.id, hist('resizeAxes', { count: group.entries.length }), patches)) {
        cancelElementPreview()
        return
      }
      commitElementPreview(panel.id)
      noteDragCommit(
        'resize.commit',
        panel.id,
        group.entries[0]?.key ?? 'group',
        'position',
        patches.length,
      )
    },
  })
}
