import { useWelcomeItems, useWelcomeState } from "@/hooks/useWelcome";
import {
  memo,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { perfCount } from "@/perf/core";
import { useTranslation } from "react-i18next";
import { t as translate } from "@/i18n";
import { emitActivity } from "@/lib/activity";
import { EmptyState } from "@/components/ui/EmptyState";
import { BatchProgressCards, EmptyPickCards } from "./EmptyPickCards";
import { useDataFirstTab } from "@/hooks/useDataFirstTab";
import { RestoreIssueBody } from "@/components/RestoreIssueBody";
import { Card } from "@/components/ui/Card";
import {
  useHasDataFiles,
  useHasOpenableData,
} from "@/components/datastudio/useHasDataFiles";
import { DocWindowCard } from "@/components/DocWindowCard";
import { heldEntryCount, subscribeHeldEntries } from "@/store/documentRestore";
import { runTutorialEntry } from "@/lib/onboarding/tutorial";
import { useAssetStore } from "@/store/assetStore";
import { useBatchPrepareStore } from "@/store/batchPrepareStore";
import { useDocumentStore } from "@/store/documentStore";
import { useInteractionStore } from "@/store/interactionStore";
import { useExactPanelManifest } from "@/store/renderStore";
import { frameCanvasOf, isZeroPad } from "@/lib/framePad";
import type { CanvasObject, PanelObject } from "@/types/document";
import {
  clipChainOf,
  groupMasks,
  inScope,
  isActiveMask,
} from "@/lib/groupTree";
import { clipPathCss, maskOutline } from "@/lib/clipMask";
import { useIsolationStore, validPath } from "@/store/isolationStore";
import { useProjectStore } from "@/store/projectStore";
import { openMechanismDraw, useMechanismAccess } from "@/store/mechanismDrawStore";
import { useSelectionStore } from "@/store/selectionStore";
import { useUiStore } from "@/store/uiStore";
import {
  addFigureToCanvasAt,
  dropSizeOf,
  useWorkspaceStore,
} from "@/store/workspace";
import { acceptsScriptDrag, useCanvasScriptDrop } from "./useCanvasScriptDrop";
import { PICKABLE_ACCEPT } from "@/lib/canvasFileIntake";
import {
  clientToMm,
  mmToPx,
  mmToViewX,
  mmToViewY,
  mmToWorld,
  useViewportStore,
} from "@/store/viewportStore";
import { emptyStateAnchor } from "@/lib/emptyStateAnchor";
import { shouldFitOnDoubleClick } from "@/lib/fitGuard";
import {
  applyStageFit,
  fastEditCanvasBox,
  fitStage,
  stageFitFrame,
} from "@/store/zoomToSelection";
import { normalizeWheel } from "@/lib/wheel";
import { ObjectView } from "./ObjectView";
import { WorkspaceContextBar } from "./WorkspaceContextBar";
import { IssueSpotlight } from "./IssueSpotlight";
import { OverlaySvg } from "./OverlaySvg";
import { MeasureChip } from "./MeasureChip";
import { PageSheet } from "./PageSheet";
import { ContextBar } from "./context-bar/ContextBar";
import { QuickEdit } from "./QuickEdit";
import { SyncOverridesHost } from "@/components/inspector/SyncOverridesDialog";
import { ChartBindDialog } from "@/components/chart/ChartBindDialog";
import { PageOutsideMask } from "./PageOutsideMask";
import { QuickLayoutGutters } from "./QuickLayoutGutters";
import {
  FigureEdgeHandles,
  LayoutFramePreview,
  PageEdgeHandles,
} from "./PageEdgeResize";
import { Rulers, RULER_SIZE } from "./Rulers";
import { CanvasContextMenu } from "./CanvasContextMenu";
import { planFigureAdd } from "@/lib/figureAutoFit";
import { runScriptOrAdd } from "@/lib/runScriptEntry";
import { startDraw, startMarquee, startPan } from "./interactions";
import { penHover, penPointerDown } from "./penController";
import { pencilPointerDown } from "./pencilController";
import { eyedropperPointerDown } from "./eyedropper";
import { startAnchorMarquee } from "./pathEditDrag";
import { activePathEdit } from "@/store/pathEditStore";
import { groundInkFor } from "@/lib/canvasSelection";
import { cn } from "@/lib/utils";
import { cvdFilterRef, useCvdPreviewStore } from "@/store/cvdPreviewStore";
import { CvdPreviewFilter } from "./CvdPreviewFilter";

// 舞台拖动逐帧更新，绑定窗口只需跟随自己的 store 和语言变化。
const StageChartBindDialog = memo(ChartBindDialog);

/** 鼠标滚轮一格的像素量级（触控板一帧只有几个像素） */
const WHEEL_NOTCH_PX = 40;
/** 这么长时间内滚了这么多格，算「在用滚轮一格一格地挪画布」 */
const WHEEL_BURST_MS = 6000;
const WHEEL_BURST_COUNT = 6;

export function CanvasStage() {
  perfCount("render.CanvasStage");
  const outerRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<HTMLDivElement>(null);
  const [outer, setOuter] = useState({ w: 0, h: 0 });

  // 快速编辑：这一屏只有那一张图。页面、网格、参考线、别的对象全部让开——
  // 它们是排版的语言，而这条工作流里用户还没有画布这个概念。
  // **只改这一屏怎么画，不改文档**：面板的 x/y/w/h 一个字节没动，
  // 切回排版模式看到的还是原来那张版。
  const { t } = useTranslation("workspace");
  const fastEdit = useWorkspaceStore((s) => s.mode === "fast_edit");
  // 推荐配色的色觉预览（ADR 0210）：只改显示，世界层整体过一个滤镜
  const cvd = useCvdPreviewStore((s) => s.vision);
  const layoutMode = useWorkspaceStore((s) => s.mode === "layout");
  const activePanelId = useWorkspaceStore((s) => s.activePanelId);
  // 「这一次把图加进了文档」——只用来播报，可见那一行在 WorkspaceContextBar
  const addedForEdit = useWorkspaceStore(
    (s) => s.addedForEdit !== null && s.addedForEdit === s.activePanelId,
  );
  const canvasName = useDocumentStore(
    (s) => s.canvases.find((c) => c.id === s.activeCanvasId)?.name ?? "",
  );
  const showRulers = useUiStore((s) => s.showRulers) && !fastEdit;
  const showGrid = useUiStore((s) => s.showGrid) && !fastEdit;
  const gridSize = useUiStore((s) => s.gridSize);
  const showSafeArea = useUiStore((s) => s.showSafeArea);
  const tool = useUiStore((s) => s.tool);
  const cropTargetId = useUiStore((s) => s.cropTargetId);
  const spaceDown = useViewportStore((s) => s.spaceDown);
  const zoom = useViewportStore((s) => s.zoom);
  const panX = useViewportStore((s) => s.panX);
  const panY = useViewportStore((s) => s.panY);
  const tweening = useViewportStore((s) => s.tweening);
  const setViewRect = useViewportStore((s) => s.setViewRect);
  const page = useDocumentStore((s) => s.doc.page);
  const documentState = useDocumentStore((s) => s.restoreGate.state);
  const objects = useDocumentStore((s) => s.doc.objects);
  const windowHeld = useDocumentStore((s) => s.windowHold !== null);
  const dragging = useInteractionStore((s) => s.kind !== "none");
  /** 空白画布上的右键菜单落点（client 坐标）；null = 没开 */
  const [canvasMenu, setCanvasMenu] = useState<{ x: number; y: number } | null>(
    null,
  );
  // 快速编辑这一屏只有那一张图，而画布菜单全是版面级动作（粘贴进版面、全选版面、适应页面、标尺 / 网格）——
  // 单图编辑里不开（它不是版面级菜单的主场）。一处管两种来路：在快速编辑里右键（开了当场收掉、
  // 不会提交出来），与开着菜单切进快速编辑。是收起不是藏起：藏起的话回排版时它会在旧落点上重新冒出来
  if (fastEdit && canvasMenu) setCanvasMenu(null);
  /** 素材拖进来时的落点预览（mm，与松手后 `addFigureToCanvasAt` 落的是同一个框） */
  const ghost = useDropGhost(fastEdit);
  const dropScript = useCanvasScriptDrop();

  // 「适应」看的是哪一块。快速编辑下是那张图的包围盒（图比页面大是常态，
  // 按页面 fit 会把它切掉一半）；排版下是页面。
  // 取景框只有 `stageFitFrame` 一份（⌘1 / 缩放菜单 / 命令面板的 `fitStage` 读同一份）
  // 单图有留白时取景并进画布框（ADR 0161）：订阅留白，框变了 frame 跟着变
  const framePad = useDocumentStore((s) => s.doc.framePad);
  const framePadTight = useDocumentStore((s) => s.doc.framePadTight);
  const fitPanelId = fastEdit ? activePanelId : null;
  const frame = stageFitFrame(
    objects,
    page,
    fitPanelId,
    fastEditCanvasBox({ objects, framePad, framePadTight }, fitPanelId),
  );

  const pad = showRulers ? RULER_SIZE : 0;

  // 视口尺寸 / 位置上报：面板折叠、窗口缩放都会触发
  useLayoutEffect(() => {
    const el = outerRef.current;
    const view = viewRef.current;
    if (!el || !view) return;
    const sync = () => {
      const r = el.getBoundingClientRect();
      setOuter({ w: r.width, h: r.height });
      const v = view.getBoundingClientRect();
      setViewRect({
        left: v.left,
        top: v.top,
        width: v.width,
        height: v.height,
      });
    };
    sync();
    const ro = new ResizeObserver(sync);
    ro.observe(el);
    window.addEventListener("resize", sync);
    window.addEventListener("scroll", sync, true);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", sync);
      window.removeEventListener("scroll", sync, true);
    };
  }, [setViewRect, pad]);

  // 首次拿到尺寸后自动适应（与 ⌘1 同一个框：快速编辑里那张图本身的矩形，排版里页面）。
  // frame 每次渲染都是新对象：依赖它的各个分量，不是它本身
  const { x: fx, y: fy, w: fw, h: fh, page: fpage } = frame;
  const fittedRef = useRef(false);
  useEffect(() => {
    if (fittedRef.current) return;
    const { viewW, viewH } = useViewportStore.getState();
    if (viewW && viewH) {
      applyStageFit({ x: fx, y: fy, w: fw, h: fh, page: fpage }, false);
      fittedRef.current = true;
    }
  }, [outer.w, outer.h, fx, fy, fw, fh, fpage]);

  // React 的 onWheel 是被动监听，缩放必须手动挂非被动监听器
  useEffect(() => {
    const el = viewRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const vp = useViewportStore.getState();
      const ax = e.clientX - vp.originX;
      const ay = e.clientY - vp.originY;
      // 先按 deltaMode 折算成像素：Firefox 默认发「行」，不归一化就慢几十倍
      // （像素模式恒等返回，Chrome/触控板捏合的手感逐位不变）
      const { deltaX, deltaY } = normalizeWheel(e, {
        w: vp.viewW,
        h: vp.viewH,
      });
      if (e.ctrlKey || e.metaKey) {
        // 0.0022 让鼠标滚轮一格约 1.3×，触控板捏合（deltaY 很小）也保持连续
        vp.zoomAt(Math.exp(-deltaY * 0.0022), ax, ay);
      } else {
        vp.setPan(vp.panX - deltaX, vp.panY - deltaY);
        // 给提示引擎（ADR 0177）：鼠标滚轮一格一格地挪（触控板的增量小且常带横向分量，不算）
        if (deltaX === 0 && Math.abs(deltaY) >= WHEEL_NOTCH_PX) {
          const now = performance.now();
          coarse = [...coarse.filter((t) => now - t <= WHEEL_BURST_MS), now];
          if (coarse.length >= WHEEL_BURST_COUNT) {
            coarse = [];
            emitActivity({ kind: "view.wheel_struggled" });
          }
        }
      }
    };
    let coarse: number[] = [];
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  const onPointerDown = (e: React.PointerEvent) => {
    if (e.button === 1 || (e.button === 0 && spaceDown)) {
      e.preventDefault();
      startPan(e);
      return;
    }
    if (e.button !== 0) return;
    // 点空白处：退出文字编辑 / 裁剪模式
    if (useUiStore.getState().editingTextId)
      useUiStore.getState().setEditingText(null);
    if (cropTargetId) {
      useUiStore.getState().setCropTarget(null);
      return;
    }
    // 钢笔（ADR 0185 M1）：加点 / 拉手柄 / 点起点闭合，状态机在 `lib/penTool`
    if (tool === "pen") {
      penPointerDown(e);
      return;
    }
    // 铅笔（ADR 0185 M8）：拖一笔，松手拟合（`canvas/pencilController`）
    if (tool === "pencil") {
      pencilPointerDown(e);
      return;
    }
    // 吸管：读点到的东西画出来的颜色，给选区上色（`canvas/eyedropper`）
    if (tool === "eyedropper") {
      eyedropperPointerDown(e);
      return;
    }
    if (tool !== "select") {
      startDraw(e, tool);
      return;
    }
    // 锚点编辑里点空白：框选锚点（没拖 = 退出锚点编辑、清选区）
    if (activePathEdit()) {
      startAnchorMarquee(e);
      return;
    }
    startMarquee(e);
  };

  // 光标 mm 坐标：按帧节流，避免状态栏拖慢拖动
  const rafRef = useRef(0);
  const onPointerMove = (e: React.PointerEvent) => {
    const { clientX, clientY } = e;
    if (tool === "pen") penHover(clientX, clientY, e.shiftKey);
    if (rafRef.current) return;
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = 0;
      useInteractionStore.getState().setCursor(clientToMm(clientX, clientY));
    });
  };

  // 双击画布外侧灰色工作区 → 适应当前画布（对象/页面内容/各种编辑态不误触）
  const onDoubleClick = (e: React.MouseEvent) => {
    const ui = useUiStore.getState();
    // 组内编辑时双击空白处 = 退出组内编辑（Illustrator 习惯），这一下不适应画布
    if (
      useIsolationStore.getState().path.length &&
      !(e.target as HTMLElement).closest("[data-object-id]")
    ) {
      useIsolationStore.getState().clear();
      return;
    }
    const ok = shouldFitOnDoubleClick({
      tool,
      spaceDown,
      editingText: !!ui.editingTextId,
      cropping: !!ui.cropTargetId,
      interacting: useInteractionStore.getState().kind !== "none",
      onObject: !!(e.target as HTMLElement).closest("[data-object-id]"),
      point: clientToMm(e.clientX, e.clientY),
      frame: { x: frame.x, y: frame.y, w: frame.w, h: frame.h },
    });
    if (ok) fitStage();
  };

  const cursor = spaceDown
    ? dragging
      ? "grabbing"
      : "grab"
    : tool !== "select"
      ? "crosshair"
      : "default";

  return (
    <div
      ref={outerRef}
      className="relative min-h-0 min-w-0 flex-1 overflow-hidden bg-canvas"
    >
      {showRulers && outer.w > 0 && (
        <Rulers
          viewW={Math.max(outer.w - pad, 0)}
          viewH={Math.max(outer.h - pad, 0)}
        />
      )}
      <div
        ref={viewRef}
        // 端到端测试的落点：画布是纯图形区域，没有可靠的语义角色可以选中，
        // 与其套一个会误导读屏器的 role，不如留一个明确的测试钩子
        data-canvas-stage=""
        // 点到图形时，让浏览器把焦点留在画布。浮层退场后就不会抢回 Enter。
        // 不增加 Tab 停靠点，画布内的输入控件仍由浏览器正常聚焦。
        tabIndex={-1}
        data-document-state={documentState}
        aria-busy={documentState === "restoring"}
        className="absolute overflow-hidden bg-canvas"
        style={{ left: pad, top: pad, right: 0, bottom: 0, cursor }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onDoubleClick={onDoubleClick}
        onPointerLeave={() => useInteractionStore.getState().setCursor(null)}
        onContextMenu={(e) => {
          // 对象自己的右键菜单在 ObjectView / PanelView 里，选中框的手柄 / 命中带在 OverlaySvg 里（它们都 stopPropagation）；
          // 冒到这里的是空白处。
          // 文字编辑 / 裁剪中落在对象上的右键也会冒上来——那时留给浏览器自己的菜单（复制 / 粘贴文字）
          if ((e.target as HTMLElement).closest("[data-object-id]")) return;
          // 快速编辑里原生菜单照样拦下，画布菜单由上面 `fastEdit && canvasMenu` 那一句收掉
          e.preventDefault();
          setCanvasMenu({ x: e.clientX, y: e.clientY });
        }}
        onDragOver={(e) => {
          if (e.dataTransfer.types.includes("application/x-panel-id")) {
            e.preventDefault();
            e.dataTransfer.dropEffect = "copy";
            ghost.over(e.clientX, e.clientY);
          } else if (acceptsScriptDrag([...e.dataTransfer.types])) {
            // 系统拖来的文件（.py）：接受这次拖动，macOS 壳才会旁听到路径（ADR 0092）
            e.preventDefault();
            e.dataTransfer.dropEffect = "copy";
          }
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null))
            ghost.clear();
        }}
        onDrop={(e) => {
          ghost.clear();
          const pid = e.dataTransfer.getData("application/x-panel-id");
          if (!pid) {
            if (!acceptsScriptDrag([...e.dataTransfer.types])) return;
            // 拖到这张画布上的脚本：运行它，图放进这张画布（单图编辑这一屏没有页面坐标，不带落点）
            e.preventDefault();
            const canvasId = useDocumentStore.getState().activeCanvasId;
            dropScript(
              e.dataTransfer,
              fastEdit
                ? { canvasId }
                : { canvasId, at: clientToMm(e.clientX, e.clientY) },
            );
            return;
          }
          e.preventDefault();
          // 文件卡与已运行的由脚本生成卡同一条路（`addFigureToCanvasAt`）。
          // 单图编辑里拖进来的是第二张图：落点是按这一屏（只画那一张）换算的，页面还没画出来，换成页面坐标没有意义——
          // 不带点，按常规规则摆放；放下去就切到多图排版（`startWorkspaceModeSync`）
          // 没运行过的由脚本生成卡：运行它，出图后放进这张画布（与拖 .py 进来同一条路）
          if (fastEdit) {
            runScriptOrAdd(pid, undefined, () => addFigureToCanvasAt(pid));
            return;
          }
          const at = clientToMm(e.clientX, e.clientY);
          runScriptOrAdd(pid, at, () => addFigureToCanvasAt(pid, at));
        }}
      >
        {/* 唯一的世界变换。`data-world-transform` 是稳定选择器：e2e 靠它量
            「切模式时画布有没有意外移动」（审计 T01），别改名。`data-view-tweening`
            在视口补间途中出现：e2e 等它消失再量几何，不用固定延时 */}
        <div
          data-world-transform
          data-view-tweening={tweening || undefined}
          className="absolute left-0 top-0 origin-top-left"
          style={{
            // 世界层里的东西是页面内容：没写颜色的字继承纸上的墨（--color-paper-ink，两套主题同值），
            // 不继承界面的 ink（暗色里是浅色，落在白纸上看不见）
            color: "var(--color-paper-ink)",
            transform: `translate(${panX}px, ${panY}px) scale(${zoom})`,
            // 单图编辑不画页面：世界层不占页面那么大的盒（取景放大到图上时，页面大小的盒会伸到侧栏下面，
            // 盖在侧栏的文字上——axe 按盒的相交算「背景被别的元素盖住」，把侧栏里的字都判成查不了）
            width: fastEdit ? 0 : mmToWorld(page.w),
            height: fastEdit ? 0 : mmToWorld(page.h),
            pointerEvents: spaceDown || tool !== "select" ? "none" : "auto",
            filter: cvdFilterRef(cvd),
          }}
        >
          {cvd !== "normal" && <CvdPreviewFilter vision={cvd} />}
          {!fastEdit && (
            <PageSheet
              w={page.w}
              h={page.h}
              zoom={zoom}
              showGrid={showGrid}
              gridSize={gridSize}
              bg={page.bg}
              transparent={page.transparent}
              margin={page.margin}
              showSafeArea={showSafeArea}
            />
          )}
          {fastEdit && (
            <FastEditPaper panelId={activePanelId} objects={objects} />
          )}
          <CanvasLayers />
        </div>

        {/* 页面外画淡、页面轮廓压在内容之上：在世界层之后、选框覆盖层之前 */}
        {!fastEdit && <PageOutsideMask />}
        {/* 单图编辑有留白时（ADR 0161）：画布之外画淡——伸出画布的图与标注不进导出 */}
        {fastEdit && (
          <FastEditCanvasMask panelId={activePanelId} objects={objects} />
        )}
        {/* 拖页面四条边改画布大小：只在多图排版（单图编辑没有页面）；命中区在选框覆盖层之下 */}
        {layoutMode && <PageEdgeHandles />}
        {layoutMode && <LayoutFramePreview />}
        {/* 一键排版之后的行 / 列分隔线（高级功能，没解锁不画）：拖动调比例 */}
        {layoutMode && <QuickLayoutGutters />}
        {/* 单图编辑：直接拖这张图的四条边改图幅，手感与上面拖页面边一致 */}
        {fastEdit && <FigureEdgeHandles panelId={activePanelId} />}

        {/* 定位舞台灯：在选框覆盖层之下，选择框与高亮框始终清晰 */}
        <IssueSpotlight />
        <OverlaySvg />
        {ghost.box && <DropGhost box={ghost.box} />}
        {/* 贴着选区的尺寸芯片：与选框同一个视口坐标系（2026-10-07 设计审计 §10.1） */}
        <MeasureChip />

        {!fastEdit && objects.length === 0 && !windowHeld && (
          <EmptyHint takeFiles={dropScript} />
        )}
        {/* 同一份排版在两个窗口开着：选择之前画布只读，选项在这张卡上（ADR 0181） */}
        <DocWindowCard />
      </div>

      {/* 「这张图是刚为编辑加进文档的」这条提示的**读屏播报**（UI 审计 T06）。
          读屏播报的是活动区**内容的变化**，所以这块区必须比内容先在 DOM 里。
          它挂在 `CanvasStage` 而不是上下文条里：后者是进快速编辑那一刻才挂上的，
          活动区跟它一起插进来的话，插进来时就已经填好了字——那种「带着内容整个
          插入」的活动区各家 AT 行为不一致、很可能一声不吭，等于用一个 role 承诺
          了一件它并没有做的事。`CanvasStage` 两种模式下都常驻，区先在、内容后变，
          这条提示才真的会被读出来。可见的那一份是通知轨里带「撤销」的那条（`NotificationRail`，二审 D1）。 */}
      <div role="status" data-fast-edit-live className="sr-only">
        {addedForEdit
          ? t("fastEdit.addedForEditLive", { name: canvasName })
          : ""}
      </div>

      {/* 「我在改哪一层」只说一遍：快速编辑与图内编辑共用这一条（审计 T01） */}
      <WorkspaceContextBar />

      {/* 右键快捷编辑：自己 portal 到 body，不受世界变换影响 */}
      <QuickEdit />
      {/* 空白画布的右键菜单（2026-10-07 设计审计 §10.1） */}
      {canvasMenu && (
        <CanvasContextMenu at={canvasMenu} close={() => setCanvasMenu(null)} />
      )}
      {/* 「把这些修改用到同脚本的其他图…」的窗口：入口在上面那个右键菜单里 */}
      <SyncOverridesHost />
      {/* 「绑定图表」对话框：入口在对象右键菜单（openFor 自门，与 SyncOverridesHost 同款） */}
      <StageChartBindDialog />

      {/* 单选时贴着选择框的上下文工具条（Quick Edit 的可发现入口） */}
      <ContextBar />
    </div>
  );
}

/**
 * 素材拖进画布时的落点预览（2026-10-07 设计审计 §10.1：此前拖进来什么都不显示，松手才知道落在哪、多大）。
 *
 * 框与松手后 `addPanelToCanvas → addPanel → placePanelInPage` 落的是**同一个计算**（尺寸取 `dropSizeOf`：会带着别的画布上的改动复制过来的，就是那份现在的大小；
 * 以指针为中心、夹在页面里）。拖动中浏览器不让读 dataTransfer 的内容，所以在 dragstart 冒泡到 document 时
 * 记下被拖的素材 id（那一刻是可读的）；dragend / drop 清掉。快速编辑里拖进来是「改看这一张」，不预览。
 */
let draggedAssetId: string | null = null;
function useDropGhost(fastEdit: boolean) {
  const [box, setBox] = useState<{
    x: number;
    y: number;
    w: number;
    h: number;
  } | null>(null);
  useEffect(() => {
    const start = (e: DragEvent) => {
      draggedAssetId =
        e.dataTransfer?.getData("application/x-panel-id") || null;
    };
    const end = () => {
      draggedAssetId = null;
      setBox(null);
    };
    document.addEventListener("dragstart", start);
    document.addEventListener("dragend", end);
    document.addEventListener("drop", end);
    return () => {
      document.removeEventListener("dragstart", start);
      document.removeEventListener("dragend", end);
      document.removeEventListener("drop", end);
    };
  }, []);
  return {
    box: fastEdit ? null : box,
    over: (clientX: number, clientY: number) => {
      if (fastEdit || !draggedAssetId) return;
      const size = dropSizeOf(draggedAssetId);
      if (!size) return;
      const at = clientToMm(clientX, clientY);
      // 与松手后同一个计算（`planFigureAdd`）：落点压住别的图时预览框也是缩小后的那一个
      const { doc } = useDocumentStore.getState();
      const next = planFigureAdd({
        nativeW: size.w,
        nativeH: size.h,
        page: doc.page,
        objects: doc.objects,
        at,
      }).box;
      setBox((b) =>
        b &&
        b.x === next.x &&
        b.y === next.y &&
        b.w === next.w &&
        b.h === next.h
          ? b
          : next,
      );
    },
    clear: () => setBox(null),
  };
}

/** 落点预览框：暂定的东西用唯一那种虚线（`--sel-dash` 的 CSS 等价：dashed 边） */
function DropGhost({
  box,
}: {
  box: { x: number; y: number; w: number; h: number };
}) {
  const zoom = useViewportStore((s) => s.zoom);
  const panX = useViewportStore((s) => s.panX);
  const panY = useViewportStore((s) => s.panY);
  const t = { zoom, panX, panY, originX: 0, originY: 0 };
  return (
    <div
      data-drop-ghost
      aria-hidden
      className="pointer-events-none absolute rounded-xs border border-dashed border-sel bg-sel/5"
      style={{
        left: mmToViewX(box.x, t),
        top: mmToViewY(box.y, t),
        width: mmToPx(box.w, t),
        height: mmToPx(box.h, t),
      }}
    />
  );
}

/**
 * 每个打开的画布标签一个常驻图层：激活画布渲染活跃 doc，其余渲染快照并
 * display:none。切换标签只是 CSS 显隐——docToCanvas/canvasToDoc 共享同一个
 * objects 数组引用，配合 ObjectView 的 memo，标签来回切换时 DOM 与已解码的
 * 图片全部原地保留，不再整树重建、闪白、卡顿。
 * 隐藏图层 display:none：无命中、无绘制成本；快照对象的 id 不在活跃 doc 里，
 * 任何按 id 回写（文字自适应高度这类）都会安静落空，不会误写。
 */
function CanvasLayers() {
  const objects = useDocumentStore((s) => s.doc.objects);
  // 组内编辑（ADR 0191）：只对激活画布生效；链失效的部分不算
  const isoPath = useIsolationStore((s) => s.path);
  const isolation = useMemo(
    () => validPath(isoPath, objects).at(-1) ?? null,
    [isoPath, objects],
  );
  const openTabs = useDocumentStore((s) => s.openTabs);
  const activeId = useDocumentStore((s) => s.activeCanvasId);
  const canvases = useDocumentStore((s) => s.canvases);

  return (
    <>
      {openTabs.map((id) => {
        const active = id === activeId;
        const objs = active
          ? objects
          : canvases.find((c) => c.id === id)?.objects;
        if (!objs) return null;
        return (
          <div
            key={id}
            aria-hidden={active ? undefined : true}
            className="absolute left-0 top-0"
            style={active ? undefined : { display: "none" }}
          >
            <LayerObjects
              objects={objs}
              isolation={active ? isolation : null}
            />
          </div>
        );
      })}
    </>
  );
}

/**
 * 一张画布的对象（ADR 0191）：剪切组里生效的蒙版不画（只拿来裁），被裁的对象外面一层层包上
 * `clip-path`（外层组的蒙版在外）。包裹层是贴在世界原点、零尺寸的 div，所以蒙版轮廓直接用世界坐标，
 * 不管对象自己转没转；`clip-path` 同时裁掉命中，点不到被裁掉的那部分。组内编辑时组外的对象变淡、不接指针。
 */
export function LayerObjects({
  objects,
  isolation,
}: {
  objects: readonly CanvasObject[];
  isolation: string | null;
}) {
  const masks = useMemo(() => groupMasks(objects), [objects]);
  const clipCss = useMemo(() => {
    const out = new Map<string, string>();
    for (const m of masks.values()) {
      const outline = maskOutline(m);
      // 画不出轮廓的蒙版 = 什么都不剩（与后端 `plan._clipped` 同一条：空裁剪区）
      out.set(
        m.id,
        outline ? clipPathCss(outline, mmToWorld(1)) : "inset(50%)",
      );
    }
    return out;
  }, [masks]);
  return (
    <>
      {objects.map((o) => {
        if (isActiveMask(o, masks)) return null;
        const outside = !!isolation && !inScope(o, isolation);
        let node = <ObjectView key={o.id} obj={o} outside={outside} />;
        const chain = clipChainOf(o, masks);
        for (let i = chain.length - 1; i >= 0; i--) {
          node = (
            <div
              key={o.id}
              data-clip-by={chain[i].id}
              className="absolute left-0 top-0"
              style={{ clipPath: clipCss.get(chain[i].id) }}
            >
              {node}
            </div>
          );
        }
        if (outside) {
          node = (
            <div
              key={o.id}
              data-isolation-outside
              className="absolute left-0 top-0 opacity-35"
              style={{ pointerEvents: "none" }}
            >
              {node}
            </div>
          );
        }
        return node;
      })}
    </>
  );
}

/**
 * 快速编辑没有页面（纸），图直接摆在画布灰上——底是透明的图（`savefig(transparent=True)`）在暗色主题里
 * 就成了深底黑字。图是印刷品：给它垫一张与它的框同大的纸（`--color-paper`，两套主题同值），
 * 与排版模式里图坐在纸上是同一个意思（2026-10-07 暗色主题，宪法第二十八节）。只是画法，不进文档。
 */
function FastEditPaper({
  panelId,
  objects,
}: {
  panelId: string | null;
  objects: ReturnType<typeof useDocumentStore.getState>["doc"]["objects"];
}) {
  const o = panelId ? objects.find((x) => x.id === panelId) : undefined;
  // 拖图边改图幅松手后、新图回来之前：背纸一并收起，只留虚线框占位（`FigureEdgeHandles`）
  const pending = useInteractionStore(
    (s) => s.figureFramePending?.id === panelId,
  );
  const box = useFrameCanvasBox(o?.type === "panel" ? o : null);
  if (pending) return null;
  // 隐藏的图不画，背纸也不画（否则画布上留一块白矩形；取消隐藏图回来、背纸跟着回来）
  if (!o || o.hidden || !box) return null;
  // 与 ObjectView 给面板的落位同一种写法（#836）：left / top 恒 0，位置走 translate——WebKit 会把 left / top
  // 上的小数原点吸到整像素，纸与图差半像素就露边。面板没有对象级旋转（`objectRotation` 对面板恒 0）。
  // 纸 = 画布（图 + 留白，ADR 0161）；没有留白时就是图的框，与此前逐像素相同。
  return (
    <div
      aria-hidden
      data-fast-edit-paper=""
      className="pointer-events-none absolute bg-paper shadow-page"
      style={{
        left: 0,
        top: 0,
        width: mmToWorld(box.w),
        height: mmToWorld(box.h),
        transform: `translate(${mmToWorld(box.x)}px, ${mmToWorld(box.y)}px)`,
      }}
    />
  );
}

/** 单图画布框（页面 mm）：面板 + 生效留白（ADR 0161）。没有留白时就是面板框 */
function useFrameCanvasBox(panel: PanelObject | null) {
  const framePad = useDocumentStore((s) => s.doc.framePad);
  const framePadTight = useDocumentStore((s) => s.doc.framePadTight);
  const manifest = useExactPanelManifest(panel);
  if (!panel) return null;
  if (!framePad && !framePadTight?.length)
    return { x: panel.x, y: panel.y, w: panel.w, h: panel.h };
  return frameCanvasOf({ framePad, framePadTight }, panel, manifest).box;
}

/** 单图编辑有留白时画布外画淡（同排版页面外的那层遮罩）；没有留白不挂，画面与此前相同 */
function FastEditCanvasMask({
  panelId,
  objects,
}: {
  panelId: string | null;
  objects: ReturnType<typeof useDocumentStore.getState>["doc"]["objects"];
}) {
  const o = panelId ? objects.find((x) => x.id === panelId) : undefined;
  const panel = o?.type === "panel" ? o : null;
  const hasPad = useDocumentStore(
    (s) => !isZeroPad(s.doc.framePad) || !!s.doc.framePadTight?.length,
  );
  const pending = useInteractionStore(
    (s) => s.figureFramePending?.id === panelId,
  );
  const box = useFrameCanvasBox(panel);
  if (!panel || panel.hidden || !hasPad || pending || !box) return null;
  return <PageOutsideMask rectMm={box} />;
}

/** 画布层的文案在 workspace:stage.* 下 */
const sg = (key: string, values?: Record<string, unknown>) =>
  translate(`stage.${key}`, { ns: "workspace", ...(values ?? {}) });

/**
 * 空画布的起步提示：**一个**主要行动「添加图」（打开素材库），旁边一条
 * 「试用示例」（走教程的统一入口）。项目里一张图都没有时，说明改成告诉用户
 * 把什么文件放进项目目录——那是唯一能让「添加图」有东西可添的路（审计 T03）。
 * 教程项目自己不再提供「试用示例」。
 */
function EmptyHint({
  takeFiles,
}: {
  takeFiles: ReturnType<typeof useCanvasScriptDrop>;
}) {
  useTranslation("workspace");
  const fileRef = useRef<HTMLInputElement>(null);
  const setLeftTab = useUiStore((s) => s.setLeftTab);
  const selectionEmpty = useSelectionStore((s) => s.ids.length === 0);
  const zoom = useViewportStore((s) => s.zoom);
  const panX = useViewportStore((s) => s.panX);
  const panY = useViewportStore((s) => s.panY);
  const viewW = useViewportStore((s) => s.viewW);
  const viewH = useViewportStore((s) => s.viewH);
  const page = useDocumentStore((s) => s.doc.page);
  const assetsLoaded = useAssetStore((s) => s.loaded);
  const noPanels = useAssetStore((s) => s.panels.length === 0);
  const projectOpen = useProjectStore((s) => s.project?.open === true);
  // 有没有可摆的图：这个文件夹的全部图（已有的 ∪ 尚未生成的脚本，ADR 0184 的「看得见的图」+ 项目扫描）；
  // 从脚本进来、脚本还没出图时没有可摆的图，是空状态，不是一块空的欢迎状态
  const welcome = useWelcomeItems();
  const hasAssets = welcome.length > 0;
  // 清单的后半来自项目扫描：扫描还没结论时画布中央先不摆（不先闪一个「3 张图」再跳成「9 张图」）
  const { held: scanHeld } = useWelcomeState();
  // 「全部添加到画布」之后脚本在后台生成：这段时间画布空着也不再摆欢迎状态（状态行在说「正在生成 N 张图…」）
  const batching = useBatchPrepareStore((s) => s.active);
  const batchItems = useBatchPrepareStore((s) => s.run?.items);
  const inTutorial = useProjectStore((s) => s.project?.tutorial === true);
  const drawAccess = useMechanismAccess();
  const fromData = useHasDataFiles();
  const openableData = useHasOpenableData();
  useDataFirstTab(openableData);
  // 左栏停在「数据」时，画布中央说的就是数据，不再陈列文件夹里由脚本生成的图（它们与用户正在看的数据文件无关，会被误当成数据画出的结果）
  const dataTabOpen = useUiStore((s) => s.leftOpen && s.leftTab === "data");
  const onData = openableData && dataTabOpen;
  const restoreIssue = useDocumentStore((s) =>
    s.restoreGate.state === "needs_user" ? s.restoreIssue : null,
  );
  const held = useSyncExternalStore(subscribeHeldEntries, heldEntryCount) > 0;
  // 拿着画图工具（钢笔、形状、文字…）时，点空画布就是要画：选图卡与提示让开，不接点击（否则第一下就把一张图放上去了）
  const drawing = useUiStore((s) => s.tool !== "select");
  // 恢复卡不看选区：它是这时唯一的出口，选区里留着什么都不能把它收走（Codex #1839）
  if (!selectionEmpty && !restoreIssue) return null;
  if (scanHeld && !restoreIssue) return null;
  // 「全部添加到画布」之后：脚本在后台生成，第一张图落地之前画布中央逐个说明每张图的状态（不再空着只靠状态行）
  const showBatch =
    batching && !!batchItems && batchItems.some((it) => it.state !== "placed");
  if (batching && !showBatch && !restoreIssue) return null;
  const showCards = assetsLoaded && hasAssets && !onData;
  // 清单回来了、确实一张图都没有：素材库里没得可添，主按钮改为选文件（走拖入画布的同一条链路）
  const pickFile = assetsLoaded && !hasAssets && noPanels && projectOpen;
  const onPicked = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = "";
    if (files.length)
      takeFiles(
        { types: ["Files"], files, getData: () => "" },
        { canvasId: useDocumentStore.getState().activeCanvasId },
      );
  };
  const onLightPaper = groundInkFor(null, page) === "paper-ink";
  // 锚在纸面**可见部分**的中心：侧栏一开、画布被挤到一边时提示跟着纸面走，
  // 而不是飘在灰色工作区中央；纸面比视野大时（放大 / 首次适配还没算对）落在
  // 看得到的那一块上，永远不出屏（审计 B01）。落点算法在 `lib/emptyStateAnchor`
  const { x: cx, y: cy } = emptyStateAnchor({
    viewW,
    viewH,
    paper: {
      x: panX,
      y: panY,
      w: mmToWorld(page.w) * zoom,
      h: mmToWorld(page.h) * zoom,
    },
  });
  // 上次的排版没能恢复：这份空白是占位，不许写——不摆「添加图」/ 选图卡（点了也放不进去），把出口摆在这里。
  // 用户已经动了手（动作记着，见 `deferUserEntry`）时描一圈强调边：选完就接着做
  if (restoreIssue) {
    return (
      <div
        data-canvas-restore-issue
        data-restore-held={held ? "" : undefined}
        className="absolute w-max max-w-80 -translate-x-1/2 -translate-y-1/2"
        style={{ left: cx, top: cy }}
        // 卡片上的按下不许漏给画布：选着画图工具时会就地起一笔、把卡片连同按钮一起收走（Codex #1839）
        onPointerDown={(e) => e.stopPropagation()}
      >
        <Card
          appearance="raised"
          padding="md"
          className={cn(
            "flex flex-col gap-1.5",
            held && "outline outline-2 outline-accent",
          )}
        >
          <RestoreIssueBody issue={restoreIssue} close={() => {}} held={held} />
        </Card>
      </div>
    );
  }
  return (
    // `w-max`：绝对定位盒子的 shrink-to-fit 只看 left 右侧剩下的空间，纸面中心靠近
    // 视口右缘时提示会被折成十几个字一行的一根细柱（2026-09-11 走查截图）；
    // 按内容定宽，宽度上限由 EmptyState 自己的 max-w 决定
    <div
      data-canvas-empty-hint
      className="pointer-events-none absolute w-max -translate-x-1/2 -translate-y-1/2"
      style={{ left: cx, top: cy }}
    >
      {/* 提示与选图卡都直接坐在页面（纸）上。纸是浅的（默认白纸、浅色背景）：`data-on-paper` 把这一块的界面墨、卡片底与边线
          重定向到纸与纸墨（index.css 末尾），浅色与暗色都是直接落在白纸上、不再套一层深色或双层外框（2026-10-13 审计 + Phase 3 精修）。
          用户把页面背景设成深色时纸上的墨压不住，才退回主题面板底、字用界面墨（Codex #995）。 */}
      <div
        {...(onLightPaper ? { "data-on-paper": "" } : {})}
        className={cn(
          drawing ? "pointer-events-none" : "pointer-events-auto",
          !showCards && !showBatch && "p-4",
          !onLightPaper && "rounded-lg bg-surface",
        )}
      >
        {/* 项目里有图：直接在纸面上陈列选图卡（B5），单张卡用 raised 纸卡承载，外层不再套盒子 */}
        {showBatch && batchItems ? (
          <BatchProgressCards
            items={batchItems}
            paperW={mmToWorld(page.w) * zoom}
          />
        ) : showCards ? (
          <EmptyPickCards
            items={welcome}
            paperW={mmToWorld(page.w) * zoom}
            paperH={mmToWorld(page.h) * zoom}
          />
        ) : onData ? (
          // 数据页签下的空画布：一句话指向左边的数据文件，不放按钮（数据列表就在左边）；文件夹里有图时留一条文字链接回「素材」
          <EmptyState
            art="sheet"
            data-canvas-empty-data
            title={sg("emptyDataTitle")}
            secondary={
              hasAssets
                ? {
                    label: sg("emptyDataFigures", { count: welcome.length }),
                    onClick: () => setLeftTab("assets"),
                  }
                : undefined
            }
          />
        ) : (
          <EmptyState
            art="canvas"
            title={sg("emptyTitle")}
            // 素材清单还没回来时先按「有」说：那句「放文件进目录」是对空项目说的
            hint={sg(
              assetsLoaded && !hasAssets ? "emptyHintNoAssets" : "emptyHint",
            )}
            action={
              pickFile
                ? {
                    label: translate("prep.inputs.chooseFile", {
                      ns: "workspace",
                    }),
                    onClick: () => fileRef.current?.click(),
                  }
                : {
                    label: sg("addFigure"),
                    onClick: () => setLeftTab("assets"),
                  }
            }
            actionAlt={
              fromData
                ? {
                    label: sg("emptyFromData"),
                    onClick: () => setLeftTab("data"),
                  }
                : undefined
            }
            secondaryAlt={
              inTutorial || (drawAccess !== "early" && drawAccess !== "open")
                ? undefined
                : { label: sg("drawDiagram"), onClick: openMechanismDraw }
            }
            secondary={
              inTutorial
                ? undefined
                : {
                    label: sg("tryTutorial"),
                    onClick: () => void runTutorialEntry("canvas"),
                  }
            }
          />
        )}
        {pickFile && (
          <input
            ref={fileRef}
            type="file"
            multiple
            hidden
            accept={PICKABLE_ACCEPT}
            data-empty-file-input
            onChange={onPicked}
          />
        )}
      </div>
    </div>
  );
}
