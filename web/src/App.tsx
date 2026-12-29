import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CloseGuardDialog } from '@/components/CloseGuardDialog'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { OriginPagePicker } from '@/components/OriginPagePicker'
import { OriginPageReference } from '@/components/OriginPageReference'
import { ExportDialog } from '@/components/ExportDialog'
import { TimelinePreviewDialog } from '@/components/VersionDialog'
import { LayoutDialog } from '@/components/LayoutDialog'
import { CommandPalette } from '@/components/CommandPalette'
import { FigurePickerDialog } from '@/components/FigurePickerDialog'
import { NativeConfirmDialog } from '@/components/NativeConfirmDialog'
import { ScriptAnswersDialog } from '@/components/ScriptAnswersDialog'
import { ScriptInputDialog } from '@/components/ScriptInputDialog'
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
import { WorkspaceFrame } from '@/components/WorkspaceFrame'
import { StyleDialog } from '@/components/StyleDialog'
import { NotificationRail } from '@/components/StatusBar'
import { FeedbackCorner } from '@/components/FeedbackCorner'
import { FeatureAnnouncementHost } from '@/components/announce/FeatureAnnouncementHost'
import { UpdateNoticeDialog } from '@/components/UpdateNoticeDialog'
import { DependencyPrepareDialog } from '@/components/DependencyPrepareDialog'
import { ImportOriginDialog } from '@/components/ImportOriginDialog'
import { EngineEnvironmentDialog } from '@/components/EngineEnvironmentDialog'
import { ProjectRelocateHost } from '@/components/ProjectRelocateHost'
import { ReadOnlyProjectPrompt } from '@/components/ReadOnlyProjectPrompt'
import { WorkdirConfirmDialog } from '@/components/WorkdirConfirmDialog'
import { MissingInputDialog } from '@/components/MissingInputDialog'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { Button } from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import { useSourceStyleBackfill } from '@/store/sourceStyleBackfill'
import { EngineRenderSync, useEngineDocumentSync } from '@/hooks/useEngineSync'
import { PrewarmSync } from '@/hooks/usePrewarm'
import { startStyleBindingSync } from '@/store/styleBinding'
import { runMenuAction } from '@/hooks/menuActions'
import { useKeyboard } from '@/hooks/useKeyboard'
import { useServerEvents } from '@/hooks/useServerEvents'
import { useJournalV2Sync } from '@/hooks/useJournalV2Sync'
import { usePickerHistory } from '@/hooks/usePickerHistory'
import { subscribePruneSelection } from '@/hooks/usePruneSelection'
import { ProjectPicker } from '@/components/ProjectPicker'
import { ProjectPackageInstallDialog } from '@/components/ProjectPackageInstallDialog'
import { StoryHost } from '@/components/onboarding/StoryHost'
import { startActivityTelemetry } from '@/lib/activityTelemetry'
import { HintCard } from '@/components/hints/HintCard'
import { RenderFailureCard } from '@/components/RenderFailureCard'
import { RepairEnvironmentDialog } from '@/components/RepairEnvironmentDialog'
import { startHintEngine } from '@/lib/onboarding/hints'
import { useAiStore } from '@/store/aiStore'
import { startDocumentLoadSync, syncLoadedDocument } from '@/store/liveSync'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useProjectReadinessStore } from '@/store/projectReadinessStore'
import { useProjectStore } from '@/store/projectStore'
import '@/lib/dataFigureHost'
import { refreshStartupEnvironment } from '@/store/envStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { checkUpdateOnStartup } from '@/store/updateStore'
import { loadOriginSwitch } from '@/lib/originSwitch'
import { syncJournalCatalog } from '@/lib/journalCatalogSync'
import { restoreSession, startAutosave } from '@/store/documentStore'
import { startLayoutAutoReflow } from '@/store/actions'
import { startPageSizeFit } from '@/store/pageFit'
import { markWorkspaceOpenedAfter, startVersionCheckpoints } from '@/hooks/useVersionCheckpoints'
import { installDiagnosticsWiring } from '@/diagnostics/wiring'
import { installDiagnosticsDevHook } from '@/diagnostics'
import { useSelectionRouting } from '@/hooks/useSelectionRouting'
import { enterContested, startDocWindow } from '@/store/docWindow'
import { reportAutosaveFailure } from '@/store/saveFailureActions'
import { startValidation } from '@/store/validationStore'
import { startWorkspaceModeSync } from '@/store/workspace'
import { listenActivateLinks } from '@/lib/activateLink'
import { dragRegionProps, onDesktopMenu, onDesktopOpen } from '@/lib/desktop'
import { applyOpenRequest, loadWorkspacePanels } from '@/lib/openRequest'
import { hydrateExportDefaults } from '@/lib/exportDefaults'
import { initExitNotices } from '@/lib/exitNotices'
import { cancelStartupProbe, startupProbeEpoch } from '@/lib/startupProbe'
import { SourceBackedReviewDialog } from '@/components/SourceBackedReviewDialog'
import { QuickLayoutPanel } from '@/components/quickLayout/QuickLayoutPanel'
import { SubmitDialog } from '@/components/submit/SubmitDialog'
import { PaletteLibraryDialog } from '@/components/palette/PaletteLibraryDialog'
import { fitStageNow } from '@/store/zoomToSelection'

/** 只重复项目探测。会话已经建立，不能重载页面、重放登录凭证或重启引擎。 */
async function checkStartupProject(): Promise<void> {
  const ready = useProjectStore.getState().init()
  const mine = startupProbeEpoch()
  await ready
  if (mine === startupProbeEpoch() && useProjectStore.getState().phase !== 'loading') {
    void refreshStartupEnvironment()
  }
}

function StartupProjectView() {
  const { t } = useTranslation('workspace')
  const issue = useProjectStore((s) => s.startupIssue)
  const chooseProject = useProjectStore((s) => s.chooseProjectAfterFailure)
  const [waiting, setWaiting] = useState(false)
  useEffect(() => {
    const timer = setTimeout(() => setWaiting(true), 250)
    return () => clearTimeout(timer)
  }, [])

  return (
    <div className="flex h-full items-center justify-center bg-bg p-4" {...dragRegionProps('self')}>
      {issue ? (
        <div role="alert" data-project-check={issue} className="flex w-[420px] max-w-full flex-col gap-4 rounded-panel bg-surface p-5 shadow-dialog">
          <h1 className="type-heading">
            {issue === 'timeout' ? t('boot.projectTimeout') : issue === 'session'
              ? t('boot.sessionUnauthenticated') : t('boot.projectUnavailable')}
          </h1>
          <div className="flex flex-wrap justify-end gap-2">
            {issue !== 'session' && (
              <Button data-project-check-picker variant="secondary" onClick={chooseProject}>{t('boot.chooseProject')}</Button>
            )}
            <Button data-project-check-retry variant="primary" onClick={() => {
              const state = useProjectStore.getState()
              if (state.phase === 'loading' && state.startupIssue && !state.switching) return checkStartupProject()
            }}>{t('boot.retryProject')}</Button>
          </div>
        </div>
      ) : waiting && (
        <div role="status" data-project-check="waiting" className="flex items-center gap-2 text-sm text-ink-2">
          <Spinner />
          {t('boot.checkingProject')}
        </div>
      )}
    </div>
  )
}

export function App() {
  const phase = useProjectStore((s) => s.phase)

  useEffect(() => {
    // 先认领项目再查环境，避免未绑定项目的旧快照落到这次打开的项目里。
    void checkStartupProject()
    // 静默取一次版本状态（有新版本才弹 UpdateNoticeDialog、点顶栏圆点）。
    // 桌面与浏览器是两条互斥的升级通道，由 checkUpdateOnStartup 决定查哪一条
    void loadOriginSwitch()
    checkUpdateOnStartup()
    // 远程期刊索引：静默同步一次（入口关着时什么都不发；失败退回缓存 / 种子，不弹错）
    void syncJournalCatalog()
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
  useActivateLinks()
  usePickerHistory()

  // 启动探测中不闪 Picker；探测完没有项目 → Picker 接管整个界面
  if (phase === 'loading') return <StartupProjectView />
  // 首启询问挂在 Picker 与 Workspace **共同的**根上：还没打开项目的用户
  // 一样该被问到，而不是等他开了项目才弹
  if (phase === 'none')
    return (
      // 设置对话框里有 Tooltip：这一层也要有自己的 TooltipProvider（工作区那一层在 Workspace 里）
      <TooltipProvider>
        <ProjectPicker />
        {/* 从主页打开下一项目时，上一份排版可能只剩内存稿。与工作区互斥，保留同一个取消出口。 */}
        <ConfirmDialog />
        <ProjectPackageInstallDialog />
        {/* 新手引导也挂在这一层：首启就出现在还没打开项目的主页上（ADR 0229） */}
        <StoryHost />
        <TelemetryConsentDialog />
        <DiagnosticsSendHost />
        <ConnectAiHost />
        <ContactHost />
        {/* 设置也挂在这一层：菜单「设置… / 检查更新… 」在主页同样要有反应（来信 TVM-3W7D）。
            只摆不依赖项目的分区（`sectionsFor`）；关于页的「高级版」入口要能落地，ProDialog 跟着挂 */}
        <SettingsDialog />
        <ProDialog />
        {/* 设置「通用」里的「快捷键」按钮、菜单「快捷键帮助」在主页也要能打开（Codex #3036） */}
        <ShortcutHelp />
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
          <NotificationRail announceRole={null} onPicker />
        </div>
        {/* 右下角的问题反馈卡同理：上次没正常退出的那张要在选择页就看得见 */}
        <FeedbackCorner />
      </TooltipProvider>
    )
  return <Workspace />
}

function Workspace() {
  useKeyboard()
  useServerEvents()
  useJournalV2Sync()
  useSourceStyleBackfill()
  // 同步器的渲染态一侧挂在树尾的叶子 <EngineRenderSync /> 上：新图到达时渲染态要变
  // 两三回，挂在这里的话每一回都把整个工作区重画一遍（见 useEngineDocumentSync）
  useEngineDocumentSync()
  // 画布跟随样式（ADR 0081）：纯订阅、不画东西，挂一次
  useEffect(() => startStyleBindingSync(), [])
  useSelectionRouting()


  useEffect(() => {
    const assets = loadWorkspacePanels()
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

  // 选中、拖动、编辑都会更新上面的同步器。工作台骨架不读取这些值，
  // 保持它的 JSX 引用稳定，让各面板和对话框只随自己的订阅、状态和上下文更新。
  return useMemo(() => (
    <TooltipProvider>
      {/* 顶栏坐在灰色桌面上（2026-09-30 重设计）：底色是它自己给的 `bg`（2026-10-07 起不再由这里级联覆盖）。
          工作面板里没有任何提示条：长期状态在顶栏的芯片里，一次性消息在画布底部的浮动通知轨 */}
      <div className="flex h-full flex-col overflow-hidden bg-bg text-ink">
        <WorkspaceFrame />
        {/* 时间线预览 / 恢复对话框：与 Inspector 平级常驻，不随右栏开合、页签切换卸载（恢复在飞时它就是锁） */}
        <TimelinePreviewDialog />
        <ExportDialog />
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
        <QuickLayoutPanel />
        <PaletteLibraryDialog />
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
        {/* 图渲染失败卡：同一个角、同一个宽度；反馈卡在场时让位（反馈卡 > 失败卡 > 动画卡） */}
        <RenderFailureCard />
        {/* 动画卡提示（ADR 0177）：同一个角、同一个宽度；反馈卡与失败卡在场时让位 */}
        <HintCard />
        <UpdateNoticeDialog />
        {/* 升级后介绍一项新功能（ADR 0254）：只出一次，让位给上面所有对话框 */}
        <FeatureAnnouncementHost />
        <CommandPalette />
        <ShortcutHelp />
        <ConfirmDialog />
        <OriginPagePicker />
        <OriginPageReference />
        {/* 首开要先选运行目录（U03）：渲染 store 把后端的「需要输入」交到 envStore，这里渲染 */}
        <WorkdirConfirmDialog />
        {/* 项目文件夹没有写入权限：打开时问一次要不要另存一份到自己的文件夹 */}
        <ReadOnlyProjectPrompt />
        {/* 项目文件夹被改名 / 挪走后「重新选择文件夹」的浏览器版目录浏览器（桌面壳用系统选择器） */}
        <ProjectRelocateHost />
        <MissingInputDialog />
        {/* 跑前的依赖门（U04）：同一种「需要输入」，载荷在依赖修复 store 里，这里渲染 */}
        <DependencyPrepareDialog />
        {/* 缺一个包的一键修复：同一个「准备环境」外壳，正文是属性栏那张修复卡（失败卡的「一键修复」打开它） */}
        <RepairEnvironmentDialog />
        <ImportOriginDialog />
        <CloseGuardDialog />
        {/* 故事线新手引导（ADR 0229）：盖在工作台上的一整层，只在打开时出现 */}
        <StoryHost />
        <EngineRenderSync />
        {/* 打开项目后为第一张带脚本的图在后台预热渲染会话（ADR 0160）；叶子，不让 Workspace 订阅文档 */}
        <PrewarmSync />
      </div>
    </TooltipProvider>
  ), [])
}

/**
 * 外部交接（`tavotto open` / Codex 插件）→ 打开项目 + 定位面板。
 *
 * 两条入口、一个执行体（lib/openRequest.ts）：
 *   * 地址栏 `?open=<stem>` 在项目打开、Workspace 挂载时由 loadWorkspacePanels 认领。
 *   * Tauri 事件 `tavotto:open` —— 桌面**再次**交接（单实例转发 argv）。
 *     它自带项目路径，所以在 Project Picker 上也能直接落地。
 *
 * `tavotto run` 的交接 ID（`?native=` / 事件里的 `native`）也走这两条——
 * 它与「打开哪张图」不互斥，落地后交给 nativeSessionStore 的确认队列。
 */
function useHandoff() {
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

/** 官网「在 Tavotto 中激活」链接（`tavotto://activate`）到达：打开 Pro 页并预填激活码（ADR 0242）。只预填、不提交。 */
function useActivateLinks() {
  useEffect(() => listenActivateLinks(), [])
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
