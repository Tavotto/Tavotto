import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { CanvasStage } from '@/canvas/CanvasStage'
import { CanvasTabs } from '@/components/CanvasTabs'
import { CanvasToolbar } from '@/components/CanvasToolbar'
import { ZoomControls } from '@/components/ZoomControls'
import { CloseGuardDialog } from '@/components/CloseGuardDialog'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ExportDialog } from '@/components/ExportDialog'
import { ChartBindDialog } from '@/components/chart/ChartBindDialog'
import { Inspector } from '@/components/inspector/Inspector'
import { TimelinePreviewDialog } from '@/components/VersionDialog'
import { LayoutDialog } from '@/components/LayoutDialog'
import { CommandPalette } from '@/components/CommandPalette'
import { FigurePickerDialog } from '@/components/FigurePickerDialog'
import { NativeConfirmDialog } from '@/components/NativeConfirmDialog'
import { ScriptAnswersDialog } from '@/components/ScriptAnswersDialog'
import { ScriptInputDialog } from '@/components/ScriptInputDialog'
import { NativeSessionCards } from '@/components/NativeSessionCards'
import { RegistryDialog } from '@/components/RegistryDialog'
import { RelinkDialog } from '@/components/RelinkDialog'
import { SettingsDialog } from '@/components/SettingsDialog'
import { ProDialog } from '@/components/pro/ProDialog'
import { TelemetryConsentDialog } from '@/components/TelemetryConsentDialog'
import { ConnectAiHost } from '@/components/ConnectAiHost'
import { DiagnosticsSendHost } from '@/components/DiagnosticsSendHost'
import { ContactHost } from '@/components/contact/ContactHost'
import { ReviewHost } from '@/components/review/ReviewHost'
import { useReviewStore } from '@/store/reviewStore'
import { watchAgentAdditions } from '@/lib/agentMerge'
import { watchAgentPlans } from '@/store/agentPlanDiscovery'
import { useContactStore } from '@/store/contactStore'
import { ShortcutHelp } from '@/components/ShortcutHelp'
import { StyleDialog } from '@/components/StyleDialog'
import { ForeignScriptCard, PreparationCard } from '@/components/PreparationCard'
import { NamedNodeQuickBox } from '@/components/NamedNodeQuickBox'
import { LeftPanel } from '@/components/left/LeftPanel'
import { LeftRail } from '@/components/left/LeftRail'
import { CanvasHud, NotificationRail } from '@/components/StatusBar'
import { FeedbackCorner } from '@/components/FeedbackCorner'
import { PerfProbeHud } from '@/components/PerfProbeHud'
import { TopBar } from '@/components/TopBar'
import { UpdateNoticeDialog } from '@/components/UpdateNoticeDialog'
import { DependencyPrepareDialog } from '@/components/DependencyPrepareDialog'
import { ImportOriginDialog } from '@/components/ImportOriginDialog'
import { EngineEnvironmentDialog } from '@/components/EngineEnvironmentDialog'
import { ReadOnlyProjectPrompt } from '@/components/ReadOnlyProjectPrompt'
import { WorkdirConfirmDialog } from '@/components/WorkdirConfirmDialog'
import { MissingInputDialog } from '@/components/MissingInputDialog'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { EngineRenderSync, useEngineDocumentSync } from '@/hooks/useEngineSync'
import { PrewarmSync } from '@/hooks/usePrewarm'
import { startStyleBindingSync } from '@/store/styleBinding'
import { runMenuAction } from '@/hooks/menuActions'
import { useKeyboard } from '@/hooks/useKeyboard'
import { useWorkspaceLayout } from '@/hooks/useWorkspaceLayout'
import { useServerEvents } from '@/hooks/useServerEvents'
import { useJournalV2Sync } from '@/hooks/useJournalV2Sync'
import { usePickerHistory } from '@/hooks/usePickerHistory'
import { subscribePruneSelection } from '@/hooks/usePruneSelection'
import { ProjectPicker } from '@/components/ProjectPicker'
import { ProjectPackageInstallDialog } from '@/components/ProjectPackageInstallDialog'
import { NativeTutorial } from '@/components/onboarding/NativeTutorial'
import { startActivityTelemetry } from '@/lib/activityTelemetry'
import { HintCard } from '@/components/hints/HintCard'
import { startHintEngine } from '@/lib/onboarding/hints'
import { useAiStore } from '@/store/aiStore'
import { useAssetStore } from '@/store/assetStore'
import { startDocumentLoadSync, syncLoadedDocument } from '@/store/liveSync'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useProjectReadinessStore } from '@/store/projectReadinessStore'
import { useProjectStore } from '@/store/projectStore'
import '@/lib/dataFigureHost'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataDraft } from '@/components/datastudio/DataDraft'
import { RedrawPill } from '@/components/datastudio/RedrawPill'
import { useEnvStore } from '@/store/envStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { checkUpdateOnStartup } from '@/store/updateStore'
import { syncJournalCatalog } from '@/lib/journalCatalogSync'
import { restoreSession, startAutosave, useDocumentStore } from '@/store/documentStore'
import { startLayoutAutoReflow } from '@/store/actions'
import { startPageSizeFit } from '@/store/pageFit'
import { markWorkspaceOpenedAfter, startVersionCheckpoints } from '@/hooks/useVersionCheckpoints'
import { installDiagnosticsWiring } from '@/diagnostics/wiring'
import { installDiagnosticsDevHook } from '@/diagnostics'
import { useSelectionRouting } from '@/hooks/useSelectionRouting'
import { isRightOverlay, useUiStore } from '@/store/uiStore'
import { enterContested, startDocWindow } from '@/store/docWindow'
import { reportAutosaveFailure } from '@/store/saveFailureActions'
import { startValidation } from '@/store/validationStore'
import { startWorkspaceModeSync, useWorkspaceStore } from '@/store/workspace'
import { dragRegionProps, onDesktopMenu, onDesktopOpen } from '@/lib/desktop'
import { DURATION, usePresence } from '@/lib/motion'
import { applyOpenRequest, claimUrlOpenRequest } from '@/lib/openRequest'
import { hydrateExportDefaults } from '@/lib/exportDefaults'
import { initExitNotices } from '@/lib/exitNotices'
import { cancelStartupProbe } from '@/lib/startupProbe'
import { SourceBackedReviewDialog } from '@/components/SourceBackedReviewDialog'
import { SubmitDialog } from '@/components/submit/SubmitDialog'
import { fitStageNow } from '@/store/zoomToSelection'

export function App() {
  const phase = useProjectStore((s) => s.phase)

  useEffect(() => {
    void useProjectStore.getState().init()
    // 静默取一次版本状态（有新版本才弹 UpdateNoticeDialog、点顶栏圆点）。
    // 桌面与浏览器是两条互斥的升级通道，由 checkUpdateOnStartup 决定查哪一条
    checkUpdateOnStartup()
    // 远程期刊索引：静默同步一次（入口关着时什么都不发；失败退回缓存 / 种子，不弹错）
    void syncJournalCatalog()
    // 渲染环境状态：缺 matplotlib 时属性栏与设置里都要能给出引导
    void useEnvStore.getState().refresh()
    // 匿名用量统计的同意态。**只是读一下**——没同意之前后端一个事件都不发，
    // 连 install_id 都不会生成；同意态还是 unset 时由 TelemetryConsentDialog
    // 问一次（问之前同样什么都没发）。
    void useTelemetryStore.getState().load()
    // 「发送问题反馈」默认关闭；只问本机引擎开没开（不联网），设置页与隐私摘要读这一份
    const diagLoaded = useDiagSendStore.getState().load()
    // 「联系作者」（ADR 0143）：同样只问本机引擎开没开 + 未读回信数（不联网）；之后每 5 分钟刷新一次本机未读数
    void useContactStore.getState().load()
    const stopContactWatch = useContactStore.getState().watch()
    // 外部审阅（ADR 0187）：只问本机引擎开没开 + 未读数（不联网）；之后每 5 分钟刷新一次本机未读数
    void useReviewStore.getState().loadCapability()
    const stopReviewWatch = useReviewStore.getState().watch()
    // Agent 经插件往项目排版里加了标注（ADR 0208 §五）：回到前台 / 每分钟问一次，有就挂「并进来」胶囊
    const stopAgentMergeWatch = watchAgentAdditions()
    // Agent 经绑定会话出的建议方案（ADR 0217 §五）：同一个节奏，对得上窗口里开着的图就在助手面板出同一张待办卡
    const stopAgentPlanWatch = watchAgentPlans()
    // 引擎意外退出的修复卡 + 上次没正常退出的提示卡（ADR 0129）；后者等上面的能力读完再判
    const stopExitNotices = initExitNotices(diagLoaded)
    // 导出默认值以后端为准（#715 PR-B）：换了 origin 的本机缓存是空的，先从数据目录取回来。
    // 导出对话框 / 设置页同步读本机缓存，这一步在它们打开之前就落地了
    void hydrateExportDefaults()
    return () => {
      stopContactWatch()
      stopReviewWatch()
      stopAgentMergeWatch()
      stopAgentPlanWatch()
      stopExitNotices()
      cancelStartupProbe()
    }
  }, [])
  useDesktopMenu()
  useHandoff()
  usePickerHistory()

  // 启动探测中不闪 Picker；探测完没有项目 → Picker 接管整个界面
  // 探测中的空白屏也是窗框的一部分：桌面主窗口没有可拖的系统标题栏，没有拖动区窗口就拖不动
  if (phase === 'loading') return <div className="h-full bg-bg" {...dragRegionProps('self')} />
  // 首启询问挂在 Picker 与 Workspace **共同的**根上：还没打开项目的用户
  // 一样该被问到，而不是等他开了项目才弹
  if (phase === 'none')
    return (
      <>
        <ProjectPicker />
        <ProjectPackageInstallDialog />
        {/* 新手教程也挂在这一层：首启的欢迎页就出现在还没打开项目的主页上 */}
        <NativeTutorial />
        <TelemetryConsentDialog />
        <DiagnosticsSendHost />
        <ConnectAiHost />
        <ContactHost />
        {/* 「有新版本」也在这一层问：还没开项目的人一样该知道 */}
        <UpdateNoticeDialog />
        {/* 还没打开项目也可能收到一条 `tavotto run` 交接：那个终端正阻塞着，
            确认屏不能等到用户先挑完项目才出现 */}
        <NativeConfirmDialog />
        {/* 关窗询问闸也挂在这一层：它一挂上壳才开始拦关闭按钮，
            少了这一份，Project Picker 上点关闭要等一次看门狗超时 */}
        <CloseGuardDialog />
        {/* 通知轨也挂在这一层（它自己 absolute 贴底）：引擎退出的修复卡 / 上次没正常退出的提示卡
            不能等用户先打开项目才看得见。Workspace 分支里它在画布角位里，两个分支互斥，不会挂两份 */}
        <div data-picker-notification-host className="pointer-events-none fixed inset-0 z-canvas-chrome">
          <NotificationRail announceRole={null} />
        </div>
        {/* 右下角的问题反馈卡同理：上次没正常退出的那张要在选择页就看得见 */}
        <FeedbackCorner />
      </>
    )
  return <Workspace />
}

function Workspace() {
  const { t } = useTranslation('workspace')
  useKeyboard()
  useServerEvents()
  useJournalV2Sync()
  // 同步器的渲染态一侧挂在树尾的叶子 <EngineRenderSync /> 上：新图到达时渲染态要变
  // 两三回，挂在这里的话每一回都把整个工作区重画一遍（见 useEngineDocumentSync）
  useEngineDocumentSync()
  // 画布跟随样式（ADR 0081）：纯订阅、不画东西，挂一次
  useEffect(() => startStyleBindingSync(), [])
  useSelectionRouting()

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

  useEffect(() => {
    const assets = useAssetStore.getState().load()
    // 项目接入就绪度：与素材清单同一次后端计算的两个投影，一起取回来。
    // **只读诊断**——后端不跑用户脚本、不 probe、不写盘。
    void useProjectReadinessStore.getState().load()
    // 启动那次静默：探测失败不该在用户还没进设置页时弹东西
    void useAiStore.getState().loadCaps().catch(() => {})
    // 磁盘恢复是异步的：恢复到文档后重新适配视口
    const loaded = Promise.all([assets, restoreSession()]).then(([, restored]) => {
      if (restored) {
        fitStageNow()
      }
      // 素材清单与文档**都到齐**之后再对账：两个请求谁先回来是不定的，
      // 只挂在其中一个上就会有一半的时候拿着空清单去同步（= 什么都没做）
      syncLoadedDocument()
    })
    // 排版时间线的「打开项目」时刻：文档此刻才就位，时间线也已经在跑（ADR 0101 §3）；
    // 只打给启动时那个项目——回来之前切走了就丢（`markWorkspaceOpenedAfter`）
    const stopOpenMark = markWorkspaceOpenedAfter(loaded)
    const stopAutosave = startAutosave()
    // 挂载之后再换进来的文档（教程重开 / 载入画布文件 / 最近文档 …）同样要对账
    const stopLoadSync = startDocumentLoadSync()
    const stopPrune = subscribePruneSelection()
    const stopCheckpoints = startVersionCheckpoints()
    const stopReflow = startLayoutAutoReflow()
    // 换了画布尺寸 / 类型：视口按新页面重新取景（切标签、换文档各有自己的适配点）
    const stopPageFit = startPageSizeFit()
    // 工作区模式（单图编辑 / 多图排版）由激活画布上的图数推出：一个订阅在每次文档变化后对一遍，
    // 并在单图 ↔ 多图切换时动视口、说一句。不落本机——它是文档的纯函数
    const stopWorkspace = startWorkspaceModeSync()
    // 统一检查（ADR 0030）：**唯一的驱动点**。防抖 + 代次在 store 里，
    // 组件一个都不许自己跑一遍求值器
    const stopValidation = startValidation()
    // 诊断（ADR 0016）：只读订阅 + 开发态调试入口。**纯内存、不落盘、不上传**，
    // 只有用户点「导出诊断包」时这些事件才会进一个 zip
    const stopDiagnostics = installDiagnosticsWiring()
    installDiagnosticsDevHook()
    // 一次性提示引擎：订阅本地活动信号与 store，随工作台生命周期清理。不碰文档、不发请求（ADR 0040）。
    // 新手教程不再有引擎：三步原生教程（ADR 0136）的完成由教程界面在交互成功时直接记
    const stopHints = startHintEngine()
    // 活动信号 → 遥测的白名单映射（只有多选栏那一条；经同意态与后端白名单）
    const stopActivityTelemetry = startActivityTelemetry()
    // 失败 / 冲突提示与它们的出口按钮住在 `store/saveFailureActions.ts`（用例直接测那里）
    const onAutosaveError = (ev: Event) =>
      reportAutosaveFailure((ev as CustomEvent<{ id?: string; reason?: string }>).detail)
    // 同一份排版在另一个窗口也开着（ADR 0181）：这个后开的窗口先只读，画布中间的卡让用户选
    // （`DocWindowCard`）——不再弹红色提示
    const onDocConflict = (ev: Event) => enterContested((ev as CustomEvent<{ id?: string }>).detail?.id)
    const stopDocWindow = startDocWindow()
    // `tavotto run` 的会话活在后端进程里，比这个窗口长命：重开界面、SSE
    // 断线重连之后都要对一次账，否则一条还停在屏障上的会话在界面上就不存在
    // 了——而那个终端还在等人点「继续运行脚本」。
    const syncNative = () => {
      const root = useProjectStore.getState().project?.figures_dir
      void useNativeSessionStore.getState().refresh(root)
    }
    syncNative()
    window.addEventListener('mm:sse-open', syncNative)
    window.addEventListener('tavotto:autosave-error', onAutosaveError)
    window.addEventListener('tavotto:doc-conflict', onDocConflict)
    return () => {
      stopOpenMark()
      stopAutosave()
      stopLoadSync()
      stopPrune()
      stopCheckpoints()
      stopReflow()
      stopPageFit()
      stopWorkspace()
      stopValidation()
      stopDiagnostics()
      stopHints()
      stopActivityTelemetry()
      window.removeEventListener('mm:sse-open', syncNative)
      window.removeEventListener('tavotto:autosave-error', onAutosaveError)
      window.removeEventListener('tavotto:doc-conflict', onDocConflict)
      stopDocWindow()
    }
  }, [])

  return (
    <TooltipProvider>
      {/* 顶栏坐在灰色桌面上（2026-09-30 重设计）：底色是它自己给的 `bg`（2026-10-07 起不再由这里级联覆盖）。
          工作面板里没有任何提示条：长期状态在顶栏的芯片里，一次性消息在画布底部的浮动通知轨 */}
      <div className="flex h-full flex-col overflow-hidden bg-bg text-ink">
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
                    <div data-capsule className="pointer-events-auto rounded-full bg-surface shadow-pop">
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
        {/* 时间线预览 / 恢复对话框：与 Inspector 平级常驻，不随右栏开合、页签切换卸载（恢复在飞时它就是锁） */}
        <TimelinePreviewDialog />
        <ExportDialog />
        <ChartBindDialog />
        <SettingsDialog />
        <ProDialog />
        <LayoutDialog />
        <ProjectPackageInstallDialog />
        <StyleDialog />
        <RegistryDialog />
        {/* 渲染环境（脚本区「选择渲染环境」就地打开，不深链设置页） */}
        <EngineEnvironmentDialog />
        <FigurePickerDialog />
        <NativeConfirmDialog />
        {/* 来源驱动采用的对照确认（ADR 0139）：左原图右重画，确认才以重画为编辑基础 */}
        <SourceBackedReviewDialog />
        {/* 投稿核对（ADR 0216，高级功能 submission-pack）：入口在导出对话框左下与命令面板 */}
        <SubmitDialog />
        {/* 脚本里的 input()（ADR 0099）：等作答的问 + 记住的答案 */}
        <ScriptInputDialog />
        <ScriptAnswersDialog />
      <RelinkDialog />
        <TelemetryConsentDialog />
        <DiagnosticsSendHost />
        <ConnectAiHost />
        <ContactHost />
        <ReviewHost />
        {/* 意外错误 / 上次没正常退出的反馈卡：贴窗口右下角（不在画布的通知轨里） */}
        <FeedbackCorner />
        {/* 动画卡提示（ADR 0177）：同一个角、同一个宽度；反馈卡在场时让位 */}
        <HintCard />
        <UpdateNoticeDialog />
        <CommandPalette />
        <ShortcutHelp />
        <ConfirmDialog />
        {/* 首开要先选运行目录（U03）：渲染 store 把后端的「需要输入」交到 envStore，这里渲染 */}
        <WorkdirConfirmDialog />
        {/* 项目文件夹没有写入权限：打开时问一次要不要另存一份到自己的文件夹 */}
        <ReadOnlyProjectPrompt />
        <MissingInputDialog />
        {/* 跑前的依赖门（U04）：同一种「需要输入」，载荷在依赖修复 store 里，这里渲染 */}
        <DependencyPrepareDialog />
        <ImportOriginDialog />
        <CloseGuardDialog />
        {/* 三步原生新手教程（ADR 0136）：盖在工作台上的一整层，只在打开时出现 */}
        <NativeTutorial />
        <EngineRenderSync />
        {/* 打开项目后为第一张带脚本的图在后台预热渲染会话（ADR 0160）；叶子，不让 Workspace 订阅文档 */}
        <PrewarmSync />
      </div>
    </TooltipProvider>
  )
}

/**
 * 外部交接（`tavotto open` / Codex 插件）→ 打开项目 + 定位面板。
 *
 * 两条入口、一个执行体（lib/openRequest.ts）：
 *   * 地址栏 `?open=<stem>` —— 浏览器模式与桌面**首启**都走它。只认一次，
 *     且必须等 `phase === 'open'`：素材是从项目里扫出来的，项目还没就位时
 *     去找面板必然「找不到」，用户得到的就是一条假错误。
 *   * Tauri 事件 `tavotto:open` —— 桌面**再次**交接（单实例转发 argv）。
 *     它自带项目路径，所以在 Project Picker 上也能直接落地。
 *
 * `tavotto run` 的交接 ID（`?native=` / 事件里的 `native`）也走这两条——
 * 它与「打开哪张图」不互斥，落地后交给 nativeSessionStore 的确认队列。
 */
function useHandoff() {
  const phase = useProjectStore((s) => s.phase)

  useEffect(() => {
    if (phase !== 'open') return
    const req = claimUrlOpenRequest()
    if (req) void applyOpenRequest(req)
  }, [phase])

  useEffect(() => {
    let unlisten: (() => void) | undefined
    let disposed = false
    void onDesktopOpen((p) => {
      void applyOpenRequest({
        project: p.project,
        stem: p.stem,
        pick: p.pick,
        native: p.native,
      })
    }).then((u) => {
      if (disposed) u()
      else unlisten = u
    })
    return () => {
      disposed = true
      unlisten?.()
    }
  }, [])
}

/**
 * 系统菜单（Tauri 壳）→ 现有 store action 的转发。浏览器模式下是空订阅。
 * 分派与让位判断在 `hooks/menuActions.ts`——菜单加速键（⌘Z 等）在桌面里会先于
 * keydown 被吃掉，那里是唯一入口。
 */
function useDesktopMenu() {
  useEffect(() => {
    let unlisten: (() => void) | undefined
    let disposed = false
    void onDesktopMenu(runMenuAction).then((u) => {
      if (disposed) u()
      else unlisten = u
    })
    return () => {
      disposed = true
      unlisten?.()
    }
  }, [])
}
