import { visibleBounds } from '@/lib/transform'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { createPortal } from 'react-dom'
import { usePalette } from '@/components/CommandPalette'
import { isElementHidden } from '@/lib/elementGeom'
import {
  boundsOf,
  ROTATE_KNOB_RADIUS,
  rotateKnobCenterOffset,
  visualBounds,
} from '@/lib/geometry'
import { cn } from '@/lib/utils'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useDocumentStore } from '@/store/documentStore'
import { hasActivePointerGesture } from '@/store/gestureCoordinator'
import { useInteractionStore } from '@/store/interactionStore'
import { useExactPanelManifest, usePanelDisplayManifest } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { useTimelineStore } from '@/store/timelineStore'
import { mmToPx, useViewportStore, type ViewTransform } from '@/store/viewportStore'
import { objectRotation, type CanvasObject, type PanelObject } from '@/types/document'
import { useQuickEdit } from '../quickEditStore'
import { CropBar } from './CropBar'
import { DragStatusBar } from './DragStatusBar'
import { ElementQuickActions } from './ElementBar'
import { ElementMultiBar, annotationsIn, elementMultiPlan, selectedElements } from './ElementMultiBar'
import { elementHasQuick } from './elementQuick'
import { MultiSelectionBar } from './MultiSelectionBar'
import { ObjectQuickActions } from './SingleObjectBar'
import {
  MARGIN,
  barVariant,
  elementObstacles,
  freeWidthOf,
  narrowerVariant,
  nextNarrowerVariant,
  bottomSafeFor,
  placeToolbar,
  clearOfCards,
  placeToolbarAvoiding,
  selectionScreenRect,
  sidebarInsets,
  type BarVariant,
  type Placement,
  type ScreenRect,
} from './position'
import { useCornerCardsStore } from '@/store/cornerCardsStore'
import { useNoticeRailStore } from '@/store/noticeRailStore'
import { useActivePathEdit } from '@/store/pathEditStore'
import { OpenInspectorButton } from './shared'
import { qb } from './text'
import { usePathTextGlyphStore } from '@/store/pathTextGlyphStore'

/**
 * 选中对象旁的轻量上下文工具条（Quick Edit 的可发现入口）。
 *
 * 右键弹层（QuickEdit）与属性页早就有这些能力，但都是隐形入口——普通用户
 * 发现不了（审计 P9）。这条小工具条贴着选择框出现，按目标给 3–5 个高频动作，
 * 写入与属性页**共用同一套 writer / actions**，不是第二套数据通道。
 *
 * 三种目标、一个外壳：
 *
 *   单个画布对象   → SingleObjectBar（文字 / 面板 / 标注的快捷属性）
 *   单个图内元素   → ElementBar（字号 / 线型 / 图例位置…）
 *   两个以上图内元素 → ElementMultiBar（对齐；同一文字家族再加字号 / 颜色，ADR 0089）
 *   两个以上画布对象 → MultiSelectionBar（对齐 / 分布 / 等宽等高 / 成组 / 更多）
 *   正在裁剪的面板 → CropBar（完成 / 取消，审计 T26）
 *
 * 外壳负责所有目标共用的事：出现与让位的规则、落位（`position.ts`）、拖动期间
 * 隐藏（pointerdown 即藏、pointerup 再现；任何交互 kind ≠ none 也藏）、Esc 关闭
 * 本次显示（选择一变就重新允许出现）、portal。来源不区分——Shift 点、框选、
 * ⌘A、图层树、程序化选择，只看选区此刻是什么。
 */

type Mode = 'element' | 'elements' | 'object' | 'multi' | 'crop'

const rectOf = (r: DOMRect): ScreenRect => ({
  left: r.left,
  top: r.top,
  width: r.width,
  height: r.height,
})

/** 选中对象旁的快捷条 + 拖动中的状态胶囊（`DragStatusBar`，读 `interaction.dragStatus`，两只互不影响） */
export function ContextBar() {
  return (
    <>
      <ContextBarBody />
      <DragStatusBar />
    </>
  )
}

function ContextBarBody() {
  useTranslation('workspace')
  const ids = useSelectionStore((s) => s.ids)
  const gids = useUiStore((s) => s.selectedGids)
  const elementPanelId = useUiStore((s) => s.elementPanelId)
  const editingText = useUiStore((s) => s.editingTextId)
  const cropTarget = useUiStore((s) => s.cropTargetId)
  const tool = useUiStore((s) => s.tool)
  // 模态浮层（导出 / 设置 / 确认框…）与命令面板盖着画布时让位：它们的遮罩与
  // 工具条同一层（z-overlay），后挂进 DOM 的那个会压在上面
  const timelinePreviewing = useTimelineStore((s) => s.preview != null)
  const modalUi = useUiStore(
    (s) =>
      s.exportOpen ||
      s.layoutOpen ||
      s.stylesOpen ||
      s.registryOpen ||
      s.shortcutHelpOpen ||
      s.settingsOpen ||
      s.confirm != null,
  )
  // 时间线预览是模态对话框（原先由 versionsOpen 一并覆盖）
  const modalOpen = modalUi || timelinePreviewing
  const paletteOpen = usePalette((s) => s.open)
  const quickOpen = useQuickEdit((s) => s.target)
  const kind = useInteractionStore((s) => s.kind)
  const objects = useDocumentStore((s) => s.doc.objects)
  const zoom = useViewportStore((s) => s.zoom)
  const panX = useViewportStore((s) => s.panX)
  const panY = useViewportStore((s) => s.panY)
  const originX = useViewportStore((s) => s.originX)
  const originY = useViewportStore((s) => s.originY)
  const viewW = useViewportStore((s) => s.viewW)
  const viewH = useViewportStore((s) => s.viewH)
  const rightOpen = useUiStore((s) => s.rightOpen)
  const rightTab = useUiStore((s) => s.rightTab)
  const rightWidth = useUiStore((s) => s.rightWidth)
  const leftOpen = useUiStore((s) => s.leftOpen)
  const leftWidth = useUiStore((s) => s.leftWidth)
  const layout = useUiStore((s) => s.layout)
  // 「数据」临时标签盖住画布时：选区还在，但画布上的浮动条不能漏到数据页预览上（#2860）；回到画布选区一个字没动，条自己回来
  const dataDraftActive = useDataFigureStore((s) => s.draftActive)

  const [dragging, setDragging] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const [pos, setPos] = useState<Placement | null>(null)
  // 窗口尺寸一变就重算落位与宽窄档（断点没变时 layout 不会动，得自己听）
  const [resizeTick, setResizeTick] = useState(0)
  const noticeTop = useNoticeRailStore((s) => s.top)
  // 右下角那一摞卡的盒：浮动条比卡高一层，落位要躲开它们（`position.clearOfCards`）
  const cornerCards = useCornerCardsStore((s) => s.rects)
  // 量出来比两侧之间还宽（英文文案、大字号、窄窗口里的压缩档）：再降一档，最窄到
  // `minimal`。可用宽度或选区一变就清掉重量——这是「量了才知道」的第二道判据，静态
  // 阈值是第一道
  const [overflow, setOverflow] = useState<BarVariant | null>(null)
  const ref = useRef<HTMLDivElement>(null)

  // 目标解析：裁剪态最优先（那时选区不该再出别的条），其次图内编辑态看 gid，
  // 否则看画布选区（顺序即选择顺序，末位主选）
  const cropping = objects.find(
    (o): o is PanelObject => o.id === cropTarget && o.type === 'panel',
  )
  // 让位的判据是「有没有在裁剪」（`cropTarget`），出裁剪条的判据是「裁的是不是
  // 一个真面板」（`cropping`）——两者不是同一个问题：id 指不到面板时谁都不该出
  const panel = cropTarget
    ? undefined
    : objects.find((o): o is PanelObject => o.id === elementPanelId && o.type === 'panel')
  const gid = panel && gids.length === 1 ? gids[0] : null
  // 图内多选（ADR 0089）：两个及以上图内元素。以前这里什么都不出——右栏的批量
  // 属性与对齐区都在，但浮动栏只认单选，用户在画布上找不到快速排版的入口
  const multiGids = panel && gids.length >= 2 ? gids : null
  const selected: CanvasObject[] = panel
    ? []
    : ids
        .map((id) => objects.find((o) => o.id === id))
        .filter((o): o is CanvasObject => o != null && !o.hidden)
  // 锚点编辑（直接选择，ADR 0185 M1）里不出单选浮动栏：它贴在路径上方，正好盖住锚点的手柄（2026-11-14 用户拍板）；
  // 退出编辑就回来
  const anchorEditId = useActivePathEdit()?.path.id ?? null
  const obj: CanvasObject | null =
    !cropTarget && !panel && ids.length === 1 && ids[0] !== anchorEditId ? (selected[0] ?? null) : null
  // 路径文字的字画完 / 挪了：浮动栏要重新让开（下面量锚点的依赖）
  const glyphBounds = usePathTextGlyphStore((s) => (obj?.type === 'pathText' ? s.bounds[obj.id] : undefined))
  // 图内编辑态里 shift 加选的标注是混排选区（归 ElementInspector 的对齐工具条管），
  // 不出多选栏——判据是「在不在图内编辑」，不是「那张面板还在不在」
  const multi: CanvasObject[] | null =
    !cropTarget && !panel && !elementPanelId && selected.length >= 2 ? selected : null
  const mode: Mode | null = cropping
    ? 'crop'
    : panel && gid
      ? 'element'
      : multiGids
        ? 'elements'
        : obj
        ? 'object'
        : multi
          ? 'multi'
          : null
  // 只有真给得出高频动作才出现——一个孤零零的「全部属性」按钮不值得盖住画布
  const manifest = usePanelDisplayManifest(panel)
  const exactManifest = useExactPanelManifest(panel)
  const element = gid ? (manifest?.elements.find((e) => e.gid === gid) ?? null) : null
  const hasActions =
    mode === 'element'
      ? !!element && !!element.editable.length && elementHasQuick(element)
      : mode === 'elements'
        ? // 与 ElementMultiBar 画什么读同一份计划：对齐与样式都给不出就不出现
          (() => {
            const plan = elementMultiPlan(
              panel!,
              selectedElements(manifest, multiGids!),
              exactManifest,
              multiGids!,
              annotationsIn(objects, ids),
            )
            return plan.align || plan.style
          })()
        : mode != null
  const idsKey = ids.join(',')
  const gidsKey = gids.join(',')
  const targetKey =
    mode === 'crop'
      ? `crop:${cropping!.id}`
      : mode === 'element'
        ? `el:${panel!.id}:${gid ?? ''}`
        : mode === 'elements'
          ? `els:${panel!.id}:${gids.join(',')}`
        : mode === 'object'
          ? `obj:${obj!.id}`
          : mode === 'multi'
            ? `multi:${idsKey}`
            : ''
  // narrow 断点下侧栏是盖在画布上的覆盖式抽屉（z-drawer），portal 出来的工具条
  // （z-overlay）会压住并拦截抽屉里的控件；抽屉本来就把属性带到了眼前，此时让位
  const overlayDrawerOpen = layout === 'narrow' && (leftOpen || rightOpen)
  /**
   * 停靠的属性页正开着：文字的完整样式行（字体 / 字号 / 字重 / 字形 / 颜色 /
   * 对齐）就在右栏里，浮动栏再铺一遍是同一批控件的第二份摆放（审计 T14 记的是
   * 图内文字，T27 记的是画布文字——**同一条判据，不写第二份**）。此时浮动栏
   * 只留最顺手的三件（字号 / 加粗 / 斜体）：最宽的字体下拉与取色器让给右栏，
   * 条也因此短了一截、更不容易盖到别的文字。右栏关着（或在 narrow 下是覆盖式
   * 抽屉、本来就不同时出现）时保持完整。
   */
  const inspectorDocked = rightOpen && rightTab === 'properties' && layout !== 'narrow'
  /** 缩减只作用在「右栏此刻真的在铺同一批控件」的两种目标上 */
  const textBarCompact =
    inspectorDocked &&
    (mode === 'element' ||
      mode === 'elements' ||
      (mode === 'object' && obj?.type === 'text') ||
      (mode === 'multi' && !!multi?.every((o) => o.type === 'text')))
  /**
   * 多选浮动栏同理（审计 T29）：右栏停靠着时，参照 / 分布 / 等宽等高整套就在
   * 「排列」组里，浮动栏只留高频的六向对齐 + 成组 + 更多。**参照只设一处**
   * （ADR 0036 的共享参照仍是同一个 `arrangeStore` 字段，这里去掉的是第二份
   * 控件，不是第二份状态）；每颗对齐按钮的提示仍报得出当前参照。
   */
  const multiBarDocked = inspectorDocked && mode === 'multi'
  const active =
    !!targetKey &&
    hasActions &&
    !editingText &&
    !quickOpen &&
    !overlayDrawerOpen &&
    !modalOpen &&
    !dataDraftActive &&
    !paletteOpen &&
    tool === 'select' &&
    !dismissed
  // 拖动 / 缩放 / 框选 / 平移 / 参考线 / 绘制期间不出现；交互一结束、选区还在就回来
  const visible = active && !dragging && kind === 'none'

  const insets = sidebarInsets({ layout, leftOpen, leftWidth, rightOpen, rightWidth })
  const freeWidth = freeWidthOf(window.innerWidth, insets)
  const staticVariant = barVariant(freeWidth)
  const variant = overflow ? narrowerVariant(staticVariant, overflow) : staticVariant

  // 换了一组对象或一组图内元素都重新从完整档量起（图内多选的选区在 gids 里，不在 ids 里）
  useLayoutEffect(() => {
    setOverflow(null)
  }, [freeWidth, idsKey, gidsKey])

  // Esc 关闭只作用于**这一次选择**；选择一变就重新出现
  useEffect(() => {
    setDismissed(false)
  }, [targetKey])

  // 拖动 / 框选期间藏起来：任何画布上的 pointerdown 都算（点工具条自己除外）
  useEffect(() => {
    const down = (e: PointerEvent) => {
      const node = e.target as Element | null
      if (node?.closest?.('[data-context-bar]')) return
      if (node?.closest?.('[data-radix-popper-content-wrapper]')) return
      setDragging(true)
    }
    const up = () => setDragging(false)
    // pointercancel 同样结束这一次按下：系统接管了指针（触控板手势、窗口失焦、
    // WebView 抢走指针）时不会再有 pointerup，只听 pointerup 的话工具条会一直藏着，
    // 直到下一次在任意位置松手（ADR 0089 顺带的加固，是推测性的，没有用户现场复现）
    window.addEventListener('pointerdown', down, true)
    window.addEventListener('pointerup', up, true)
    window.addEventListener('pointercancel', up, true)
    return () => {
      window.removeEventListener('pointerdown', down, true)
      window.removeEventListener('pointerup', up, true)
      window.removeEventListener('pointercancel', up, true)
    }
  }, [])

  useEffect(() => {
    const onResize = () => setResizeTick((n) => n + 1)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  useEffect(() => {
    if (!active) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      // 进行中的指针手势（拖画布对象、拖分栏手柄……）先拿这一下 Esc：`useKeyboard` 会取消它——
      // 这里别同时把工具条关掉（关掉后要到改选才回来）
      if (hasActivePointerGesture()) return
      // 不抢全局 Esc 的职责（退编辑态、清选区等）：只有焦点在工具条里才拦下来；
      // 那时只关本次显示，选区一个字不动
      if (ref.current?.contains(document.activeElement)) {
        e.preventDefault()
        e.stopPropagation()
      }
      setDismissed(true)
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [active])

  // 量锚点、贴上去。依赖里带上 objects / 视口 / 侧栏：对象挪动、画布缩放平移、
  // 侧栏开合都重贴。多选的锚点不查 DOM——与 OverlaySvg 的联合框算同一份几何
  useLayoutEffect(() => {
    if (!visible) {
      setPos(null)
      return
    }
    let anchor: ScreenRect | null = null
    if (mode === 'multi' && multi) {
      // 剪切组按蒙版范围（ADR 0185 M4 第二批）
      const b = visibleBounds(multi, useDocumentStore.getState().doc.objects) ?? boundsOf(multi.map(visualBounds))
      const t: ViewTransform = { zoom, panX, panY, originX, originY }
      anchor = b ? selectionScreenRect(b, t) : null
    } else if (mode === 'elements' && panel && multiGids) {
      // 图内多选：选中各元素在 SVG 里的屏幕框取并集（与单选同一种量法）
      const host = document.querySelector(`[data-element-svg="${CSS.escape(panel.id)}"]`)
      const rects = multiGids
        .map((g) => host?.querySelector(`[id="${CSS.escape(g)}"]`)?.getBoundingClientRect())
        .filter((r): r is DOMRect => !!r && (r.width > 0 || r.height > 0))
      if (rects.length) {
        const left = Math.min(...rects.map((r) => r.left))
        const top = Math.min(...rects.map((r) => r.top))
        const right = Math.max(...rects.map((r) => r.left + r.width))
        const bottom = Math.max(...rects.map((r) => r.top + r.height))
        anchor = { left, top, width: right - left, height: bottom - top }
      } else {
        const node = document.querySelector(`[data-object-id="${CSS.escape(panel.id)}"]`)
        if (node) anchor = rectOf(node.getBoundingClientRect())
      }
    } else {
      const node =
        mode === 'crop' && cropping
          ? document.querySelector(`[data-object-id="${CSS.escape(cropping.id)}"]`)
          : mode === 'element' && panel
          ? ((gid &&
              document.querySelector(
                `[data-element-svg="${CSS.escape(panel.id)}"] [id="${CSS.escape(gid)}"]`,
              )) ||
            document.querySelector(`[data-object-id="${CSS.escape(panel.id)}"]`))
          : obj
            ? document.querySelector(`[data-object-id="${CSS.escape(obj.id)}"]`)
            : null
      if (node) {
        const r = (node as Element).getBoundingClientRect()
        anchor = { left: r.left, top: r.top, width: r.width, height: r.height }
        // 路径文字：字常伸出路径的框（离线以后），浮动栏让开字的实际范围（ADR 0190）
        if (mode === 'object' && obj?.type === 'pathText') {
          const g = (node as Element).querySelector('[data-path-text-glyphs]')?.getBoundingClientRect()
          if (g && (g.width > 0 || g.height > 0)) {
            const left = Math.min(anchor.left, g.left)
            const top = Math.min(anchor.top, g.top)
            const right = Math.max(anchor.left + anchor.width, g.left + g.width)
            const bottom = Math.max(anchor.top + anchor.height, g.top + g.height)
            anchor = { left, top, width: right - left, height: bottom - top }
          }
        }
        // 文字标注的旋转柄伸在选框外（随旋转转到哪都算）：把柄并进锚点，工具栏停在柄之外，别盖住它
        if (mode === 'object' && obj?.type === 'text' && !obj.locked && editingText !== obj.id) {
          const k = rotateKnobCenterOffset(mmToPx(obj.h, { zoom, panX, panY, originX, originY }), objectRotation(obj))
          const kx = r.left + r.width / 2 + k.dx
          const ky = r.top + r.height / 2 + k.dy
          const left = Math.min(anchor.left, kx - ROTATE_KNOB_RADIUS)
          const top = Math.min(anchor.top, ky - ROTATE_KNOB_RADIUS)
          const right = Math.max(anchor.left + anchor.width, kx + ROTATE_KNOB_RADIUS)
          const bottom = Math.max(anchor.top + anchor.height, ky + ROTATE_KNOB_RADIUS)
          anchor = { left, top, width: right - left, height: bottom - top }
        }
      }
    }
    if (!anchor) {
      setPos(null)
      return
    }
    const w = ref.current?.offsetWidth ?? 220
    const h = ref.current?.offsetHeight ?? 36
    // 两种多选栏都按内容量宽（`w-max`）：量出来比两侧之间还宽就再降一档（完整 → 压缩 →
    // 最窄）。`w-max` 的栏不会自己收缩，`placeToolbar` 只能夹位置，不降档右半截就出屏
    if (
      (mode === 'multi' || mode === 'elements') &&
      variant !== 'minimal' &&
      w > freeWidth - 2 * MARGIN
    ) {
      setOverflow(nextNarrowerVariant(variant))
      return
    }
    const viewport = { width: window.innerWidth, height: window.innerHeight }
    // 通知轨最上面一条的顶边把窗口底边的禁区抬高：胶囊不许盖住通知上的按钮（单图编辑取景铺满后，下方的胶囊正好落进通知轨）
    const bottomSafe = bottomSafeFor(noticeTop, viewport.height)
    // 图内元素：不盖住同一张图里别的文字（标题 / 轴标题 / 图例 / 刻度），
    // 贴着锚点的上下两档都盖到东西时退到图的外侧。障碍物按 manifest 的 bbox
    // 映到 SVG 容器上算——与 OverlaySvg 画选择框是同一份几何
    const host =
      (mode === 'element' || mode === 'elements') && panel && manifest
        ? document.querySelector(`[data-element-svg="${CSS.escape(panel.id)}"]`)
        : null
    const zone = host ? rectOf(host.getBoundingClientRect()) : null
    const next =
      zone && manifest
        ? placeToolbarAvoiding(anchor, { w, h }, viewport, insets, {
            // 选中的元素自己不算障碍：单选排掉那一个 gid，多选排掉整组
            obstacles: elementObstacles(
              multiGids ? manifest.elements.filter((e) => !multiGids.includes(e.gid)) : manifest.elements,
              zone,
              gid,
              isElementHidden,
            ),
            zone,
          }, bottomSafe)
        : placeToolbar(anchor, { w, h }, viewport, insets, bottomSafe)
    const placed = clearOfCards(next, { w, h }, Object.values(cornerCards), insets)
    setPos((prev) =>
      prev && prev.x === placed.x && prev.y === placed.y && prev.placement === placed.placement
        ? prev
        : placed,
    )
    // insets 由 layout / 两侧开合与宽度决定，multi 由 idsKey + objects 决定：都已在依赖里
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    visible,
    mode,
    cropping,
    panel,
    gid,
    gidsKey,
    obj,
    idsKey,
    objects,
    zoom,
    panX,
    panY,
    originX,
    originY,
    viewW,
    viewH,
    layout,
    leftOpen,
    leftWidth,
    rightOpen,
    rightWidth,
    variant,
    freeWidth,
    resizeTick,
    textBarCompact,
    glyphBounds,
    multiBarDocked,
    manifest,
    noticeTop,
    cornerCards,
    editingText,
  ])

  if (!visible) return null

  return createPortal(
    <div
      ref={ref}
      data-context-bar
      data-context-bar-mode={mode ?? undefined}
      data-multi-selection-context-bar={mode === 'multi' ? '' : undefined}
      data-variant={mode === 'multi' || mode === 'elements' ? variant : undefined}
      data-multi-docked={multiBarDocked ? '' : undefined}
      data-placement={pos?.placement}
      data-context-bar-compact={textBarCompact ? '' : undefined}
      role="toolbar"
      aria-label={
        mode === 'multi' || mode === 'elements'
          ? qb('multiAria')
          : mode === 'crop'
            ? qb('cropAria')
            : qb('aria')
      }
      style={pos ? { left: pos.x, top: pos.y } : { left: -9999, top: -9999 }}
      className={cn(
        // w-max：fixed 盒子的 width:auto 会被「left 到视口右沿」的可用宽度压扁，
        // 量出来的就不是它的自然宽度；落位与宽窄档都靠这个量
        // 单行浮动条 = 胶囊（浮动外观三档，2026-10-07 设计审计 §10.1）：p-1 + 28 的控件 = 36 高
        'fixed z-overlay flex w-max items-center gap-1 rounded-full glass-chrome p-1',
        // 12px：栏里的 NumberField 一直是 12，旁边的「线型」「已选 2 个」却是 11（打磨 F2）
        'text-sm text-ink shadow-pop',
        pos ? 'animate-pop-in' : 'invisible',
      )}
      // 胶囊里的数字框 / 下拉也是胶囊（内外圆角相配，fieldBox 的 in-data-capsule）
      data-capsule
      onContextMenu={(e) => e.preventDefault()}
    >
      {mode === 'crop' && cropping ? (
        <CropBar panelId={cropping.id} />
      ) : mode === 'element' && panel && gid ? (
        <>
          <ElementQuickActions panel={panel} gid={gid} compact={textBarCompact} />
          <OpenInspectorButton />
        </>
      ) : mode === 'elements' && panel && multiGids ? (
        <ElementMultiBar
          panel={panel}
          gids={multiGids}
          compact={textBarCompact}
          variant={variant}
        />
      ) : mode === 'object' && obj ? (
        <>
          <ObjectQuickActions obj={obj} compact={textBarCompact} />
          <OpenInspectorButton />
        </>
      ) : mode === 'multi' && multi ? (
        <MultiSelectionBar objs={multi} variant={variant} docked={multiBarDocked} />
      ) : null}
    </div>,
    document.body,
  )
}
