import { useTranslation } from 'react-i18next'
import { CanvasStage } from '@/canvas/CanvasStage'
import { CanvasTabs } from '@/components/CanvasTabs'
import { BrushArm } from '@/components/brush/BrushArm'
import { CanvasToolbar } from '@/components/CanvasToolbar'
import { ZoomControls } from '@/components/ZoomControls'
import { Inspector } from '@/components/inspector/Inspector'
import { NativeSessionCards } from '@/components/NativeSessionCards'
import { ForeignScriptCard, PreparationCard } from '@/components/PreparationCard'
import { NamedNodeQuickBox } from '@/components/NamedNodeQuickBox'
import { LeftPanel } from '@/components/left/LeftPanel'
import { LeftRail } from '@/components/left/LeftRail'
import { CanvasHud, NotificationRail } from '@/components/StatusBar'
import { PerfProbeHud } from '@/components/PerfProbeHud'
import { TopBar } from '@/components/TopBar'
import { DataDraft } from '@/components/datastudio/DataDraft'
import { RedrawPill } from '@/components/datastudio/RedrawPill'
import { useWorkspaceLayout } from '@/hooks/useWorkspaceLayout'
import { DURATION, usePresence } from '@/lib/motion'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useDocumentStore } from '@/store/documentStore'
import { isRightOverlay, useUiStore } from '@/store/uiStore'
import { useWorkspaceStore } from '@/store/workspace'

/**
 * 工作台的界面骨架：顶栏 + 左轨 + 左抽屉 + 工作面板（画布标签行、画布 / 「数据」临时标签、属性栏）。
 * 只有布局与界面本身，不挂任何启动副作用（自动保存、会话恢复、SSE、检查……都在 `App.tsx` 的 `Workspace` 里），
 * 所以别处要渲染同一份工作台界面时可以直接复用它。
 */
export function WorkspaceFrame() {
  const { t } = useTranslation('workspace')
  // 快速编辑不显示画布标签行：那是排版的语言（哪几张版、当前在哪一张），
  // 而这条工作流里用户面对的只有一张图。
  const fastEdit = useWorkspaceStore((s) => s.mode === 'fast_edit')
  // 模式按画布各自判：单图编辑的这一张画布若还有别的画布，标签行要留着，否则切不走
  const multiCanvas = useDocumentStore((s) => s.canvases.length > 1)
  // 「数据」临时标签开着时标签栏一定要有（快速编辑只有一张画布时本来不显示）
  const dataDraftOpen = useDataFigureStore((s) => s.draftOpen)
  const dataDraftActive = useDataFigureStore((s) => s.draftActive)
  const showTabs = !fastEdit || multiCanvas || dataDraftOpen
  const leftOpen = useUiStore((s) => s.leftOpen)
  const rightOpen = useUiStore((s) => s.rightOpen)
  const layoutKind = useWorkspaceLayout()
  const overlay = layoutKind === 'narrow'
  // 属性栏 < 1280 且没固定时也是覆盖层（G1）；左抽屉与遮罩仍只在 narrow 覆盖
  const rightOverlay = useUiStore(isRightOverlay)
  // 收起时先把退场播完再卸载；退场时长与 --animate-drawer-out 同源
  const left = usePresence(leftOpen, DURATION.fast)
  const right = usePresence(rightOpen, DURATION.fast)
  const scrim = usePresence(overlay && (leftOpen || rightOpen), DURATION.fast)

  return (
    <>
    <TopBar />
    <div className="relative flex min-h-0 flex-1">
      <LeftRail />
      {/* 窄屏时抽屉盖在画布上（绝对定位在轨道右侧），画布宽度不被侵占 */}
      {left.mounted && <LeftPanel overlay={overlay} state={left.state} />}
      {/* 工作面板（2026-09-30 重设计，参照 OpenBitFun）：灰色桌面上放导航，作品放进这一块
          白色圆角面板——画布标签行 + 画布 + 属性栏。画布灰直接铺到面板边缘、由面板圆角裁切，
          不留一圈白边；标签行与属性栏页签条同高 44，底边 hairline 连成一条 */}
      <div
        data-work-panel
        className="relative mb-2 mr-2 flex min-w-0 flex-1 overflow-hidden rounded-panel bg-surface shadow-card"
      >
        <div className="relative flex min-w-0 flex-1 flex-col">
          {/* 工作面板里不再有提示条（2026-10-16 UI 2.0）：文档的事（冲突 / 保存失败……）在顶栏的文档状态芯片里，
              项目接入状态在项目名后面的胶囊里，「构建版本不一致」是顶栏右侧的 `BuildMismatchChip`——
              没有任何东西会在这里插进一行把画布往下推 */}
          {showTabs && <CanvasTabs />}
          <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
            <CanvasStage />
            <BrushArm />
            {/* 画布视口的浮层按角位摆（2026-10-07 设计审计 §10.1）：四个角各 12px 内距、每角一个堆叠容器。
                底部居中 = 浮动工具条 + 通知轨；左下 = HUD（工具提示）；顶部居中 = 工作区上下文条（CanvasStage 里）；
                右上 = 一个容器从上往下：缩放（快速编辑没有标签行时）→ `tavotto run` 会话卡 → 性能探针。
                此前右上三者各自 absolute（right-2 / right-3、z 10 / 20 / 30）互相压 */}
            {/* 「数据」临时标签激活时画布被盖住：工具条 / 缩放 / 提示这些画布上的浮物不画；通知轨与准备卡照常（出图期间的通知不能被盖住） */}
            {!dataDraftActive && <CanvasToolbar />}
            {/* 刚用「数据」画出这张图时：工具条上方一枚「用 X 画的 · 换个画法」，只在这一次会话里出现 */}
            <RedrawPill />
            {!dataDraftActive && (
            <div
              data-canvas-corner="top-right"
              className="pointer-events-none absolute right-3 top-3 z-canvas-chrome flex max-h-[calc(100%-1.5rem)] w-72 max-w-[calc(100%-1.5rem)] flex-col items-end gap-2"
            >
              {!showTabs && (
                // data-capsule：胶囊里的输入框跟着变成胶囊（fieldBox 的 in-data-capsule）
                <div data-capsule className="pointer-events-auto rounded-full glass-chrome shadow-pop">
                  <ZoomControls />
                </div>
              )}
              <NativeSessionCards />
              <PerfProbeHud />
            </div>
            )}
            {!dataDraftActive && <CanvasHud />}
            <NotificationRail besideInspector />
            {/* 准备引导卡（T13b）：所有「准备并打开」入口共用的一张浮动卡，画布右下、浮动工具条上方；
                不占布局（页面不下移），缩成角标 / 收起只改呈现 */}
            <PreparationCard />
            {/* R / MATLAB 脚本的入口卡（ADR 0143 修订）：它出现时 PreparationCard 自己让开 */}
            <ForeignScriptCard />
            {/* 「数据」临时标签激活时盖在画布位置上的内容区（画布与文档原样不动；不激活时不渲染任何东西） */}
            <DataDraft />
          </div>
        </div>
        {right.mounted && <Inspector overlay={rightOverlay} state={right.state} />}
        {/* ⌥⌘S 命名小框：挂在工作面板里，居中于面板自己（不是整行，左栏 / 属性栏开合都不偏） */}
        <NamedNodeQuickBox />
      </div>
      {scrim.mounted && (
        <button
          // `data-scrim` 是「左抽屉此刻是覆盖式的、盖住了它下面的东西」这件事
          // 的稳定判据（e2e 用它决定绕不绕过指针拦截）；aria-label 是本地化文案，
          // 不能当选择器（与 LeftRail 的 data-rail 同一条约定）
          data-scrim
          aria-label={t('scrim.collapse')}
          data-state={scrim.state}
          onClick={() => {
            const ui = useUiStore.getState()
            if (ui.leftOpen) ui.toggleLeft()
            if (ui.rightOpen) ui.toggleRight()
          }}
          className="absolute inset-0 z-canvas-chrome cursor-default bg-shadow/10 data-[state=open]:animate-fade-in data-[state=closed]:animate-fade-out"
        />
      )}
    </div>
    </>
  )
}
