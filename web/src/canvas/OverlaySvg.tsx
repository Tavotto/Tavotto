import { useArrangeStore } from '@/store/arrangeStore'
import { clipChainOf, groupMasks, isActiveMask } from '@/lib/groupTree'
import { visibleBounds } from '@/lib/transform'
import { Fragment, useLayoutEffect } from 'react'
import { perfCount } from '@/perf/core'
import type { ElementGeometry, ManifestElement } from '@/lib/api'
import type { Rect4 } from '@/lib/axesLayout'
import { pathOutline, translateGeom } from '@/lib/pathGeom'
import { outlineOf, PATH_HIT_SHAPES, shapeInset } from '@/lib/shapeGeometry'
import { MM_PER_PT } from '@/lib/units'
import { arrowEndpointsOf, geomTarget, linePointsOf, panelFullRect, resolveGroup } from '@/lib/elementGeom'
import { patchBoundsOf } from '@/lib/patchResize'
import { legendScaleBases } from '@/lib/legendScale'
import { ALL_DIRS, boundsOf, dirsFor, ROTATE_KNOB_GAP, visualBounds, type ResizeDir } from '@/lib/geometry'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore, type SnapFeedback } from '@/store/interactionStore'
import {
  discardPanelPreview,
  previewPanelIds,
  usePreviewLinePanels,
  usePreviewLines,
} from '@/store/svgPreviewStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import {
  mmToPx,
  mmToViewX,
  mmToViewY,
  mmToWorld,
  useViewportStore,
  type ViewTransform,
} from '@/store/viewportStore'
import { useDisplayedExactManifest } from '@/store/mountedSvgStore'
import { useMountedPngStore } from '@/store/mountedPngStore'
import { useExactPanelManifest, useExactPanelRender } from '@/store/renderStore'
import { figureFrameFacts } from '@/lib/figureEdgeFrame'
import type { CanvasObject, LinearObject, PanelObject, PathObject } from '@/types/document'
import { pathToMm } from '@/lib/pathEdit'
import { isLinear, isSegmentPath, lineEndpoints, objectRotation } from '@/types/document'
import {
  guardStale,
  removeLineBend,
  startArrowDrag,
  startLineEdit,
  startAxesDrag,
  startCropDrag,
  startEndpointDrag,
  startGroupResize,
  startLegendScale,
  startPatchResize,
  startGuideDrag,
  DRAW_COLOR,
} from './interactions'
import { edgeCropApplies, frameFactsManifest, startPanelHandleDrag } from './panelEdgeCrop'
import { startRotateDrag } from './rotateDrag'
import { contentDirOnPage, elementOverlayTransform } from './elementGeometry'
import { openQuickEdit } from './quickEditStore'
import { IssueElementHighlight, IssueOverlay } from './IssueOverlay'
import { ReviewOverlay } from './ReviewOverlay'
import { GeometryOutline } from './GeometryOutline'
import { AnchorEdit, AnchorMarquee, PenDraft } from './PathEditOverlay'
import { startSegmentEndpointDrag } from './pathEditDrag'
import { GradientHandles } from './GradientHandles'
import { pathTextFrame, usePathTextGlyphStore } from '@/store/pathTextGlyphStore'
import { PathTextHandles } from './PathTextHandles'
import { LiveCorners } from './LiveCorners'
import { ShapeBuilderOverlay } from './ShapeBuilderOverlay'
import { useActivePathEdit } from '@/store/pathEditStore'

/**
 * 覆盖层语法（2026-10-07 设计审计 §10.1，值在 index.css 的画布覆盖层 token）：
 *   - 选中**只描边、不着色**（改颜色时看到的就是真颜色）；悬停描边 = `--sel-hover-opacity`；
 *   - 虚线只有一种 `--sel-dash`，只给「暂定的」东西（正在编辑的文字、拖出中的参考线、草稿框、组框、图内编辑态的面板）；
 *     框选是实线；
 *   - 手柄 8px 视觉 + 16px 命中（透明的一层盖在上面）+ 沿边的命中带（`EdgeStrips`）；手柄填充 `--handle-fill`；
 *   - 吸附线（实线 + 两端 × 帽）与用户参考线（静止 50%）分开画；
 *   - 裁剪是遮罩 `--color-scrim` + L 形角标；
 *   - 渲染默认 `geometricPrecision`，需要落在像素网格上的矩形自己做半像素对齐（`rectAttrs`）。
 */
const SEL = 'var(--color-sel)'
/** 手柄的视觉边长；命中区是它的两倍 */
const HANDLE = 8
const HANDLE_HIT = 16
/** 沿边命中带的厚度（屏幕像素） */
const EDGE_HIT = 8
const DASH = { strokeDasharray: 'var(--sel-dash)' } as const
const HOVER = { strokeOpacity: 'var(--sel-hover-opacity)' } as const

const CURSORS: Record<ResizeDir, string> = {
  nw: 'nwse-resize',
  se: 'nwse-resize',
  ne: 'nesw-resize',
  sw: 'nesw-resize',
  n: 'ns-resize',
  s: 'ns-resize',
  e: 'ew-resize',
  w: 'ew-resize',
}

interface Box {
  x: number
  y: number
  w: number
  h: number
}

const toScreen = (o: { x: number; y: number; w: number; h: number }, t: ViewTransform): Box => ({
  x: mmToViewX(o.x, t),
  y: mmToViewY(o.y, t),
  w: mmToPx(o.w, t),
  h: mmToPx(o.h, t),
})

function handlePos(box: Box, dir: ResizeDir) {
  const cx = box.x + box.w / 2
  const cy = box.y + box.h / 2
  const x = dir.includes('w') ? box.x : dir.includes('e') ? box.x + box.w : cx
  const y = dir.includes('n') ? box.y : dir.includes('s') ? box.y + box.h : cy
  return { x, y }
}

/**
 * 对象的任意角度旋转（text/arrow/shape）：x/y/w/h 恒为未旋转包围盒，图形只靠
 * ObjectView 的 CSS rotate 呈现，所以覆盖层的框与手柄必须绕同一个中心转过去，
 * 否则转 90° 后手柄离真实图形约半个对角线。写法与下面 ElementBoxes 的 spin 一致。
 */
function spinOf(o: CanvasObject, box: Box): string | undefined {
  const rot = objectRotation(o)
  return rot ? `rotate(${rot} ${box.x + box.w / 2} ${box.y + box.h / 2})` : undefined
}

/** 顺时针八方位环，用于把手柄光标按对象旋转换档（45° 一档，四舍五入到最近的一档） */
const CURSOR_RING: ResizeDir[] = ['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw']

function cursorFor(dir: ResizeDir, deg: number): string {
  if (!deg) return CURSORS[dir]
  const i = CURSOR_RING.indexOf(dir)
  const steps = Math.round(deg / 45)
  return CURSORS[CURSOR_RING[(((i + steps) % 8) + 8) % 8]]
}

/**
 * 屏幕坐标系覆盖层：选择框、手柄、吸附参考线、框选、参考线、裁剪。
 * 与世界层分离，保证任何缩放下线宽恒为 1px。
 */
export function OverlaySvg() {
  perfCount('render.OverlaySvg')
  const zoom = useViewportStore((s) => s.zoom)
  const panX = useViewportStore((s) => s.panX)
  const panY = useViewportStore((s) => s.panY)
  const originX = useViewportStore((s) => s.originX)
  const originY = useViewportStore((s) => s.originY)
  const viewW = useViewportStore((s) => s.viewW)
  const viewH = useViewportStore((s) => s.viewH)
  const t: ViewTransform = { zoom, panX, panY, originX, originY }
  const objects = useDocumentStore((s) => s.doc.objects)
  const guides = useDocumentStore((s) => s.doc.guides)
  const page = useDocumentStore((s) => s.doc.page)
  const selectedIds = useSelectionStore((s) => s.ids)
  const marquee = useInteractionStore((s) => s.marquee)
  const draft = useInteractionStore((s) => s.draft)
  const snapXs = useInteractionStore((s) => s.snapXs)
  const snapYs = useInteractionStore((s) => s.snapYs)
  const snapFeedback = useInteractionStore((s) => s.snapFeedback)
  const hoverId = useInteractionStore((s) => s.hoverId)
  const pendingGuide = useInteractionStore((s) => s.pendingGuide)
  const dragKind = useInteractionStore((s) => s.kind)
  const cropTargetId = useUiStore((s) => s.cropTargetId)
  const guidesLocked = useUiStore((s) => s.guidesLocked)
  const editingTextId = useUiStore((s) => s.editingTextId)
  const elementPanelId = useUiStore((s) => s.elementPanelId)
  const fastEdit = useWorkspaceStore((s) => s.mode === 'fast_edit')
  // 钢笔工具下不画缩放手柄：刚画完的路径还选着，它的框角正好落在路径端点上，会把「点端点续画」截成缩放
  const tool = useUiStore((s) => s.tool)
  const activePanelId = useWorkspaceStore((s) => s.activePanelId)
  const issueHighlight = useUiStore((s) => s.issueHighlight)
  // 预览线按「持有预览账本的面板」画，不按图内编辑态（见 PreviewLines）
  const linePanelIds = usePreviewLinePanels()
  // 被隐藏 / 删掉的面板：预览账本整份作废（它的 PanelView 已卸载，没人再来收）。
  // 隐藏走哪条路都一样——图层树、右键菜单、撤销重做——所以按文档状态判，不挂在某个动作上。
  // layout effect：在浏览器绘制之前作废，隐藏那一帧不会先闪一下悬空的虚线
  useLayoutEffect(() => {
    for (const id of previewPanelIds()) {
      const p = objects.find((o) => o.id === id)
      if (!p || p.type !== 'panel' || p.hidden) discardPanelPreview(id)
    }
  }, [objects, linePanelIds])

  // 拖图边改图幅松手后、新图落定之前：该面板只留虚线占位，选区轮廓与缩放手柄一并压住（旧 w/h 的手柄不可见也不可点）
  const pendingFrameId = useInteractionStore((s) => s.figureFramePending?.id)
  const selected = objects.filter((o) => selectedIds.includes(o.id) && !o.hidden && o.id !== pendingFrameId)
  // 主选 = 选区末位（对齐 / 等宽等高的「主选」参照）。多选时它的轮廓略粗——
  // 联合框只说「选了这一片」，说不出「以谁为基准」
  const primaryId = selectedIds.at(-1) ?? null
  // 排列参照是「主选对象」= 有关键对象（`store/keyObject`）
  const keyRef = useArrangeStore((s) => s.alignRef === 'primary')
  const multi = selected.length > 1
  const cropTarget = objects.find((o) => o.id === cropTargetId && o.type === 'panel')
  const elementPanel = objects.find((o) => o.id === elementPanelId && o.type === 'panel')
  // 图内编辑时不显示对象缩放手柄，避免和元素选择混淆
  // 选中的是剪切组（ADR 0185 M4 第二批）：选框按蒙版范围、描的是蒙版的轮廓，不给被裁对象的单个缩放手柄
  const masks = groupMasks(objects)
  const selMasks = objects.filter((o) => selectedIds.includes(o.id) && isActiveMask(o, masks))
  const clipSel = selMasks.length > 0 && selected.length > 0 && selected.every((o) => clipChainOf(o, masks).length > 0)
  const outlined = clipSel ? selMasks : selected
  const single = selected.length === 1 && !clipSel && !cropTarget && !elementPanel ? selected[0] : null
  // 路径文字的选框把字也包进去：字的范围画完才知道，订阅它（`pathTextGlyphStore`）
  const glyphBounds = usePathTextGlyphStore((st) => st.bounds)
  const singleFrame = single?.type === 'pathText' ? pathTextFrame(single, glyphBounds[single.id]) : null
  // 单图编辑里那张图的缩放手柄不画（ADR 0161）：拖它的角 / 边是改画布（`FigureEdgeHandles` 的角柄与边带，
  // 贴在画布框上），不是视觉缩放 / 拉伸；两套手柄叠在一起时这一层在上、会抢走指针。选区轮廓照画
  const fastEditFigure = single?.type === 'panel' && fastEdit && single.id === activePanelId
  // 锚点编辑（直接选择，ADR 0185 M1）里不画缩放手柄：拖的是锚点，不是框
  const anchorEditId = useActivePathEdit()?.path.id ?? null
  // 按下某条边柄此刻会做什么：改图幅（'size'）还是裁剪（'crop'）——判据与 `startPanelEdgeCrop` 按下那一刻同一个。
  // 只挂在手柄的 data 属性上给 e2e 等就绪
  const edgePanel = single?.type === 'panel' && edgeCropApplies(single) ? single : null
  const edgeManifest = useExactPanelManifest(edgePanel)
  const edgeRender = useExactPanelRender(edgePanel)
  const edgeMounted = useMountedPngStore((s) => (edgePanel ? s.byPanel[edgePanel.id] : undefined))
  const edgeFacts = frameFactsManifest(edgeManifest, edgeRender, edgeMounted)
  const edgeAction = edgePanel ? (figureFrameFacts(edgePanel, edgeFacts) ? 'size' : 'crop') : undefined
  // 剪切组按蒙版范围（ADR 0185 M4 第二批）：被裁的对象只算看得见的那一块
  const groupBounds = selected.length > 1 || clipSel ? (visibleBounds(selected, objects) ?? boundsOf(selected.map(visualBounds))) : null
  const hovered =
    hoverId && !selectedIds.includes(hoverId) && dragKind === 'none'
      ? objects.find((o) => o.id === hoverId && !o.hidden)
      : null

  const pageBox = toScreen({ x: 0, y: 0, ...page }, t)

  return (
    <svg
      /* `data-overlay-svg` 是覆盖层的稳定锚点。e2e 以前拿下面那个「不吃指针
         事件」的工具类（`pointer-events` 加 `-none`）当选择器指代它——CSS
         class 是排版手段不是标识，画布上再来一层同样不吃事件的 svg 就会被
         `querySelector` 先捡走（issue #307）。

         **注释里刻意不写出那个完整的类名**：Tailwind 的扫描器不解析 JS/JSX
         语法，它就是正则扫文本，注释里的完整类名会被当成候选源——真实用法
         哪天被删光或改名，规则还会被这句注释一直吊在产物里（#319 评审 P1）。
         实测：把 `web/src` 里 40 处真实用法全中和掉、只留这句注释，产物里那条
         工具类规则**仍然是 1**；把类名拆开写才降到 0。（写这段注释时自己又踩了
         一次——第一版把那条规则原样抄成 `.＜类名＞{}`，计数当场从 40 变 41。）
         扫描面收到 `web/src` 之后（issue #322）`.md` 不再被扫，但这个文件在面内，
         这里照旧拆着写。 */
      data-overlay-svg
      className="pointer-events-none absolute inset-0"
      width={viewW}
      height={viewH}
      style={{ shapeRendering: 'geometricPrecision' }}
    >
      {/* 用户参考线：细线负责显示，粗透明线负责命中；拖出页面即删除 */}
      {guides.map((g, i) => {
        const p = (g.axis === 'x' ? mmToViewX(g.pos, t) : mmToViewY(g.pos, t)) + 0.5
        const coords =
          g.axis === 'x'
            ? { x1: p, y1: 0, x2: p, y2: viewH }
            : { x1: 0, y1: p, x2: viewW, y2: p }
        return (
          <g key={`guide-${i}`} data-user-guide={g.axis}>
            {/* 用户参考线是静止的：50% 的 sel，与吸附线（满色 + × 帽，只在拖动中闪现）分开 */}
            <line {...coords} stroke="var(--color-sel)" strokeOpacity={0.5} strokeWidth={1} />
            {!guidesLocked && (
              <line
                {...coords}
                stroke="transparent"
                strokeWidth={7}
                style={{ pointerEvents: 'stroke', cursor: g.axis === 'x' ? 'ew-resize' : 'ns-resize' }}
                onPointerDown={(e) => startGuideDrag(e, g.axis, i)}
              />
            )}
          </g>
        )
      })}

      {/* 从标尺拖出中的参考线 */}
      {pendingGuide && (
        <line
          x1={pendingGuide.axis === 'x' ? mmToViewX(pendingGuide.pos, t) + 0.5 : 0}
          y1={pendingGuide.axis === 'x' ? 0 : mmToViewY(pendingGuide.pos, t) + 0.5}
          x2={pendingGuide.axis === 'x' ? mmToViewX(pendingGuide.pos, t) + 0.5 : viewW}
          y2={pendingGuide.axis === 'x' ? viewH : mmToViewY(pendingGuide.pos, t) + 0.5}
          stroke="var(--color-sel)"
          strokeWidth={1}
          style={DASH}
        />
      )}

      {/* 定位之后那一下高亮：**加粗虚线**外框（形状），叠在选择框之外一圈。
          与选中态分开画——用户看得出「我被带到这儿了」与「它现在被选中」是
          两件事；reduced motion 下不闪，静静地显示同样长的时间（动效在
          index.css 的全局 override 里被关掉，这里不额外判一次） */}
      {issueHighlight?.objectId &&
        (() => {
          const target = objects.find((o) => o.id === issueHighlight.objectId)
          if (!target) return null
          // 问题落在图内某个元素上：闪那个元素，不闪整张图（`IssueElementHighlight`）
          if (target.type === 'panel' && issueHighlight.gid) {
            return (
              <IssueElementHighlight
                key={issueHighlight.token}
                panel={target}
                gid={issueHighlight.gid}
                t={t}
              />
            )
          }
          const box = toScreen(target, t)
          return (
            <rect
              key={issueHighlight.token}
              data-issue-highlight={issueHighlight.objectId}
              x={box.x - 3}
              y={box.y - 3}
              width={box.w + 6}
              height={box.h + 6}
              rx={2}
              fill="none"
              stroke={SEL}
              strokeWidth={2}
              style={DASH}
              // 舞台灯（`IssueSpotlight`）的光圈锚点：动效开着时不画出来；reduced motion 下照旧显示
              className="motion-safe:invisible"
            />
          )
        })()}

      {/* 问题面板的悬停轮廓与画布等级标记：自己一个文件（`IssueOverlay`），这里只挂进来 */}
      <IssueOverlay objects={objects} t={t} />
      {/* 外部审阅的意见圆点：只在右栏「审阅」页签打开时画（ADR 0187） */}
      <ReviewOverlay objects={objects} t={t} />

      {/* hover 预示；线状与真实轮廓类对象沿自己的形状描示，不画对不上的包围盒 */}
      {hovered && <ObjectOutline obj={hovered} t={t} hover />}

      {/* 选择框；同上——形状对象只有沿真实轮廓的描示，没有矩形外框 */}
      {!cropTarget &&
        outlined.map((o) => (
          <ObjectOutline
            key={o.id}
            obj={o}
            t={t}
            dashed={o.id === editingTextId}
            primary={multi && o.id === primaryId}
            keyObject={multi && keyRef && o.id === primaryId}
          />
        ))}

      {/* 联合框：多选浮动栏与后续的新手提示都锚在这一个节点上（`data-multi-selection-bounds`），
          它的几何与浮动栏的落位算的是同一份 boundsOf + 同一个视口变换 */}
      {groupBounds && !cropTarget && (
        <rect
          data-multi-selection-bounds
          {...rectAttrs(toScreen(groupBounds, t))}
          fill="none"
          stroke={SEL}
          strokeWidth={1}
          strokeOpacity={0.45}
          style={DASH}
        />
      )}

      {/* 缩放手柄 + 线状对象端点（箭头 / 直线）：整组绕包围盒中心转到对象朝向 */}
      {single && !single.locked && !fastEditFigure && single.id !== anchorEditId && tool !== 'pen' && (
        <g
          transform={spinOf(single, toScreen(singleFrame ?? single, t))}
          // 手柄 / 命中带 / 端点不在 `[data-object-id]` 底下：右键它们要开**这个对象**的菜单，
          // 不能冒到 CanvasStage 被当成空白处（Codex #833）。它就是唯一的选中，选区不用动
          onContextMenu={(e) => onHandleContextMenu(e, single.id, editingTextId === single.id)}
        >
          <EdgeStrips
            box={toScreen(singleFrame ?? single, t)}
            dirs={dirsFor(single)}
            cursor={(dir) => cursorFor(dir, objectRotation(single))}
            onPointerDown={(e, dir) => startPanelHandleDrag(e, single.id, dir)}
          />
          {dirsFor(single).map((dir) => (
            <HandleMark
              key={dir}
              at={handlePos(toScreen(singleFrame ?? single, t), dir)}
              hook={{ 'data-handle': dir, 'data-edge-action': dir.length === 1 ? edgeAction : undefined }}
              cursor={cursorFor(dir, objectRotation(single))}
              onPointerDown={(e) => startPanelHandleDrag(e, single.id, dir)}
            />
          ))}
          {isLinear(single) && <LinearEndpoints obj={single} t={t} />}
          {isSegmentPath(single) && <SegmentEndpoints path={single} t={t} />}
        </g>
      )}

      {/* 文字标注的旋转柄（ADR 0163）：选框顶边中点外一枚圆点 + 一条短线，整组跟着对象一起转 */}
      {single && single.type === 'text' && !single.locked && !cropTarget && editingTextId !== single.id && (
        <g transform={spinOf(single, toScreen(singleFrame ?? single, t))} data-rotate-handle-group>
          <RotateKnob box={toScreen(singleFrame ?? single, t)} onPointerDown={(e) => startRotateDrag(e, single.id)} />
        </g>
      )}

      {/* 吸附线：满色实线 + 两端 × 帽（只在拖动中闪现；用户参考线是静止的 50%，见上） */}
      {snapXs.map((x, i) => (
        <SnapLine
          key={`sx-${i}`}
          axis="x"
          a={{ x: mmToViewX(x, t) + 0.5, y: pageBox.y - 24 }}
          b={{ x: mmToViewX(x, t) + 0.5, y: pageBox.y + pageBox.h + 24 }}
        />
      ))}
      {snapYs.map((y, i) => (
        <SnapLine
          key={`sy-${i}`}
          axis="y"
          a={{ x: pageBox.x - 24, y: mmToViewY(y, t) + 0.5 }}
          b={{ x: pageBox.x + pageBox.w + 24, y: mmToViewY(y, t) + 0.5 }}
        />
      ))}

      {/* 吸附反馈（ADR 0128 §四）：自身所属框虚线 + 吸上的那条边加粗；目标在别的图时对方元素也虚线框出 */}
      {/* 图内编辑态的反馈画在 ElementBoxes 里（选中框之上、手柄之下，否则同坐标的选中实线会盖住虚线框） */}
      {!elementPanel && snapFeedback.map((f, i) => <SnapFeedbackMark key={`sf-${i}`} f={f} t={t} />)}

      {/* 框选：实线框 + 极淡的底（它不是选中，是「正在圈」的范围；虚线只给暂定的东西） */}
      {marquee && (
        <rect
          data-marquee
          {...rectAttrs(toScreen(marquee, t))}
          fill={SEL}
          fillOpacity={0.06}
          stroke={SEL}
          strokeWidth={1}
          style={{ shapeRendering: 'crispEdges' }}
        />
      )}

      {/* 绘制预览：箭头 / 直线画最终那条线（含箭头帽），其余仍是虚线框 */}
      {draft &&
        (draft.start && draft.end ? (
          <DraftLinePreview draft={draft} t={t} />
        ) : (
          <rect
            {...rectAttrs(toScreen(draft, t))}
            fill="none"
            stroke={SEL}
            strokeWidth={1}
            style={DASH}
          />
        ))}

      {/* 自由路径：锚点编辑的锚点与手柄、钢笔画到一半的草稿（预览平面） */}
      <AnchorEdit t={t} />
      <AnchorMarquee t={t} />
      <PenDraft t={t} />
      {/* 实时圆角的圆点、渐变柄（ADR 0185 M3 第二批 / ADR 0186 第二期）：渐变柄在最上面，与圆角点重叠时先拿到指针 */}
      <LiveCorners t={t} />
      <GradientHandles t={t} />
      <PathTextHandles t={t} />
      {/* 形状生成器（⇧M）开着时的区域：盖在最上面 */}
      <ShapeBuilderOverlay t={t} />

      {cropTarget && cropTarget.type === 'panel' && <CropFrame obj={cropTarget} t={t} />}

      {elementPanel?.type === 'panel' && <ElementBoxes panel={elementPanel} t={t} />}
      {linePanelIds.map((id) => {
        const p = objects.find((o) => o.id === id)
        return p?.type === 'panel' ? <PreviewLines key={id} panel={p} t={t} /> : null
      })}
    </svg>
  )
}

/**
 * 箭头 / 直线的拖画预览：中心保持新对象的颜色与几何，外加仅在拖画期间出现的
 * 选区色描边，使它在纸外的深色画布上也可见。描边不进入文档。
 */
function DraftLinePreview({
  draft,
  t,
}: {
  draft: { tool: string; start?: { x: number; y: number }; end?: { x: number; y: number } }
  t: ViewTransform
}) {
  const a = { x: mmToViewX(draft.start!.x, t), y: mmToViewY(draft.start!.y, t) }
  const b = { x: mmToViewX(draft.end!.x, t), y: mmToViewY(draft.end!.y, t) }
  const sw = Math.max(mmToPx(MM_PER_PT, t), 0.5) // 新对象默认 strokePt=1
  // 预览即成品：画的是新对象自己的颜色（文档数据，不是界面色），与 startDraw 落对象同一个常量
  const color = DRAW_COLOR
  const dx = b.x - a.x
  const dy = b.y - a.y
  const len = Math.hypot(dx, dy) || 1
  const ux = dx / len
  const uy = dy / len
  const isArrow = draft.tool === 'arrow'
  const headLen = sw * 4
  const headHalf = sw * 1.7
  const trim = isArrow ? headLen * 0.75 : 0
  const p2 = { x: b.x - ux * trim, y: b.y - uy * trim }
  return (
    <g data-draft-line-preview>
      <line
        data-draft-outline="line"
        x1={a.x}
        y1={a.y}
        x2={p2.x}
        y2={p2.y}
        stroke={SEL}
        strokeWidth={sw + 3}
        strokeLinecap="round"
      />
      {isArrow && len > headLen && (
        <polygon
          data-draft-outline="head"
          points={`${b.x},${b.y} ${b.x - ux * headLen + -uy * headHalf},${b.y - uy * headLen + ux * headHalf} ${b.x - ux * headLen - -uy * headHalf},${b.y - uy * headLen - ux * headHalf}`}
          fill={SEL}
          stroke={SEL}
          strokeWidth={3}
          strokeLinejoin="round"
        />
      )}
      <line
        data-draft-content="line"
        x1={a.x}
        y1={a.y}
        x2={p2.x}
        y2={p2.y}
        stroke={color}
        strokeWidth={sw}
        strokeLinecap="round"
      />
      {isArrow && len > headLen && (
        <polygon
          data-draft-content="head"
          points={`${b.x},${b.y} ${b.x - ux * headLen + -uy * headHalf},${b.y - uy * headLen + ux * headHalf} ${b.x - ux * headLen - -uy * headHalf},${b.y - uy * headLen - ux * headHalf}`}
          fill={color}
        />
      )}
    </g>
  )
}

function rectAttrs(box: Box) {
  // 半像素偏移让 1px 描边落在像素网格上
  return {
    x: Math.round(box.x) + 0.5,
    y: Math.round(box.y) + 0.5,
    width: Math.max(Math.round(box.w) - 1, 1),
    height: Math.max(Math.round(box.h) - 1, 1),
  }
}

/**
 * 画布对象的 hover / 选中描示：**能沿真实形状描的一律沿真实形状描**。
 *
 * * 箭头 / 直线 → 沿端点的一条线（`LinearOutline`）；
 * * 椭圆 / 三角 / 菱形 / 多边形 / 大括号 → 沿真实轮廓（与 ShapeView、
 *   命中层共用 `shapeOutline`，三处同一份几何）；
 * * 其余（矩形、文字、面板）→ 包围盒矩形，那本来就是它们的形状。
 *
 * 为什么较真：一个三角形选中时显示成矩形，用户既认不出选中的是哪一个，
 * 也会以为那三个空白角属于它——而命中层已经不认那些角了，两边说法不一。
 */
function ObjectOutline({
  obj,
  t,
  hover,
  dashed,
  primary,
  keyObject,
}: {
  obj: CanvasObject
  t: ViewTransform
  /** 关键对象（ADR 0185 M6）：再粗一档（3px），挂 `data-key-object`——对齐 / 间距以它为准 */
  keyObject?: boolean
  /** 悬停预示：描边按 `--sel-hover-opacity` 淡一档 */
  hover?: boolean
  dashed?: boolean
  /** 多选里的主选：轮廓 2px（其余 1px），并挂 `data-primary-selection` 锚点 */
  primary?: boolean
}) {
  if (isLinear(obj)) return <LinearOutline obj={obj} t={t} hover={hover} primary={primary} />
  // 路径文字：框把字也包进去（离线以后字常伸出路径的框，ADR 0190）
  const box = toScreen(obj.type === 'pathText' ? pathTextFrame(obj) : obj, t)
  const strokeWidth = keyObject ? 3 : primary ? 2 : 1
  const anchor = {
    ...(primary ? { 'data-primary-selection': obj.id } : {}),
    ...(keyObject ? { 'data-key-object': obj.id } : {}),
  }
  const outline =
    obj.type === 'path'
      ? pathOutline(obj, box.w, box.h, Math.max(mmToPx(obj.strokePt * MM_PER_PT, t), 0.05))
      : obj.type === 'shape' && PATH_HIT_SHAPES.has(obj.shape)
      ? outlineOf(obj, box.w, box.h, shapeInset(obj, Math.max(mmToPx(obj.strokePt * MM_PER_PT, t), 0.05)))
      : null
  if (!outline) {
    return (
      <rect
        {...anchor}
        data-selected-panel-outline={obj.type === 'panel' && !hover ? obj.id : undefined}
        {...rectAttrs(box)}
        transform={spinOf(obj, box)}
        fill="none"
        stroke={SEL}
        strokeWidth={strokeWidth}
        style={{ ...(hover ? HOVER : {}), ...(dashed ? DASH : {}), shapeRendering: 'crispEdges' }}
      />
    )
  }
  const common = {
    fill: 'none' as const,
    stroke: SEL,
    strokeWidth,
    strokeLinejoin: 'round' as const,
    style: hover ? HOVER : undefined,
  }
  // 轮廓算在对象自己的局部坐标里，先平移到包围盒左上角，再由 spin 转到朝向
  // （SVG 的 transform 列表从左往右应用，所以 rotate 写在 translate 前面）
  return (
    <g {...anchor} transform={`${spinOf(obj, box) ?? ''} translate(${box.x},${box.y})`.trim()}>
      {outline.kind === 'ellipse' ? (
        <ellipse cx={outline.cx} cy={outline.cy} rx={outline.rx} ry={outline.ry} {...common} />
      ) : outline.kind === 'poly' ? (
        <polygon points={outline.points.map(([x, y]) => `${x},${y}`).join(' ')} {...common} />
      ) : (
        <path d={outline.d} {...common} />
      )}
    </g>
  )
}

/**
 * 箭头 / 直线的 hover / 选中描示：一条沿真实端点的细线（代替包围盒矩形——
 * 斜线的包围盒是一大块与线对不上的矩形，Illustrator 语义是描线本身）。
 * 端点为未旋转包围盒比例坐标，旋转由与选择框同一套 spinOf 处理。
 */
function LinearOutline({
  obj,
  t,
  hover,
  primary,
}: {
  obj: LinearObject
  t: ViewTransform
  hover?: boolean
  primary?: boolean
}) {
  const ends = lineEndpoints(obj)
  const box = toScreen(obj, t)
  return (
    <line
      {...(primary ? { 'data-primary-selection': obj.id } : {})}
      x1={box.x + ends.start.rx * box.w}
      y1={box.y + ends.start.ry * box.h}
      x2={box.x + ends.end.rx * box.w}
      y2={box.y + ends.end.ry * box.h}
      transform={spinOf(obj, box)}
      stroke={SEL}
      strokeWidth={primary ? 2.5 : 1.5}
      strokeLinecap="round"
      style={hover ? HOVER : undefined}
    />
  )
}

/**
 * 箭头 / 直线的两个端点圆圈：抓着它掰方向（这两类对象没有缩放手柄）。
 * 端点是未旋转包围盒里的比例坐标，转到对象朝向由外层那个 spin 组负责。
 */
function LinearEndpoints({ obj, t }: { obj: LinearObject; t: ViewTransform }) {
  const ends = lineEndpoints(obj)
  const pts: { key: 'start' | 'end'; x: number; y: number }[] = [
    {
      key: 'start',
      x: mmToViewX(obj.x + ends.start.rx * obj.w, t),
      y: mmToViewY(obj.y + ends.start.ry * obj.h, t),
    },
    {
      key: 'end',
      x: mmToViewX(obj.x + ends.end.rx * obj.w, t),
      y: mmToViewY(obj.y + ends.end.ry * obj.h, t),
    },
  ]
  return (
    <>
      {pts.map((p) => (
        <EndpointDot key={p.key} hook={{ 'data-endpoint': p.key }} x={p.x} y={p.y} onPointerDown={(e) => startEndpointDrag(e, obj.id, p.key)} />
      ))}
    </>
  )
}

/** 端点圆形手柄（画法唯一一份：箭头 / 直线与线段路径共用） */
function EndpointDot({
  x,
  y,
  hook,
  onPointerDown,
}: {
  x: number
  y: number
  hook: Record<`data-${string}`, string>
  onPointerDown: (e: React.PointerEvent) => void
}) {
  return (
    <circle
      {...hook}
      cx={x}
      cy={y}
      r={4.5}
      stroke={SEL}
      strokeWidth={1}
      style={{ fill: 'var(--handle-fill)', pointerEvents: 'all', cursor: 'crosshair' }}
      onPointerDown={onPointerDown}
    />
  )
}

/**
 * 线段路径（单个开放子路径、两个锚点，`isSegmentPath`）的两个端点圆圈：与箭头 / 直线同一套（`EndpointDot`），
 * 拖 = 只移动这一个锚点（`startSegmentEndpointDrag`）。方块手柄留给锚点编辑。在外层 spin 组里（锚点在未旋转空间）。
 */
function SegmentEndpoints({ path, t }: { path: PathObject; t: ViewTransform }) {
  const nodes = pathToMm(path)[0]?.nodes ?? []
  return (
    <>
      {nodes.map((n, i) => (
        <EndpointDot
          key={i}
          hook={{ 'data-segment-endpoint': String(i) }}
          x={mmToViewX(n.p[0], t)}
          y={mmToViewY(n.p[1], t)}
          onPointerDown={(e) => startSegmentEndpointDrag(e, path, i)}
        />
      ))}
    </>
  )
}

/**
 * 裁剪模式：框外压暗（`--color-scrim`），框内可拖动改取景位置；四角是 L 形角标、四边中点是短横杠
 * （2026-10-07 设计审计 §10.1：此前八个白方块，看起来与对象缩放手柄是同一件事）。角标与横杠画在
 * `--handle-fill` 上，命中区是盖在上面的 16px 透明方块。
 */
function CropFrame({ obj, t }: { obj: CanvasObject; t: ViewTransform }) {
  const box = toScreen(obj, t)
  const viewW = useViewportStore((s) => s.viewW)
  const viewH = useViewportStore((s) => s.viewH)
  const ink = 'var(--handle-fill)'

  return (
    <>
      <path
        d={`M0,0 H${viewW} V${viewH} H0 Z M${box.x},${box.y} V${box.y + box.h} H${box.x + box.w} V${box.y} Z`}
        fillRule="evenodd"
        style={{ fill: 'var(--color-scrim)', pointerEvents: 'all' }}
      />
      <rect
        {...rectAttrs(box)}
        fill="transparent"
        strokeWidth={1}
        style={{ stroke: ink, pointerEvents: 'all', cursor: 'move', shapeRendering: 'crispEdges' }}
        onPointerDown={(e) => startCropDrag(e, obj.id, 'move')}
      />
      {/* 三分线 */}
      {[1, 2].map((i) => (
        <Fragment key={i}>
          <line
            x1={box.x + (box.w * i) / 3}
            y1={box.y}
            x2={box.x + (box.w * i) / 3}
            y2={box.y + box.h}
            strokeOpacity={0.35}
            strokeWidth={1}
            style={{ stroke: ink }}
          />
          <line
            x1={box.x}
            y1={box.y + (box.h * i) / 3}
            x2={box.x + box.w}
            y2={box.y + (box.h * i) / 3}
            strokeOpacity={0.35}
            strokeWidth={1}
            style={{ stroke: ink }}
          />
        </Fragment>
      ))}
      {ALL_DIRS.map((dir) => {
        const p = handlePos(box, dir)
        return (
          <Fragment key={dir}>
            <path
              data-crop-mark={dir}
              d={cropMarkPath(dir, p)}
              fill="none"
              strokeWidth={3}
              strokeLinecap="square"
              style={{ stroke: ink, pointerEvents: 'none' }}
            />
            <rect
              data-crop-handle={dir}
              x={p.x - HANDLE_HIT / 2}
              y={p.y - HANDLE_HIT / 2}
              width={HANDLE_HIT}
              height={HANDLE_HIT}
              fill="transparent"
              style={{ pointerEvents: 'all', cursor: CURSORS[dir] }}
              onPointerDown={(e) => startCropDrag(e, obj.id, dir)}
            />
          </Fragment>
        )
      })}
    </>
  )
}

/** 角标长 12px（落在框里面那一侧）、边中点横杠长 16px；坐标是框上的那个点 */
const CROP_MARK = 12
function cropMarkPath(dir: ResizeDir, p: { x: number; y: number }): string {
  const L = CROP_MARK
  if (dir === 'n' || dir === 's') return `M${p.x - 8},${p.y} H${p.x + 8}`
  if (dir === 'e' || dir === 'w') return `M${p.x},${p.y - 8} V${p.y + 8}`
  // 角：两条腿伸向框内
  const dx = dir.includes('w') ? L : -L
  const dy = dir.includes('n') ? L : -L
  return `M${p.x + dx},${p.y} H${p.x} V${p.y + dy}`
}

interface Resolved {
  key: string
  target: ManifestElement
  /** 真实路径（已跟随乐观位移）；没有就退回 box */
  geom: ElementGeometry | null
  box: Box
}

/**
 * 图内元素的 hover / 选中框；拖动时跟随乐观位移。
 *
 * **只画在几何权威上**（issue #131）：退回来的那份 manifest 是上一版（甚至
 * 同文件另一个副本）的墨迹框，照它画出来的选择框会停在元素早就不在的地方
 * ——用户看到的是「框和图对不上、框还能拖」。权威没就位就一个框都不画，
 * selectedGids 照旧留着，等精确 manifest 回来框自己复位。
 */
/**
 * 拖形状时只有一端跟着走的箭头的虚线（形状变了，SVG 平移会骗人）。它是**预览平面**
 * 的一部分（`svgPreviewStore.previewLine`），与 SVG 平移预览同层、同一套收尾，
 * 所以**不挂在几何权威的闸门后面**：松手提交后 overrides 已变、新渲染没回来的那段
 * 时间 `useExactPanelManifest` 是 null，ElementBoxes 整个不画——虚线若在里面，慢图上
 * 旧箭头就先露出来（#553 评审）。换算只用面板与视口，不读 manifest。
 * 同理**也不挂在图内编辑态上**：那段时间里点一下别的对象，`elementPanelId` 就清掉了，
 * 而预览账本还在；哪块面板要画，按 `usePreviewLinePanels` 的账本定。
 */
function PreviewLines({ panel, t }: { panel: PanelObject; t: ViewTransform }) {
  const lines = usePreviewLines(panel.id)
  if (!lines.size) return null
  const full = panelFullRect(panel)
  const panelBox = toScreen(panel, t)
  // 与 PanelView 画这张图同一个变换（先翻转再旋转，`canvas/elementGeometry`）
  const spin = elementOverlayTransform(panel, panelBox)
  const toPoint = (p: [number, number]) => {
    const b = toScreen({ x: full.x + p[0] * full.w, y: full.y + p[1] * full.h, w: 0, h: 0 }, t)
    return { x: b.x, y: b.y }
  }
  return (
    <g transform={spin}>
      {[...lines].map(([gid, c]) => (
        <line
          key={gid}
          data-carried-arrow={gid}
          x1={toPoint(c.a).x}
          y1={toPoint(c.a).y}
          x2={toPoint(c.b).x}
          y2={toPoint(c.b).y}
          stroke="var(--color-sel)"
          strokeWidth={1}
          style={DASH}
        />
      ))}
    </g>
  )
}

function ElementBoxes({ panel, t }: { panel: PanelObject; t: ViewTransform }) {
  // 换图解码那几帧不画框与手柄（画面上还是旧图），见 store/mountedSvgStore
  const manifest = useDisplayedExactManifest(panel)
  const hoverGid = useInteractionStore((s) => s.hoverGid)
  const gidDrag = useInteractionStore((s) => s.gidDrag)
  const preview = useInteractionStore((s) => s.elementPreview)
  const arrowPreview = useInteractionStore((s) => s.arrowPreview)
  const linePreview = useInteractionStore((s) => s.linePreview)
  const snapFeedback = useInteractionStore((s) => s.snapFeedback)
  const selectedGids = useUiStore((s) => s.selectedGids)
  const selectedGid = selectedGids.at(-1) ?? null
  if (!manifest) return null

  const full = panelFullRect(panel)
  const toBox = (r: Rect4) =>
    toScreen({ x: full.x + r[0] * full.w, y: full.y + r[1] * full.h, w: r[2] * full.w, h: r[3] * full.h }, t)
  const toDraggedBox = (gid: string, r: Rect4) => toBox([
    r[0] + (gidDrag?.gid === gid ? gidDrag.dfx : 0),
    r[1] + (gidDrag?.gid === gid ? gidDrag.dfy : 0),
    r[2], r[3],
  ])
  /**
   * 元素的框一律画在它的几何落点上：位图没有自己的几何属性，
   * 拖它动的是宿主子图，框也就该是宿主子图的 bbox（与单选时一致）。
   */
  const resolve = (gid: string) => {
    const el = manifest.elements.find((e) => e.gid === gid)
    if (!el || el.gid === 'figure') return null
    const target = geomTarget(manifest, el)
    const box = preview?.boxes[target.gid] ?? target.bbox
    const dx = gidDrag?.gid === target.gid ? gidDrag.dfx : 0
    const dy = gidDrag?.gid === target.gid ? gidDrag.dfy : 0
    // 真实路径跟着同一个乐观位移走——只挪框不挪路径的话，拖动中框与轮廓
    // 会分家（松手权威渲染回来才对上，中间那一段全是错的）
    // 改框大小时真实圆角仍由引擎重建：目标矩形接管描示，不把旧路径留在新手柄里面。
    const resizingPatch = preview?.resizingGid === target.gid
    const geom = target.geometry && !resizingPatch ? translateGeom(target.geometry, dx, dy) : null
    return { key: target.gid, target, geom, box: toDraggedBox(target.gid, box) }
  }

  // 所有选中元素画同一种框；位图与宿主子图落在同一个几何目标上，只画一次
  const picked = new Map<string, Resolved>()
  for (const gid of selectedGids) {
    const r = resolve(gid)
    if (r) picked.set(r.key, r)
  }
  const hovered = hoverGid ? resolve(hoverGid) : null
  const hover = hovered && !picked.has(hovered.key) ? hovered : null
  const panelBox = toScreen(panel, t)
  const primary = selectedGid ? resolve(selectedGid) : null
  const layout = { width: mmToWorld(full.w), height: mmToWorld(full.h) }
  // 内容坐标系里算好的框，整组绕包围盒中心翻转、转到面板当前的样子——与 PanelView 画这张图同一个变换
  // （`canvas/elementGeometry`）；只转不翻的话，翻转面板上的框停在元素的镜像位置（#832 / #833 评审）
  const spin = elementOverlayTransform(panel, panelBox)
  // 手柄与命中层同一道闸：这一下按下之前捕获阶段刚提交了方向键微调，闭包里的 panel /
  // 包围框已经过期——吞掉，不拿旧基线起手（清单见 guardStale）
  const guarded = (start: (e: React.PointerEvent) => void) => guardStale(panel, start)
  // 手柄按内容坐标摆、跟着整组翻转 / 旋转到画面上：光标按它在**画面上**的方位给（翻转面板上内容的东北角画在
  // 西北，光标还按东北给就是斜反了）
  const handleCursor = (dir: ResizeDir) => cursorFor(contentDirOnPage(panel, dir), 0)
  // 多选且全是子图 → 组包围框接管手柄，成组缩放
  const group = resolveGroup(panel, manifest, selectedGids)
  // 选中的是一个真实的组（从元素树选的，`Manifest.groups`）：组框之外，成员各描一道
  // 细虚线，看得出「这一框里是哪几个」；成员有落位不归 Tavotto 管、组不能整体变换时
  // （`resizable: false`）没有手柄，只画引擎给的组框
  const selectedModelGroups = (manifest.groups ?? []).filter((g) => selectedGids.includes(g.gid))
  const memberBoxes = selectedModelGroups
    .flatMap((g) => g.members)
    .map((g) => resolve(g))
    .filter((r): r is NonNullable<typeof r> => !!r)
  const groupBox = group
    ? toBox(preview?.group ?? group.box)
    : selectedModelGroups.length === 1 && selectedGids.length === 1
      ? toBox(selectedModelGroups[0].bbox)
      : null
  // 单选子图仍是它自己的八个手柄
  const axesBox = !groupBox && primary?.target.resizable ? primary.box : null
  const patchBounds = !groupBox && selectedGids.length === 1 && primary
    ? patchBoundsOf(primary.target)
    : null
  const patchBox = patchBounds && primary
    ? toDraggedBox(primary.key, preview?.boxes[primary.key] ?? patchBounds)
    : null
  // 单选图例 → 四个角手柄，整体缩放（对角不动，见 startLegendScale）
  const legendBox =
    !groupBox &&
    selectedGids.length === 1 &&
    primary?.target.role === 'legend' &&
    primary.target.drag_prop === 'loc_frac' &&
    legendScaleBases(panel, primary.target).length > 0
      ? primary.box
      : null
  // 单选图内独立箭头 → 两个端点手柄（画布原生箭头的同款交互）
  const arrowEl = !groupBox && primary?.target.arrow_endpoints ? primary.target : null
  const arrowPts = arrowEl ? arrowEndpointsOf(panel, arrowEl) : null
  // 单选可逐段编辑的线（引线）→ 每个顶点一个方块手柄；拖段由命中层按下分派（PanelView）
  const lineEl = !groupBox && primary?.target.line_points && primary.target.draggable ? primary.target : null
  const linePts = lineEl ? linePointsOf(panel, lineEl) : null
  const linePreviewPts = lineEl && linePreview?.gid === lineEl.gid ? linePreview.pts : null
  const toPoint = (p: [number, number]) => {
    const b = toBox([p[0], p[1], 0, 0])
    return { x: b.x, y: b.y }
  }

  /**
   * 图内独立箭头的 hover / 选中描示：沿真实端点画线（画布箭头 LinearOutline 的
   * 同款语义）——斜线的 bbox 是一大块与线对不上的矩形，不画它。
   * 整体拖动跟随乐观位移；拖单端点时下方的虚线预览（arrowPreview）接管，这里不画。
   */
  const arrowOutline = (target: ManifestElement, hover?: boolean) => {
    const pts = arrowEndpointsOf(panel, target)
    if (!pts || arrowPreview?.gid === target.gid) return null
    const dx = gidDrag?.gid === target.gid ? gidDrag.dfx : 0
    const dy = gidDrag?.gid === target.gid ? gidDrag.dfy : 0
    const a = toPoint([pts[0][0] + dx, pts[0][1] + dy])
    const b = toPoint([pts[1][0] + dx, pts[1][1] + dy])
    return (
      <line
        x1={a.x}
        y1={a.y}
        x2={b.x}
        y2={b.y}
        stroke="var(--color-sel)"
        strokeWidth={1.5}
        strokeLinecap="round"
        style={hover ? HOVER : undefined}
      />
    )
  }

  return (
    <>
      {/* 编辑态的面板轮廓，提示「现在在图内」 */}
      <rect
        {...rectAttrs(panelBox)}
        fill="none"
        stroke="var(--color-sel)"
        strokeWidth={1}
        strokeOpacity={0.7}
        style={DASH}
      />
      <g
        transform={spin}
        // 元素 / 组框的手柄与命中带：右键开选中元素的菜单（与 PanelView 的右键同一个弹层），
        // 不冒到 CanvasStage 被当成空白处（Codex #833）。选中的已在 selectedGids 里，不动选区
        onContextMenu={guardStale(panel, (e: React.MouseEvent) => {
          e.preventDefault()
          e.stopPropagation()
          if (selectedGid) openQuickEdit({ kind: 'element', panelId: panel.id, gid: selectedGid }, e)
        })}
      >
        {/* 选中与悬停都只描边、不着色（2026-10-07 设计审计 §10.1）。`data-element-box` 是框的稳定钩子
            （此前用例认的是 6% 底色那个 `fill-opacity` 属性——底色一撤就认不出了） */}
        {hover &&
          (hover.target.arrow_endpoints ? (
            arrowOutline(hover.target, true)
          ) : hover.geom ? (
            <GeometryOutline id={`hov-${panel.id}`} geom={hover.geom} toPoint={toPoint} hover />
          ) : (
            <rect
              data-element-box="hover"
              {...rectAttrs(hover.box)}
              fill="none"
              stroke="var(--color-sel)"
              strokeWidth={1}
              style={HOVER}
            />
          ))}
        {[...picked].map(([key, r]) =>
          r.target.arrow_endpoints ? (
            <Fragment key={key}>{arrowOutline(r.target)}</Fragment>
          ) : r.geom ? (
            // 拖引线的一段时，下方的虚线折线（linePreview）接管选中描示
            linePreview?.gid === r.target.gid ? null : (
              <GeometryOutline key={key} id={`sel-${panel.id}-${key}`} geom={r.geom}
                toPoint={toPoint} />
            )
          ) : (
            <rect
              key={key}
              data-element-box="selected"
              {...rectAttrs(r.box)}
              fill="none"
              stroke="var(--color-sel)"
              strokeWidth={1}
            />
          ),
        )}

        {/* 吸附反馈：在选中框之上、手柄之下 */}
        {snapFeedback.map((f, i) => (
          <SnapFeedbackMark key={`sf-${i}`} f={f} t={t} />
        ))}

        {memberBoxes.map((r) => (
          <rect
            key={`member-${r.key}`}
            {...rectAttrs(r.box)}
            fill="none"
            stroke="var(--color-sel)"
            strokeWidth={1}
            strokeOpacity={0.5}
            style={DASH}
          />
        ))}

        {/* 组包围框：只有细虚线 + 手柄，不加底色，与单元素选中框区分 */}
        {groupBox && (
          <rect
            data-element-group-box
            {...rectAttrs(groupBox)}
            fill="none"
            stroke="var(--color-sel)"
            strokeWidth={1}
            style={DASH}
          />
        )}

        {groupBox && group && (
          <EdgeStrips
            box={groupBox}
            dirs={ALL_DIRS}
            cursor={handleCursor}
            onPointerDown={(e, dir) => guarded((ev) => startGroupResize(ev, panel, group, layout, dir))(e)}
          />
        )}
        {groupBox &&
          group &&
          ALL_DIRS.map((dir) => (
            <Handle
              key={dir}
              box={groupBox}
              dir={dir}
              cursor={handleCursor(dir)}
              onPointerDown={guarded((e) => startGroupResize(e, panel, group, layout, dir))}
            />
          ))}

        {axesBox && primary && (
          <EdgeStrips
            box={axesBox}
            dirs={ALL_DIRS}
            cursor={handleCursor}
            onPointerDown={(e, dir) => guarded((ev) => startAxesDrag(ev, panel, primary.target, layout, dir))(e)}
          />
        )}
        {axesBox &&
          primary &&
          ALL_DIRS.map((dir) => (
            <Handle
              key={dir}
              box={axesBox}
              dir={dir}
              cursor={handleCursor(dir)}
              onPointerDown={guarded((e) => startAxesDrag(e, panel, primary.target, layout, dir))}
            />
          ))}

        {patchBox && primary && (
          <EdgeStrips
            box={patchBox}
            dirs={ALL_DIRS}
            cursor={handleCursor}
            onPointerDown={(e, dir) => guarded((ev) => startPatchResize(ev, panel, primary.target, layout, dir))(e)}
          />
        )}
        {patchBox && primary && ALL_DIRS.map((dir) => (
          <Handle
            key={dir}
            box={patchBox}
            dir={dir}
            cursor={handleCursor(dir)}
            data-patch-resize={dir}
            onPointerDown={guarded((e) => startPatchResize(e, panel, primary.target, layout, dir))}
          />
        ))}

        {legendBox &&
          primary &&
          LEGEND_CORNERS.map((dir) => (
            <Handle
              key={dir}
              box={legendBox}
              dir={dir}
              cursor={handleCursor(dir)}
              data-legend-scale={dir}
              onPointerDown={guarded((e) => startLegendScale(e, panel, primary.target, layout, dir))}
            />
          ))}

        {lineEl && linePts && (
          <>
            {linePreviewPts && (
              <polyline
                data-line-preview
                points={linePreviewPts.map((p) => {
                  const pt = toPoint(p)
                  return `${pt.x},${pt.y}`
                }).join(' ')}
                fill="none"
                stroke="var(--color-sel)"
                strokeWidth={1}
                style={DASH}
              />
            )}
            {(linePreviewPts ?? linePts).map((p, i) => {
              const shifted: [number, number] =
                gidDrag?.gid === lineEl.gid ? [p[0] + gidDrag.dfx, p[1] + gidDrag.dfy] : [p[0], p[1]]
              const pt = toPoint(shifted)
              const s = 7
              return (
                <rect
                  key={i}
                  data-line-vertex={i}
                  x={pt.x - s / 2}
                  y={pt.y - s / 2}
                  width={s}
                  height={s}
                  stroke="var(--color-sel)"
                  strokeWidth={1}
                  style={{ fill: 'var(--handle-fill)', pointerEvents: 'all', cursor: 'crosshair' }}
                  onPointerDown={guarded((e) =>
                    startLineEdit(e, panel, lineEl, layout, { kind: 'vertex', index: i }),
                  )}
                  // 双击拐点 = 删掉它（至少留两个点）；不冒到命中层，免得又在原处加回一个
                  onDoubleClick={guardStale(panel, (e: React.MouseEvent) => {
                    e.stopPropagation()
                    removeLineBend(panel, lineEl, i)
                  })}
                />
              )
            })}
          </>
        )}

        {arrowEl && arrowPts && (
          <>
            {arrowPreview?.gid === arrowEl.gid && (
              <line
                x1={toPoint(arrowPreview.a).x}
                y1={toPoint(arrowPreview.a).y}
                x2={toPoint(arrowPreview.b).x}
                y2={toPoint(arrowPreview.b).y}
                stroke="var(--color-sel)"
                strokeWidth={1}
                style={DASH}
              />
            )}
            {(
              [
                ['start', arrowPreview?.gid === arrowEl.gid ? arrowPreview.a : arrowPts[0]],
                ['end', arrowPreview?.gid === arrowEl.gid ? arrowPreview.b : arrowPts[1]],
              ] as const
            ).map(([key, p]) => {
              const shifted: [number, number] =
                gidDrag?.gid === arrowEl.gid
                  ? [p[0] + gidDrag.dfx, p[1] + gidDrag.dfy]
                  : [p[0], p[1]]
              const pt = toPoint(shifted)
              return (
                <circle
                  key={key}
                  data-arrow-endpoint={key}
                  cx={pt.x}
                  cy={pt.y}
                  r={4.5}
                  stroke="var(--color-sel)"
                  strokeWidth={1}
                  style={{ fill: 'var(--handle-fill)', pointerEvents: 'all', cursor: 'crosshair' }}
                  onPointerDown={guarded((e) => startArrowDrag(e, panel, arrowEl, layout, key))}
                />
              )
            })}
          </>
        )}
      </g>
    </>
  )
}

/**
 * 对象缩放手柄 / 沿边命中带 / 线状端点上的右键 = 右键这个对象（`ObjectView.onContextMenu` 的同一个菜单）。
 * 正在改字时与 ObjectView 一样留给浏览器自己的菜单——只是不让它冒到画布去开版面菜单。
 */
function onHandleContextMenu(e: React.MouseEvent, id: string, editing: boolean) {
  e.stopPropagation()
  if (editing) return
  e.preventDefault()
  openQuickEdit({ kind: 'object', id }, e)
}

/** 图例整体缩放只给四个角：等比缩放，边上的手柄没有意义 */
const LEGEND_CORNERS = ['nw', 'ne', 'sw', 'se'] as const

/** 图内元素 / 组包围框的缩放手柄 */
function Handle({
  box,
  dir,
  onPointerDown,
  cursor,
  'data-legend-scale': legendScale,
  'data-patch-resize': patchResize,
}: {
  box: Box
  dir: ResizeDir
  onPointerDown: (e: React.PointerEvent) => void
  /** 画面上的光标（翻转 / 旋转面板上与 `dir` 不同，见 ElementBoxes 的 `handleCursor`） */
  cursor: string
  'data-legend-scale'?: string
  'data-patch-resize'?: string
}) {
  return (
    <HandleMark
      at={handlePos(box, dir)}
      hook={{ 'data-element-handle': dir, 'data-legend-scale': legendScale, 'data-patch-resize': patchResize }}
      cursor={cursor}
      onPointerDown={onPointerDown}
    />
  )
}

/**
 * 一枚缩放手柄：8px 的方块（`--handle-fill` 底、sel 描边）只负责被看见；盖在上面的 16px 透明方块负责被点中
 * ——2026-10-07 设计审计 §10.1：此前 7px 的方块同时是视觉与命中区，触控板上要瞄半天。稳定钩子（`data-handle` /
 * `data-element-handle`）挂在命中那一层上：它的中心就是手柄的位置。
 */
/** 旋转圆点：画一枚、命中一枚（命中区大于圆点）；短线只画不吃指针 */
function RotateKnob({
  box,
  onPointerDown,
}: {
  box: Box
  onPointerDown: (e: React.PointerEvent) => void
}) {
  const cx = box.x + box.w / 2
  const cy = box.y - ROTATE_KNOB_GAP
  return (
    <>
      <line
        x1={cx}
        y1={box.y}
        x2={cx}
        y2={cy}
        stroke={SEL}
        strokeWidth={1}
        style={{ pointerEvents: 'none' }}
      />
      <circle
        cx={cx}
        cy={cy}
        r={4.5}
        stroke={SEL}
        strokeWidth={1}
        style={{ fill: 'var(--handle-fill)', pointerEvents: 'none' }}
      />
      <circle
        data-rotate-handle
        cx={cx}
        cy={cy}
        r={HANDLE_HIT / 2}
        fill="transparent"
        style={{ pointerEvents: 'all', cursor: 'grab' }}
        onPointerDown={onPointerDown}
      />
    </>
  )
}

function HandleMark({
  at,
  hook,
  cursor,
  onPointerDown,
}: {
  at: { x: number; y: number }
  hook: Record<`data-${string}`, string | undefined>
  cursor: string
  onPointerDown: (e: React.PointerEvent) => void
}) {
  return (
    <>
      <rect
        x={Math.round(at.x - HANDLE / 2) + 0.5}
        y={Math.round(at.y - HANDLE / 2) + 0.5}
        width={HANDLE - 1}
        height={HANDLE - 1}
        stroke={SEL}
        strokeWidth={1}
        style={{ fill: 'var(--handle-fill)', pointerEvents: 'none' }}
      />
      <rect
        {...hook}
        x={at.x - HANDLE_HIT / 2}
        y={at.y - HANDLE_HIT / 2}
        width={HANDLE_HIT}
        height={HANDLE_HIT}
        fill="transparent"
        style={{ pointerEvents: 'all', cursor }}
        onPointerDown={onPointerDown}
      />
    </>
  )
}

/**
 * 沿边的命中带：整条边（除去两端手柄占的那 16px）都能按下去改那一边的尺寸，不必瞄准边中点的那枚手柄
 * （2026-10-07 设计审计 §10.1）。只给这个对象真有的那几条边（`dirs` 里的 n / s / e / w）；透明、不画任何东西。
 */
function EdgeStrips({
  box,
  dirs,
  cursor,
  onPointerDown,
}: {
  box: Box
  dirs: readonly ResizeDir[]
  cursor: (dir: ResizeDir) => string
  onPointerDown: (e: React.PointerEvent, dir: ResizeDir) => void
}) {
  const inset = HANDLE_HIT / 2
  const strips = dirs.flatMap((dir): { dir: ResizeDir; x: number; y: number; w: number; h: number }[] => {
    if (dir === 'n' || dir === 's') {
      const w = box.w - inset * 2
      if (w <= 0) return []
      const y = dir === 'n' ? box.y : box.y + box.h
      return [{ dir, x: box.x + inset, y: y - EDGE_HIT / 2, w, h: EDGE_HIT }]
    }
    if (dir === 'e' || dir === 'w') {
      const h = box.h - inset * 2
      if (h <= 0) return []
      const x = dir === 'w' ? box.x : box.x + box.w
      return [{ dir, x: x - EDGE_HIT / 2, y: box.y + inset, w: EDGE_HIT, h }]
    }
    return []
  })
  return (
    <>
      {strips.map((s) => (
        <rect
          key={s.dir}
          data-edge-strip={s.dir}
          x={s.x}
          y={s.y}
          width={s.w}
          height={s.h}
          fill="transparent"
          style={{ pointerEvents: 'all', cursor: cursor(s.dir) }}
          onPointerDown={(e) => onPointerDown(e, s.dir)}
        />
      ))}
    </>
  )
}

/**
 * 吸附反馈：线宽恒为屏幕像素（与吸附线同一换算，不随画布倍率变）。自身只画那条加粗边（跨度取 `self`，不贯穿整页）、不框自己，只用虚线框出对方；
 * 虚线只用 `--sel-dash` 那一种（吸附是拖动中的暂定状态）。
 */
function SnapFeedbackMark({ f, t }: { f: SnapFeedback; t: ViewTransform }) {
  const self = toScreen(f.self, t)
  const edge =
    f.axis === 'x'
      ? { x1: mmToViewX(f.v, t) + 0.5, y1: self.y, x2: mmToViewX(f.v, t) + 0.5, y2: self.y + self.h }
      : { x1: self.x, y1: mmToViewY(f.v, t) + 0.5, x2: self.x + self.w, y2: mmToViewY(f.v, t) + 0.5 }
  return (
    <g data-snap-feedback={f.axis} style={{ pointerEvents: 'none' }}>
      {f.target && (
        <rect
          data-snap-target
          {...rectAttrs(toScreen(f.target, t))}
          fill="none"
          stroke={SEL}
          strokeWidth={1}
          style={DASH}
        />
      )}
      <line data-snap-self-edge {...edge} stroke={SEL} strokeWidth={2} style={{ shapeRendering: 'crispEdges' }} />
    </g>
  )
}

/**
 * 吸附线：满色 sel 实线，两端各一个 × 帽（5px），看得出「它在这里截止、是吸附出来的」——与静止的 50% 用户参考线
 * 分开（2026-10-07 设计审计 §10.1）。
 */
function SnapLine({ axis, a, b }: { axis: 'x' | 'y'; a: { x: number; y: number }; b: { x: number; y: number } }) {
  const r = 2.5
  const cap = (p: { x: number; y: number }) => `M${p.x - r},${p.y - r} L${p.x + r},${p.y + r} M${p.x - r},${p.y + r} L${p.x + r},${p.y - r}`
  return (
    <g data-snap-line={axis}>
      <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={SEL} strokeWidth={1} style={{ shapeRendering: 'crispEdges' }} />
      <path d={`${cap(a)} ${cap(b)}`} stroke={SEL} strokeWidth={1} fill="none" />
    </g>
  )
}
