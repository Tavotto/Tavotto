import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { current } from 'immer'
import { followedSource, setSourceOverrides, sourceOverridesOf } from '@/lib/overrideCounts'
import { useTranslation } from 'react-i18next'
import {
  BookOpen,
  Check,
  CircleDashed,
  ChevronDown,
  CircleAlert,
  Download,
  Ellipsis,
  HardDrive,
  Images,
  Info,
  Lock,
  Redo2,
  Undo2,
  RotateCcwClock,
  FolderOpen,
  TriangleAlert,
} from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import {
  newBlankDocument,
  setOverrides,
  upsertOverrides,
  openRecentEntry,
  setDocumentName,
} from '@/store/actions'
import { runUndoRedo } from '@/hooks/useKeyboard'
import { PRODUCT_NAME } from '@/lib/brand'
import { dragRegionProps, isDesktop, TRAFFIC_LIGHTS_INSET, WINDOW_CONTROLS_INSET, revealExportedFile, windowChrome } from '@/lib/desktop'
import { keyOf } from '@/lib/keymap'
import { foreignProjectLabel } from '@/lib/projectLabel'
import { apiUrlFor, currentProjectId } from '@/lib/session'
import { focusLayoutPanel } from '@/store/workspace'
import { ApiError, EngineError, backendErrorMsg, engineRender, originCopyPageError, originAxesLayoutEdit, originGuideRotationResets, originSourceLayoutEdit, originSpatialLayoutEdit, originLayerCaptionEdits, originSolidTextEdits, originSectorLabelsEdit, originSectorSizeEdits, originLegendLayoutEdits, originLegendMetricEdit, originPositionEdits, originAxisStyleEdits, originPreviewOriginals, saveOriginCopy } from '@/lib/api'
import { msg } from '@/i18n'
import { useSelectionStore } from '@/store/selectionStore'
import { showOriginPageReference } from '@/store/originPageReference'
import { originNotSavedMessage } from '@/lib/originNotSaved'
import { exactPanelRender, renderKeyOf, useExactPanelRender, useRenderStore } from '@/store/renderStore'
import type { PanelObject } from '@/types/document'
import { bindingForProject } from '@/lib/projectFile'
import { useProjectStore } from '@/store/projectStore'
import { useAssetStore } from '@/store/assetStore'
import { AppMenuButton } from './AppMenuButton'
import { HomeButton, ProjectSwitcher } from './ProjectSwitcher'
import { useWriteBackMenuEntry } from './inspector/UpdateSourceButton'
import { usePalette } from '@/components/CommandPalette'
import { runTutorialEntry, tutorialEntry } from '@/lib/onboarding/tutorial'
import { refreshProjectNow } from '@/store/liveSync'
import { bannerReport, useProjectReadinessStore } from '@/store/projectReadinessStore'
import { allEditable, pendingCount } from '@/lib/readinessText'
import { useChartFileIds } from '@/lib/chartFiles'
import { chartsEditable, scopeReadiness } from '@/lib/figureGroup'
import {
  discardLocalCopy,
  captureDocumentPreviewOwner,
  dismissDocNotice,
  isProjectConflictActive,
  isProjectNoticeActive,
  recoverLocalCopy,
  saveNow,
  useDocumentStore,
} from '@/store/documentStore'
import { runStatusSave } from '@/store/actions'
import { KeepVersionButton, keepVersionFromMenu, useKeepVersionButtonShown } from '@/components/KeepVersionButton'
import { startRelocate } from '@/store/projectRelocate'
import { useOnboardingStore } from '@/store/onboardingStore'
import { checkNewerBuild } from '@/store/failureExit'
import { feedbackAction, importAndPlace, planIntake, reportImageResult, reportProblems } from '@/lib/canvasFileIntake'
import { useDiagSendStore } from '@/store/diagSendStore'
import { exportPackage, openPackageWithRetry } from '@/store/packageActions'
import { useUiStore } from '@/store/uiStore'
import { useUpdateStore } from '@/store/updateStore'
import { BrandMark } from './ui/BrandMark'
import { Button } from './ui/Button'
import { Menu, MenuItem, MenuLabel, MenuSeparator, MenuSub } from './ui/Menu'
import { Popover } from './ui/Popover'
import { TextInput } from './ui/Input'
import { Tip } from './ui/Tooltip'
import { useRenameFocusReturn } from './ui/useRenameFocusReturn'
import type { StatusTone } from './ui/Notice'
import { BuildMismatchChip } from './BuildMismatchChip'
import { CanvasPackageDialog } from './CanvasPackageDialog'
import { DesktopUpdateChip } from './DesktopUpdateChip'
import { TutorialChip, useTutorialChipVisible } from './onboarding/TutorialChip'
import { ContactButton } from './contact/ContactButton'
import { ReviewButton } from './review/ReviewButton'
import { ConflictActions, ConflictDetail, hasDiskSummary } from './DocumentBanner'
import { RestoreIssueBody, RestoreMetaBody } from './RestoreIssueBody'
import { useAppName } from '@/hooks/useAppName'
import { useWindowFullscreen } from '@/hooks/useWindowChrome'
import { SQUEEZE, TopBarSqueezeContext, useTopBarSqueeze, useTopBarSqueezeLevel } from './topBarSqueeze'
import { appliedUiScale, onUiScaleApplied } from '@/lib/uiScale'
import { cn } from '@/lib/utils'
import { journalCatalogUi } from '@/lib/journalUi'
import { useOriginSwitch } from '@/lib/originSwitch'
import { formatMessage, t as translate } from '@/i18n'
import { formatTime } from '@/i18n/format'
import { useFormatMessage } from '@/i18n/react'

/**
 * macOS 的红绿灯由系统画、大小与位置不随界面大小变：让位宽度折回屏幕上的 88，放大档里这一行也保持
 * 屏幕上的 44 高（125% 时内高 35.2，28px 控件仍放得下），红绿灯才始终居中。
 */
const overlayBarStyle = (k: number) => ({ paddingLeft: TRAFFIC_LIGHTS_INSET / k, ...(k === 1 ? {} : { height: 44 / k }) })

export function TopBar() {
  // macOS 全屏：红绿灯收起，左侧让位的那段随之收回（进入方向过渡走 motion token，reduced-motion 下全局硬切；退出方向立即恢复）
  const fullscreen = useWindowFullscreen()
  // 写回原始文件住在「⋯」第一项；它的窗口挂在菜单外面（菜单一合上，项就卸载）
  const writeBack = useWriteBackMenuEntry()
  const headerRef = useRef<HTMLElement>(null)
  const leftRef = useRef<HTMLDivElement>(null)
  const rightRef = useRef<HTMLDivElement>(null)
  // 左上角是应用名出现的地方（ADR 0234）：测试版叫「Tavotto Beta」。通道归后端，没拿到状态按产品名
  const appName = useAppName()
  const uiScale = useSyncExternalStore(onUiScaleApplied, appliedUiScale)
  const squeeze = useTopBarSqueezeLevel(headerRef, leftRef, rightRef, useTopBarSqueezeKey())
  return (
    // `data-topbar`：顶栏的稳定机器标识（e2e 量它里面的按钮，不认 <header> 标签）
    // 顶栏坐在灰色桌面上（2026-09-30 重设计）：底色就是桌面色 `bg`，不再由 App 的级联补丁覆盖（2026-10-07 审计 §4.1）。
    // 窄于 900：两段之间的空隙与两侧内边距收紧（12 → 6、12 → 8），段内按钮间距也收到 4——600 宽下仍要放下
    // 首页胶囊 / 面包屑 / 状态芯片 / 时间线 | 撤销重做 / 导出 / 更多（e2e/topbar-narrow.spec.ts）
    // 窗框（`lib/desktop.ts` 的 `windowChrome`）：macOS 的红绿灯就坐在这一行最左——左内边距让给它们
    // （行内样式压过窄屏那档 px），空白处是拖动区；Windows 的应用菜单是最左那颗「菜单」按钮，
    // 右侧让给右上角的窗口按钮（`WindowControls`，与顶栏同高）。
    // 900 以上放不下时按 `topBarSqueeze` 的顺序逐级收起（多语言下字宽差一倍，固定断点挡不住）
    <TopBarSqueezeContext.Provider value={squeeze}>
      <header
        ref={headerRef}
        data-topbar
        data-topbar-squeeze={squeeze}
        {...dragRegionProps()}
        style={
          windowChrome() === 'overlay' && !fullscreen
            ? overlayBarStyle(uiScale)
            : windowChrome() === 'menu-button'
              ? { paddingRight: WINDOW_CONTROLS_INSET }
              : undefined
        }
        className={cn(
          'flex h-11 shrink-0 items-center justify-between gap-3 bg-bg px-3 max-[899px]:gap-1.5 max-[899px]:px-2',
          // 只有进入全屏方向有过渡；退出时红绿灯马上回来，占位必须立刻恢复（否则控件会压在红绿灯下）
          fullscreen && 'transition-[padding-left] duration-base',
        )}
      >
        <div ref={leftRef} className="flex min-w-0 flex-1 items-center gap-1.5 max-[899px]:gap-1">
          <AppMenuButton />
          {/* 品牌并进「回到项目列表」（2026-10-07 设计审计 §10.1 P2）：左上角一颗胶囊 = 标 + 产品名，点它离开这里。
            窄于 900 只留标（名字给读屏，可达名本来就是「回到项目列表」） */}
          <HomeButton>
            <BrandMark size={18} />
            <span className="font-medium tracking-tight max-[899px]:sr-only">{appName}</span>
          </HomeButton>
          {/* 项目（图库目录）→ 文档（画布）：从大到小，与对象层级一致 */}
          <ProjectSwitcher />
          {/* 项目锚点（2026-10 设计审计第二轮）：项目的事实贴在项目名后面——此前是工作面板里的一条提示条 */}
          <ProjectStatusPill />
          {/* 项目 / 文档是一条面包屑（2026-09-15 打磨批次 F）：一个斜杠，不是竖线加两个 chip */}
          <span aria-hidden className="type-meta shrink-0 select-none">
            /
          </span>
          <DocumentMenu />
          <KeepVersionButton />
          <JournalChip />
          {/* 保存状态排在最后：它的宽度随字变，放中间时要留一段空位，「已保存」后面就空出一截（第十九批） */}
          <SaveStateLabel />
        </div>

        {/* 撤销 / 重做挨着导出（2026-10-07 设计审计 §10.1 P2）：此前孤零零在顶栏正中，离它撤的东西（左边的文档）
          与紧接着要做的事（导出）都远。缩放在画布标签行、画布工具在画布底部的浮动工具条（2026-09-30 A1）；
          导出是顶栏唯一填色主动作 */}
        <div ref={rightRef} className="flex min-w-0 shrink-0 items-center justify-end gap-2 max-[899px]:gap-1">
          <TutorialChip />
          <DesktopUpdateChip />
          <BuildMismatchChip />
          <UndoRedo />
          {/* 联系作者（ADR 0145）：撤销重做与导出之间的次级胶囊，不抢导出这颗主按钮；窄于 900 只留图标。
            引擎说关着（`TAVOTTO_NO_CONTACT=1`）就不渲染 */}
          <ContactButton placement="topbar" />
          {/* 分享审阅（ADR 0187）：导出左边的次级胶囊；功能关着不渲染 */}
          <ReviewButton iconOnly={squeeze >= SQUEEZE.reviewIcon} />
          <ExportButton />
          <MoreMenu writeBackItem={writeBack.item} />
          {writeBack.dialog}
        </div>
      </header>
    </TopBarSqueezeContext.Provider>
  )
}

function SaveOriginCopyItem() {
  const { t } = useTranslation('workspace')
  const objects = useDocumentStore(s => s.doc.objects)
  const ids = useSelectionStore(s => s.ids)
  const editingId = useUiStore(s => s.elementPanelId)
  const [busy, setBusy] = useState(false)
  const candidates = objects.filter((o): o is PanelObject =>
    o.type === 'panel' && !!o.originProject &&
    (editingId ? o.id === editingId : !ids.length || ids.includes(o.id)))
  const panel = candidates.length === 1 && (editingId || ids.length <= 1) ? candidates[0] : null
  const exact = useExactPanelRender(panel)
  const canvases = useDocumentStore(s => s.canvases)
  const canvasId = useDocumentStore(s => s.activeCanvasId)
  const siblings = useMemo(() => {
    if (!panel?.originProject?.page) return []
    const source = panel.originProject.sha256
    return canvases.flatMap(c => (c.id === canvasId ? objects : c.objects).filter((o): o is PanelObject =>
      o.type === 'panel' && (c.id !== canvasId || o.id !== panel.id) &&
      o.originProject?.sha256 === source && !!o.originProject.page))
  }, [panel, canvases, canvasId, objects])
  if (!panel) return null
  const saveDisabledReason = busy ? t('topbar.saveSaving') : undefined
  const save = async (all = false) => {
    const pj = currentProjectId()
    if (!pj || busy) return
    const documentId = useDocumentStore.getState().documentId
    setBusy(true)
    try {
      const snapshot = useDocumentStore.getState()
      // 没有现成结果（还没画、或脚本一变就过期）的图页先画一次
      // 绘图环境对不上时重试也没用，照实说
      const mismatched = new Set<PanelObject>()
      const revisionOf = async (page: PanelObject) => {
        const ready = exactPanelRender(useRenderStore.getState(), page)?.chartRevision
        if (ready || !page.chart) return ready
        try {
          const frame = await engineRender(page.fileId, page.overrides, {
            chart: page.chart, chart_source: page.chartSource, render_profile: page.chartFrame?.renderProfile,
          })
          return frame.manifest ? frame.chart_revision : undefined
        } catch (e) {
          if (e instanceof EngineError && e.code === 'chart_engine_mismatch') mismatched.add(page)
          return undefined
        }
      }
      // 画不出来的图页不送：副本里保持原样，并在完成提示里点名
      const pages: { panel: PanelObject; revision: string }[] = []
      const skipped: string[] = []
      // 跳过的第一页是画布那边还在画，还是画过一次没画成
      let firstDrawing = false
      let firstMismatched = false
      for (const page of all ? [panel, ...siblings] : [panel]) {
        const revision = page === panel && exact?.chartRevision ? exact.chartRevision : await revisionOf(page)
        if (currentProjectId() !== pj) return
        const name = page.originProject!.page ?? page.name ?? ''
        if (revision) pages.push({ panel: page, revision })
        else {
          if (!skipped.length) {
            firstDrawing = useRenderStore.getState().byKey[renderKeyOf(page)]?.status === 'rendering'
            firstMismatched = mismatched.has(page)
          }
          skipped.push(name)
        }
      }
      const [first, ...others] = pages
      if (!first) throw new ApiError('', 409, {
        code: firstMismatched ? 'chart_engine_mismatch' : firstDrawing ? 'origin_copy_page_unready' : 'origin_copy_page_failed_render',
        params: { page: skipped[0] },
      })
      const current = useDocumentStore.getState()
      if (current.documentId !== snapshot.documentId || current.doc.objects !== snapshot.doc.objects || current.canvases !== snapshot.canvases)
        throw new ApiError('', 409, { code: 'origin_copy_document_changed' })
      const result = await saveOriginCopy(first.panel, first.revision, pj, all ? others : undefined)
      if (currentProjectId() !== pj) return
      const retained = Object.entries(result.sibling_previews ?? {})
        .filter(([, status]) => status === 'retained' || status === 'updated_with_secondary')
        .map(([name]) => name)
      let subline = result.preview === 'retained' ? msg('topbar.originPreviewRetained', undefined, 'workspace')
        : result.preview === 'updated_with_secondary' ? msg('topbar.originDarkPreviewRetained', undefined, 'workspace') : undefined
      if (retained.length) {
        if (subline && first.panel.originProject?.page) retained.unshift(first.panel.originProject.page)
        subline = msg('topbar.originSiblingPreviewsRetained', { pages: retained.join(t('topbar.originListJoin')) }, 'workspace')
      }
      const notSaved = result.not_saved?.length ? result.not_saved : undefined
      let list: string[] | undefined
      let unwrittenTotal: number | undefined
      let said: ReturnType<typeof originNotSavedMessage> | undefined
      if (notSaved) {
        const panels = [panel, ...(all ? siblings : [])]
        said = originNotSavedMessage(notSaved, page => {
          const owner = panels.find(p => p.originProject?.page === page) ?? panel
          return exactPanelRender(useRenderStore.getState(), owner)?.manifest ?? undefined
        }, panels.length, result.nothing_written, result.unwritten_pages)
        list = said.list
        if (result.nothing_written) unwrittenTotal = said.total
      }
      // 画布这边画不出的与存回时核对不了的，都是「保持原样」
      const missing = [...skipped, ...(result.pages_not_updated ?? [])]
      if (notSaved || missing.length) {
        // 一句一行：没更新 / 没写进 / 显示不完全的在前，缩略图那一句在后；一项都没写进时缩略图本来就没变
        const lines = [
          !missing.length ? undefined
            : missing.length > 3
              ? msg('topbar.originPagesNotUpdatedCount', { count: missing.length }, 'workspace')
              : msg('topbar.originPagesNotUpdated', { count: missing.length, pages: missing.join(t('topbar.originListJoin')) }, 'workspace'),
          result.unwritten_pages?.length
            ? msg('topbar.originPagesUnwritten', { pages: result.unwritten_pages.join(t('topbar.originListJoin')) }, 'workspace') : undefined,
          said?.message,
          result.nothing_written ? undefined : subline,
        ].filter(line => line !== undefined)
        subline = lines.length
          ? lines.reduce((first, second) => msg('topbar.originTwoNotes', { first, second }, 'workspace'))
          : undefined
      }
      const saved = result.nothing_written
        ? unwrittenTotal
          ? msg('topbar.originNothingWrittenCount', { total: unwrittenTotal, file: result.file }, 'workspace')
          : msg('topbar.originNothingWritten', { file: result.file }, 'workspace')
        : result.widened_columns?.length
        ? msg('topbar.originCopySavedWithDouble', { file: result.file, columns: result.widened_columns.join(', ') }, 'workspace')
        : msg('topbar.originCopySaved', { file: result.file }, 'workspace')
      useUiStore.getState().setStatus(saved, result.nothing_written || notSaved || missing.length ? 'info' : 'done', {
        subline,
        list,
        // 这几项要用户核对：不自己走
        sticky: !!notSaved || missing.length > 0,
        action: { label: msg('topbar.openOriginCopy', undefined, 'workspace'), run: async () => {
          if (currentProjectId() !== pj || await revealExportedFile(result.export_dir, result.file)) return
          const link = document.createElement('a')
          link.href = apiUrlFor('/exports/' + encodeURIComponent(result.file), pj)
          link.download = result.file
          link.click()
        } },
      })
    } catch (err) {
      if (currentProjectId() !== pj) return
      const failed = all ? originCopyPageError(err, [panel, ...siblings]) : null
      // The backend's own wording (often English) goes to 「复制详情」, not into the sentence.
      const detailOf = (e: unknown) => {
        const detail = e instanceof ApiError ? (e.body?.params as { detail?: unknown } | undefined)?.detail : undefined
        return typeof detail === 'string' ? detail : undefined
      }
      if (all && !failed) {
        useUiStore.getState().setStatus(backendErrorMsg(err), 'error', { action: feedbackAction(), copyDetail: detailOf(err) })
        return
      }
      const owner = failed?.panel ?? panel
      const cause = failed?.cause ?? err
      const refreshed = originSourceLayoutEdit(cause, owner.fileId, owner.chart)
      const metricChart = originLegendMetricEdit(cause, owner.chart)
      const spatial = originSpatialLayoutEdit(cause, owner.chart)
      const sectorLabels = originSectorLabelsEdit(cause, owner.chart)
      const sectorSizes = originSectorSizeEdits(cause)
      const chart = refreshed?.chart ?? spatial?.chart ?? metricChart ?? sectorLabels ?? originAxesLayoutEdit(cause, owner.chart)
      const legend = originLegendLayoutEdits(cause)
      const captions = originLayerCaptionEdits(cause, owner.chart)
      const solid = originSolidTextEdits(cause)
      const patches = refreshed?.patches ?? spatial?.patches ?? solid ?? captions ?? legend ?? sectorSizes ?? originAxisStyleEdits(cause, owner.chart) ?? originPositionEdits(cause)
      const symbols = cause instanceof ApiError && cause.body.code === 'origin_copy_symbol_layout'
      const label = msg(refreshed?.resetAnnotations ? 'topbar.previewOriginAnnotations'
        : cause instanceof ApiError && cause.body.code === 'origin_copy_column_styles' ? 'topbar.previewOriginColumns'
        : solid ? 'topbar.previewOriginSolidText' : refreshed && cause instanceof ApiError && cause.body.code === 'origin_copy_drawing_layout' ? 'topbar.previewOriginDrawings' : (sectorLabels || sectorSizes) ? 'topbar.previewOriginSectorLabels' : captions ? 'topbar.previewOriginCaptions' : (legend || metricChart) ? 'topbar.previewOriginLegend' : symbols ? 'topbar.previewOriginSymbols' : 'topbar.previewOriginAxes', undefined, 'workspace')
      useUiStore.getState().setStatus(backendErrorMsg(err), 'error', {
        copyDetail: detailOf(cause) ?? detailOf(err),
        action: chart || patches ? { label, run: () => {
          const store = useDocumentStore.getState()
          if (currentProjectId() !== pj || store.documentId !== documentId) return
          if (failed && owner !== panel) {
            const present = store.doc.objects.includes(owner) || store.canvases.some(
              c => c.id !== store.activeCanvasId && c.objects.includes(owner))
            if (!present || !focusLayoutPanel(owner.id)) return
          }
          if (!useDocumentStore.getState().doc.objects.includes(owner)) return
          if (patches && !chart) {
            setOverrides(owner.id, label, patches, true, originPreviewOriginals(cause))
            return
          }
          store.commit(label, d => {
            const target = d.objects.find(o => o.id === owner.id)
            if (target?.type === 'panel' && chart) {
              const source = sourceOverridesOf(target)
              const from = source && { styles: current(source), overrides: [...current(target.overrides)] }
              const angles = originGuideRotationResets(cause, owner.chart, chart, owner.overrides)
              if (angles.size) target.overrides = target.overrides.filter(p => p.prop !== 'rotation' || !angles.has(p.gid))
              target.chart = chart
              if (refreshed) target.chartSource = refreshed.source
              if (refreshed?.resetAnnotations) {
                const reset = refreshed.resetAnnotations
                target.overrides = target.overrides.filter(p => !reset.has(p.gid))
              }
              if (refreshed?.resetLegendAnchors) {
                const reset = refreshed.resetLegendAnchors
                target.overrides = target.overrides.filter(p => p.prop !== 'loc_frac' || !reset.has(p.gid))
              }
              if (patches) upsertOverrides(target, patches)
              if (from) setSourceOverrides(target, followedSource(from.styles, from.overrides, target.overrides, originPreviewOriginals(cause)))
            }
          })
        } } : feedbackAction(),
      })
    } finally {
      setBusy(false)
    }
  }
  return <>
    <MenuItem data-compare-origin-page onSelect={() => {
      const owner = captureDocumentPreviewOwner()
      if (owner.still() && panel.originProject) showOriginPageReference({
        kind: 'comparison', panelId: panel.id, source: panel.originProject, owner,
      })
    }}>{t('topbar.compareOriginPage')}</MenuItem>
    {siblings.length > 0 && <MenuItem data-save-origin-pages disabled={busy} reason={saveDisabledReason} onSelect={() => void save(true)}>
      {t('topbar.saveOriginPages', { total: new Set([panel, ...siblings].map(p => p.originProject!.page)).size })}
    </MenuItem>}
    <MenuItem data-save-origin-copy disabled={busy} reason={saveDisabledReason} onSelect={() => void save()}>
      {panel.originProject?.page ? t('topbar.saveOriginPageCopy', { page: panel.originProject.page }) : t('topbar.saveOriginCopy')}
    </MenuItem>
  </>
}

function openOriginGraph() {
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = '.opju,.opj'
  const project = currentProjectId()
  const canvasId = useDocumentStore.getState().activeCanvasId
  input.onchange = async () => {
    const file = input.files?.[0]
    if (file && currentProjectId() === project && useDocumentStore.getState().activeCanvasId === canvasId) {
      // 旧版 .opj 选得到但读不了：说清怎么转，不上传
      if (!reportProblems(planIntake([file]).unsupported)) reportImageResult(await importAndPlace([file], { canvasId }))
    }
  }
  input.click()
}

/**
 * 顶栏逐级收起要从头量的时机：语言、项目名、文档名、保存位置、出事与否、期刊胶囊、命名排版出现 / 收起。
 * （保存时间每分钟在变，但保存状态的格宽由占位句撑着、不随时间跳，不必算进来）
 */
function useTopBarSqueezeKey(): string {
  const { i18n } = useTranslation()
  const projectName = useProjectStore((s) => (s.project?.open ? s.project.name : ''))
  const docName = useDocumentStore((s) => s.projectMeta.name)
  const bound = !!useActiveProjectFile()
  const issue = useDocIssue()
  const conflict = useDocumentStore(isProjectConflictActive)
  const journal = useDocumentStore((s) => (journalCatalogUi() ? (s.doc.profile?.journalRef?.label ?? '') : ''))
  const keepShown = useKeepVersionButtonShown()
  // 应用名随更新状态到达（测试版更长）：左组变宽，要重量
  const appName = useAppName()
  return [i18n.language, projectName, docName, bound, issue ?? '', conflict, journal, keepShown, appName].join('\u0000')
}

/**
 * 导入可复现项目包：选 zip → 后端检视（不写入图库）→ 作为新文档打开；
 * 有缺失素材时接到统一的重新链接对话框，绝不静默出空面板。
 */
function importPackage() {
  const input = document.createElement('input')
  input.type = 'file'
  // 包是 .tavotto（zip 容器）。`.zip` 一起收在 accept 里：检视端点按结构判断、
  // 不看扩展名，用户手里那些别的后缀的包因此仍选得中、打得开。
  // `.magplot` 是 0.7 时代导出的同结构包（P1-08 迁移路的一部分）：读取端
  // 本来就打得开，只有这个文件选择器会把它滤掉——所以列进来。写出永远是
  // .tavotto，这不是运行时兼容层回潮。
  input.accept = '.tavotto,.magplot,.zip,application/zip'
  input.onchange = () => {
    const file = input.files?.[0]
    if (file) void openPackageWithRetry(file, 0)
  }
  input.click()
}


/**
 * 这份排版此刻能写回的项目文件（ADR 0096）。项目换了要重新判一次：订阅
 * `projectStore` 的项目 id 只为触发重渲染，判据本身用 `currentProjectId()`
 * （与 ⌘S 那条路同一个值——换代窗口里 `project` 字段还是旧的，#589）。
 */
function useActiveProjectFile() {
  useProjectStore((s) => s.project?.id ?? null)
  const binding = useDocumentStore((s) => s.projectFile)
  return bindingForProject(binding, currentProjectId())
}

/**
 * 「有未保存修改 / 正在保存…」要持续这么久才说出来（2026-10-07 审计 P0）。自动保存防抖 1 s，
 * 一次快的写盘从改动到落定只要一瞬——不等这一下的话顶栏每秒在三句话之间翻一轮。
 */
export const SAVE_PENDING_REVEAL_MS = 600

/** `on` 连续为真满 `ms` 才变真；一变假立刻变假。 */
function useHeldFor(on: boolean, ms: number): boolean {
  const [held, setHeld] = useState(false)
  useEffect(() => {
    if (!on) {
      setHeld(false)
      return
    }
    const timer = setTimeout(() => setHeld(true), ms)
    return () => clearTimeout(timer)
  }, [on, ms])
  return on && held
}

/**
 * 需要用户裁决 / 知道的那几件文档级的事，按急迫排第一个（顶栏状态芯片只说一件）：
 * 冲突、保存失败、上次的排版没能恢复（`restore`，门关着、占位文档不能写）、本机有未恢复的编辑、
 * 上次的排版没打开、来自更新版本的排版、保存元数据没更新（`restore_meta`，正文已存下）。
 * 全都只在这里（2026-10 设计审计第二轮）：冲突 / 保存失败此前**另外**在工作面板顶上常驻一条，把画布往下推；
 * 现在它们进入时说明块自动展开一次（`URGENT_ISSUES`）、读屏 assertive 播报，胶囊一直留到事情解决。
 */
type DocIssue = 'conflict' | 'folder_missing' | 'save_error' | 'restore' | 'recovery' | 'last_doc' | 'too_new' | 'restore_meta'

/**
 * 会丢编辑、要用户裁决的几件：进入时说明块自动展开一次。
 * 例外由 `announced` 说：本机写盘失败时底部那条提示已经说了同一句、带同一颗「重试保存」（`saveFailureActions`），
 * 再展开就是两处说同一件事。写进项目文件失败没有那条提示，照旧展开。
 */
const URGENT_ISSUES: ReadonlySet<DocIssue> = new Set(['conflict', 'folder_missing', 'save_error'])

const ISSUE_TONE: Record<DocIssue, StatusTone> = {
  conflict: 'warn',
  folder_missing: 'warn',
  save_error: 'danger',
  restore: 'warn',
  recovery: 'info',
  last_doc: 'neutral',
  too_new: 'neutral',
  restore_meta: 'neutral',
}

const ISSUE_ICON: Record<DocIssue, typeof Info> = {
  conflict: TriangleAlert,
  folder_missing: FolderOpen,
  save_error: CircleAlert,
  restore: TriangleAlert,
  recovery: RotateCcwClock,
  last_doc: Info,
  too_new: Lock,
  restore_meta: Info,
}

/**
 * 胶囊的色档与图标。按事情统一映射（`ISSUE_TONE` / `ISSUE_ICON`），唯一的例外是恢复里的「选一份」（ADR 0211，
 * 维护者 2026-11-25 定稿）：找到了几份排版、等用户挑一份——不是出错，按中性档与中性图标（与「上次的排版没打开」
 * 等中性那几件同一惯例），文案「从上次离开的地方继续」。其余恢复问题（读不出 / 找不到 / 暂时接不上……）仍是提醒档。
 */
function issueLook(issue: DocIssue, restoreKind: string | null): { tone: StatusTone; Icon: typeof Info } {
  if (issue === 'restore' && restoreKind === 'choose') return { tone: 'neutral', Icon: Info }
  return { tone: ISSUE_TONE[issue], Icon: ISSUE_ICON[issue] }
}

/** 顶栏状态胶囊（24 高）：不铺彩底，字用正文灰、细描边，语义色只留在图标上；出错那一档字与环仍是危险色 */
const PILL_TONE: Record<StatusTone, string> = {
  neutral: 'bg-surface-active text-ink-2 hover:bg-surface-hover',
  info: 'text-ink-2 inset-ring inset-ring-border-strong hover:bg-surface-hover [&>svg]:text-info-content',
  ok: 'text-ink-2 inset-ring inset-ring-border-strong hover:bg-surface-hover [&>svg]:text-ok-content',
  warn: 'text-ink-2 inset-ring inset-ring-border-strong hover:bg-surface-hover [&>svg]:text-warn-content',
  // 只描红框、不铺红底（2026-11-11 用户裁定：红色填充太重）
  danger: 'text-danger-content inset-ring inset-ring-danger-border hover:bg-surface-hover',
}

/**
 * 这份排版按哪本期刊检查（2026-11-11「期刊贯通」）：期刊名贴在文档名后面，点它去设置 › 期刊规范。
 * 没按期刊 / 期刊入口关着时不渲染；窄于 900 只留图标（名字给读屏与气泡）。只读文档绑定，不另判什么。
 */
function JournalChip() {
  const { t } = useTranslation('workspace')
  const squeeze = useTopBarSqueeze()
  const label = useDocumentStore((s) => (journalCatalogUi() ? s.doc.profile?.journalRef?.label : undefined))
  if (!label) return null
  const title = t('topbar.journalTitle', { journal: label })
  return (
    <Tip label={title} side="bottom" tone="light">
      <button
        type="button"
        data-topbar-journal
        aria-label={title}
        onClick={() => useUiStore.getState().setSettingsOpen(true, 'spec')}
        className={cn(
          'inline-flex h-6 max-w-48 items-center gap-1 rounded-full px-2 text-xs font-medium outline-none',
          squeeze >= SQUEEZE.truncateNames ? 'min-w-0 shrink' : 'shrink-0 max-[899px]:min-w-0 max-[899px]:shrink',
          'focus-visible:focus-ring',
          PILL_TONE.neutral,
        )}
      >
        <BookOpen size={ICON_SIZE.sm} className="shrink-0" aria-hidden />
        <span className={cn('truncate max-[899px]:sr-only', squeeze >= SQUEEZE.keepIcon && 'sr-only')}>{label}</span>
      </button>
    </Tip>
  )
}

function useDocIssue(): DocIssue | null {
  const saveState = useDocumentStore((s) => s.saveState)
  const notice = useDocumentStore((s) => s.docNotice?.kind ?? null)
  const lastDoc = useProjectStore((s) => !!s.lastDocumentIssue)
  // 恢复问题与保存进度是两根轴：`saved → clean` 清不掉它，只有恢复成功 / 用户选了出口才清
  const restore = useDocumentStore((s) => s.restoreIssue !== null)
  const metaIssue = useDocumentStore((s) => s.restoreMetaIssue?.docId === s.documentId)
  const projectWriteFailed = useDocumentStore((s) => isProjectNoticeActive(s, s.projectWriteFailedDoc))
  // 项目文件夹被改名 / 挪走：本机那份存着，但项目里写不进去——排在「保存失败」前，因为它的出口是重新选文件夹，不是重试
  const folderMissing = useDocumentStore((s) => s.projectFolderMissingFor !== null && s.projectFolderMissingFor === currentProjectId())
  if (saveState === 'conflict') return 'conflict'
  if (folderMissing) return 'folder_missing'
  if (saveState === 'save_error' || projectWriteFailed) return 'save_error'
  if (restore) return 'restore'
  if (notice === 'recovery') return 'recovery'
  // 版本过新排在「上次的排版没打开」之前：启动时那份上次的排版若来自更新的版本，两件会同时在
  // （切项目接回失败记 `lastDocumentIssue`，工作台挂载的 `restoreSession` 读同一份记 `schema_too_new`），
  // 而「打开上次文档」那条重试只会再失败一次——该说的是具体原因
  if (notice === 'schema_too_new') return 'too_new'
  if (lastDoc) return 'last_doc'
  if (metaIssue) return 'restore_meta'
  return null
}

/**
 * 顶栏的文档状态芯片（2026-10-07 设计审计 §10.1）。两根轴（ADR 0096）：`saveState` 说本机自动保存走到哪一步；
 * 绑定的项目文件说「项目里那份是不是最新」。
 *
 *   - **落定**：图标 + 一句短字（≥ 900 宽；更窄只留图标，字进读屏与气泡）——✓ 已保存到项目、硬盘 = 存在本机 /
 *     未存进项目（项目里那份落后时，文档名旁另有一枚空心环）。整枚芯片是按钮，点击 = 冲刷未写完的、没写成就把话说完（`runStatusSave`，不弹命名框：命名归旁边的「命名排版」）；落定时空操作；
 *   - **进行中**：持续满 `SAVE_PENDING_REVEAL_MS` 才出字（快的一轮里一直是那枚落定图标），字的格宽按会轮到的
 *     那几句里最宽的那句占位（同格叠放、只有当前那句可见），换字不推邻居；
 *   - **出事**（冲突 / 保存失败 / 未恢复的编辑 / 上次的排版没打开 / 版本过新）：锚点色 24px 胶囊，点开是一块
 *     320 宽的说明 + 出口（此前「未恢复的编辑」是贴在保存状态右边的一整句加两颗按钮）；
 *   - **读屏**只在进入「保存失败 / 外部冲突」时播报（单独的 sr-only 区），平常的保存一轮不打扰。
 */
export function SaveStateLabel() {
  const { t } = useTranslation('workspace')
  // 顶栏放不下时：先只留图标 + 时间，再只留图标（`topBarSqueeze`）
  const squeeze = useTopBarSqueeze()
  const saveState = useDocumentStore((s) => s.saveState)
  const lastPersisted = useDocumentStore((s) => s.lastPersisted)
  const hasContent = useDocumentStore(
    (s) => s.doc.objects.length > 0 || s.doc.guides.length > 0 || s.canvases.length > 1,
  )
  // 自动保存写不进项目（文件夹只读）：本机那份存好了，落定那句换成一句灰字说清楚（ADR 0211 第二期 PR 2）
  const writeFailedReadOnly = useDocumentStore((s) => isProjectNoticeActive(s, s.projectReadOnlyDoc))
  // 整个项目文件夹本来就不可写（后端开着「自动保存写进项目」时才这么说；关着时界面照旧）
  const folderReadOnly = useProjectStore(
    (s) => !!s.project?.open && s.project.autosave_into_project === true && s.project.writable === false,
  )
  const projectReadOnly = writeFailedReadOnly || folderReadOnly
  const bound = useActiveProjectFile()
  // 自动保存写进项目时撞上外部修改、还没裁决：胶囊说「别处有改动」，点它 = ⌘S（进冲突岔口），不弹窗打断编辑
  const projectConflict = useDocumentStore(isProjectConflictActive)
  const projectRecovery = useDocumentStore((s) => s.projectConflict?.recovery)
  const projectOpen = useProjectStore((s) => !!s.project?.open) && currentProjectId() !== null
  // 「始终保存」（ADR 0211 第二期 PR 3）：开着项目、后端开着「自动保存写进项目」时，保存状态里不再有「未存进项目」，⌘S 是起名字。
  // 只有后端把开关关了（应急回退）才保留改造前的几句
  const alwaysSaved = useProjectStore((s) => s.project?.autosave_into_project === true)
  const legacySaveUi = projectOpen && !alwaysSaved
  const projectWriteFailed = useDocumentStore((s) => isProjectNoticeActive(s, s.projectWriteFailedDoc))
  const issue = useDocIssue()
  const restoreKind = useDocumentStore((s) => s.restoreIssue?.kind ?? null)
  const localPending = saveState === 'dirty' || saveState === 'saving'
  const held = useHeldFor(localPending, SAVE_PENDING_REVEAL_MS)
  // 空排版不显示标签，但播报区照样挂着（空的）：空排版改名 / 改版面也会自动保存，失败时要填进一个早已挂着的节点
  // （Codex #947）。三个分支的根都是 span、播报区同一个 key
  if (!hasContent && !bound && !issue)
    return (
      <span data-save-idle className="contents">
        <span key="save-live" aria-live="assertive" data-save-live className="sr-only" />
      </span>
    )
  // 还从没落过盘（新排版的第一次改动）：没有「上一句落定的话」可以继续显示，
  // 不等 600ms 直接说进行中——否则会在第一轮自动保存完成前就声称「已存在本机」
  const neverPersisted = !bound && !lastPersisted && saveState !== 'saved'
  const revealPending = held || (localPending && neverPersisted)

  const settled = saveState === 'clean' || saveState === 'saved'
  // 落定时那句话（也是快的一轮里继续显示的那句）
  const settledText = projectReadOnly
    ? t('topbar.saveProjectReadOnly')
    : bound
    ? t(bound.dirty && legacySaveUi ? 'topbar.saveProjectPending' : 'topbar.saveProjectSaved')
    : legacySaveUi
      ? // （应急回退）开着项目但这份排版只在本机（没有项目文件）：说「未存进项目」，点它走 ⌘S 的「存进项目」命名框
        t('topbar.saveProjectPending')
      : saveState === 'saved'
        ? t('topbar.saveLocal')
        : lastPersisted
          ? t('topbar.saveLocalAt', { time: formatTime(lastPersisted) })
          : t('topbar.saveLocal')
  const text =
    saveState === 'save_error' || projectWriteFailed
      ? t('topbar.saveError')
      : saveState === 'conflict'
        ? t('topbar.saveConflict')
        : revealPending
          ? t(saveState === 'saving' ? 'topbar.saveSaving' : 'topbar.saveDirty')
          : settledText
  const bad = saveState === 'save_error' || saveState === 'conflict' || projectWriteFailed
  const saveKeys = { save: keyOf('save'), saveAs: keyOf('saveAs') }
  const title = projectReadOnly
    ? t('topbar.saveProjectReadOnly')
    : !legacySaveUi
      ? bound
        ? t('topbar.saveTitleProjectAlways', { file: bound.file, ...saveKeys })
        : t('topbar.saveTitleLocalAlways', { ...saveKeys })
      : bound
        ? t(bound.dirty || !settled ? 'topbar.saveTitleProjectPending' : 'topbar.saveTitleProject', {
            file: bound.file,
            ...saveKeys,
          })
        : t('topbar.saveTitleLocalInProject', { ...saveKeys })
  const shownState = bad ? saveState : revealPending ? saveState : 'settled'
  // 读屏只在出事时说：标签本身不 aria-live（每秒一轮的保存不该每秒播一次）。
  // 不带 role（`role=status` 全产品只留通知轨那一个）。两个分支的根都是同一种 span、播报区带同一个 key：
  // 从「已保存」进入冲突 / 保存失败时它是**早已挂着的那个节点**被填字——和字同一帧新挂上的
  // live region 读屏多半不播（Codex #947）
  const live = (
    <span key="save-live" aria-live="assertive" data-save-live className="sr-only">
      {bad ? text : ''}
    </span>
  )

  if (!issue && projectConflict) {
    const explanation = projectRecovery ? t('backend.document_recovery_required', { ns: 'errors' }) : title
    return (
      <span data-save-state data-save-destination="project" data-save-shown="conflict" className="flex min-w-0 shrink items-center">
        <button
          type="button"
          data-doc-status-pill="project_conflict"
          data-tone="warn"
          aria-label={t('topbar.issueAria', { status: t('topbar.saveConflict') })}
          title={`${t('topbar.saveConflict')} · ${explanation}`}
          onClick={() => void runStatusSave()}
          className={cn(
            'inline-flex h-6 min-w-0 shrink items-center gap-1 rounded-full px-2 text-xs font-medium outline-none',
            'focus-visible:focus-ring',
            PILL_TONE.warn,
          )}
        >
          <TriangleAlert size={ICON_SIZE.sm} className="shrink-0" aria-hidden />
          <span data-save-text className="truncate max-[899px]:sr-only">
            {t('topbar.saveConflict')}
          </span>
        </button>
        {live}
      </span>
    )
  }

  if (issue) {
    return (
      <span
        data-save-state
        data-save-destination={bound ? 'project' : 'local'}
        data-save-shown={shownState}
        data-doc-issue={issue}
        className="flex min-w-0 shrink items-center"
      >
        <IssuePill
          issue={issue}
          restoreKind={restoreKind}
          announced={issue === 'save_error' && saveState === 'save_error'}
          text={bad ? text : issueLabel(issue, restoreKind)}
          title={`${text} · ${title}`}
        />
        {live}
      </span>
    )
  }

  // 落定那枚图标：项目里那份是最新的才打 ✓；只在本机（或项目里那份落后）是一枚硬盘
  const SettledIcon = bound && (!bound.dirty || !legacySaveUi) ? Check : HardDrive
  // 占位：会在本机自动保存一轮里轮到的那几句（落定那句 + 两句进行中）。叠在同一格里，
  // 格宽取最宽那句——只是给宽度，不可见、不给读屏。窄于 900 时整格只给读屏（芯片只剩图标）
  const localSettled = bound
    ? []
    : [t('topbar.saveLocal'), ...(lastPersisted ? [t('topbar.saveLocalAt', { time: formatTime(lastPersisted) })] : [])]
  const reserve = [...new Set([settledText, ...localSettled, t('topbar.saveDirty'), t('topbar.saveSaving')])].filter(
    (r) => r !== text,
  )
  // 已经存进项目且最新：点它没有事可做（不禁用——禁用钮会退出 Tab 顺序、气泡也更难出），点击空操作 + aria-disabled
  // 「始终保存」下状态只报告保存位置：落定了就没有事可做，只有还没写完 / 写失败时点它才有处理（冲刷 + 把话说完）
  const nothingToSave = legacySaveUi ? !!bound && !bound.dirty && settled && !revealPending : settled && !revealPending
  // 收起（`topBarSqueeze` 第 1 级起）：图标（进行中是虚线圆）+ 上次存在本机的时间；再挤就只剩图标。整句进读屏与气泡。
  // 时间用等宽数字，分钟变了格宽也不动；存进项目的那几句没有时间，第一级起就只留 ✓。
  // 收起与展开是同一颗按钮（同一个置灰条件、同一处点击），只换外形与里面的字
  const compact = squeeze >= SQUEEZE.saveTime
  const time =
    compact && squeeze < SQUEEZE.saveIcon && !bound && !legacySaveUi && !projectReadOnly && lastPersisted
      ? formatTime(lastPersisted)
      : null
  return (
    // 根仍是 span（与出事分支同种元素：播报区 `live` 是早已挂着的同一个节点，Codex #947），里面一颗整枚芯片大的按钮：
    // 点击 = `runStatusSave`（本机那份先写、绑了项目文件就写回；应急回退时开着项目没文件才弹「存进项目」命名框）。
    // 窄于 900 只留图标，字进 sr-only 当可达名；悬停气泡说全（2026-10-22 用户裁决：落定时也常驻短字 + 可点）
    <span
      data-save-state
      data-save-destination={bound ? 'project' : 'local'}
      data-save-shown={shownState}
      data-save-compact={compact ? (time ? 'time' : 'icon') : undefined}
      // 不收缩：放不下时让顶栏量得出来、按 `topBarSqueeze` 收起，而不是把字截成「Gesp…」
      className={cn('flex h-6 shrink-0 items-center', !compact && 'max-[899px]:min-w-0 max-[899px]:shrink')}
      title={`${text} · ${title}`}
    >
      <button
        type="button"
        data-save-button
        aria-description={title}
        aria-disabled={nothingToSave || undefined}
        onClick={() => {
          if (!nothingToSave) void runStatusSave()
        }}
        className={cn(
          compact
            ? 'flex h-6 shrink-0 items-center gap-1 rounded-full px-1.5 text-xs text-ink-3 outline-none focus-visible:focus-ring'
            : 'group/save relative flex h-6 min-w-0 shrink items-center gap-1.5 rounded-full pl-2.5 max-[899px]:px-1.5 text-xs text-ink-3 outline-none focus-visible:focus-ring',
          compact && time && 'pr-2',
          !nothingToSave && compact && 'hover:bg-surface-hover hover:text-ink-2',
          !nothingToSave && !compact && 'hover:text-ink-2 max-[899px]:hover:bg-surface-hover',
        )}
      >
        <span aria-hidden className="flex size-4 shrink-0 items-center justify-center">
          {revealPending ? (
            <CircleDashed size={ICON_SIZE.sm} />
          ) : (
            <SettledIcon size={ICON_SIZE.sm} />
          )}
        </span>
        {compact ? (
          <>
            {time && (
              <span aria-hidden className="tabular-nums">
                {time}
              </span>
            )}
            <span data-save-text className="sr-only">
              {text}
            </span>
          </>
        ) : (
          <span className="grid min-w-0 items-center text-left">
            <span
              data-save-text
              className={cn(
                'relative col-start-1 row-start-1 inline-flex h-6 w-fit max-w-full items-center pr-2.5 max-[899px]:sr-only',
                !nothingToSave &&
                  'min-[900px]:before:pointer-events-none min-[900px]:before:absolute min-[900px]:before:inset-y-0 min-[900px]:before:-left-8 min-[900px]:before:right-0 min-[900px]:before:rounded-full min-[900px]:before:transition-colors min-[900px]:before:duration-fast min-[900px]:group-hover/save:before:bg-surface-hover',
              )}
            >
              <span className="-mt-px min-[900px]:truncate">{text}</span>
            </span>
            {reserve.map((r) => (
              <span
                key={r}
                aria-hidden
                className="invisible col-start-1 row-start-1 hidden truncate pr-2.5 min-[900px]:block"
              >
                {r}
              </span>
            ))}
          </span>
        )}
      </button>
      {live}
    </span>
  )
}

/** 出事那几件在胶囊上的短名（冲突 / 保存失败用保存状态那两句，见上） */
function issueLabel(issue: DocIssue, restoreKind: string | null): string {
  switch (issue) {
    case 'restore':
      switch (restoreKind) {
        case 'missing':
          return msgText('restore.pill.missing')
        case 'invalid':
          return msgText('restore.pill.invalid')
        case 'chart_source_mismatch':
          return msgText('restore.pill.chartSource')
        case 'too_new':
          return msgText('restore.pill.tooNew')
        case 'choose':
          return msgText('restore.pill.choose')
        case 'prepare_failed':
          return msgText('restore.pill.prepareFailed')
        case 'index_degraded':
          return msgText('restore.pill.indexDegraded')
        default:
          return msgText('restore.pill.unavailable')
      }
    case 'restore_meta':
      return msgText('restore.meta.pill')
    case 'recovery':
      return msgText('docBanner.recoveryTitle')
    case 'folder_missing':
      return msgText('topbar.issueFolderMissing')
    case 'last_doc':
      return msgText('topbar.issueLastDoc')
    case 'too_new':
      return msgText('topbar.issueTooNew')
    default:
      return ''
  }
}
const msgText = (key: string) => translate(key, { ns: 'workspace' })

/**
 * 出事时的那颗胶囊 + 320 宽说明块。胶囊是一颗按钮（`data-doc-status-pill`），说明块里是那件事的全句与出口——
 * 出口与横幅上的是同一批函数（冲突三出口 `ConflictActions`、重试 `saveNow`、恢复 / 保留主版本……）。
 */
function IssuePill({
  issue,
  restoreKind = null,
  announced = false,
  text,
  title,
}: {
  issue: DocIssue
  /** `restore` 时恢复问题的种类：「选一份」（`choose`）不是故障，单独按中性档（见 `issueLook`） */
  restoreKind?: string | null
  /** 底部提示已经说过这件事（带同一个出口）：只留胶囊，不自动展开 */
  announced?: boolean
  text: string
  title: string
}) {
  const { t } = useTranslation('workspace')
  const [open, setOpen] = useState(false)
  // 自动展开的那一次不搬焦点：用户可能正在画布上打字，说明块只是摆出来，Esc / 点外面就收
  const [autoOpened, setAutoOpened] = useState(false)
  const shownFor = useRef<DocIssue | null>(null)
  useEffect(() => {
    // 会丢编辑、要用户裁决的两件（冲突 / 保存失败）进入时自动展开一次（2026-10 设计审计第二轮）：
    // 工作面板里那条常驻提示条已删，事情不能只藏在一颗胶囊后面
    if (URGENT_ISSUES.has(issue) && !announced && shownFor.current !== issue) {
      setAutoOpened(true)
      setOpen(true)
    }
    shownFor.current = issue
  }, [issue, announced])
  // 关掉的路有两条（Esc / 点外面走 onOpenChange，说明块里的出口走 close），都要清「自动展开」：
  // 否则手动再点开时仍当成自动展开、不把焦点搬进说明块（Codex #947）
  const changeOpen = (v: boolean) => {
    setOpen(v)
    if (!v) setAutoOpened(false)
  }
  const { tone, Icon } = issueLook(issue, restoreKind)
  return (
    <Popover
      open={open}
      onOpenChange={changeOpen}
      keepFocus={autoOpened}
      width={320}
      align="start"
      ariaLabel={text}
      trigger={
        <button
          type="button"
          data-doc-status-pill={issue}
          data-tone={tone}
          aria-label={t('topbar.issueAria', { status: text })}
          title={title}
          className={cn(
            'inline-flex h-6 min-w-0 shrink items-center gap-1 rounded-full px-2 text-xs font-medium outline-none',
            'focus-visible:focus-ring',
            PILL_TONE[tone],
          )}
        >
          <Icon size={ICON_SIZE.sm} className="shrink-0" aria-hidden />
          <span data-save-text className="truncate max-[899px]:sr-only">
            {text}
          </span>
        </button>
      }
    >
      <div data-doc-status-popover={issue} className="flex flex-col gap-2 p-1">
        <IssueBody issue={issue} close={() => changeOpen(false)} />
      </div>
    </Popover>
  )
}

function IssueBody({ issue, close }: { issue: DocIssue; close: () => void }) {
  const { t } = useTranslation('workspace')
  const notice = useDocumentStore((s) => s.docNotice)
  const [reviewError, setReviewError] = useState<'changed' | 'unavailable' | null>(null)
  const saveIssue = useDocumentStore((s) => s.saveIssue)
  const lastDoc = useProjectStore((s) => s.lastDocumentIssue)
  const restoreIssue = useDocumentStore((s) => s.restoreIssue)
  // 订阅「能不能发反馈」：能力是启动后异步读到的，说明块先渲染的话不能漏掉这颗按钮
  const canSendFeedback = useDiagSendStore((s) => s.capability !== null)
  const done = (fn: () => unknown) => () => {
    close()
    void fn()
  }
  const head = (title: string, body?: ReactNode) => (
    <>
      <p className="type-title text-ink">{title}</p>
      {body && <p className="type-reading text-ink-2">{body}</p>}
    </>
  )
  const row = (children: ReactNode) => <div className="flex flex-wrap items-center gap-1.5 pt-1">{children}</div>

  if (issue === 'conflict') {
    return (
      <>
        {head(
          saveIssue?.kind === 'recovery'
            ? t('backend.document_recovery_required', { ns: 'errors' })
            : t(saveIssue?.kind === 'stale' ? 'docBanner.conflictStale' : 'docBanner.conflictExternal'),
          hasDiskSummary(saveIssue?.disk) ? <ConflictDetail disk={saveIssue?.disk} /> : undefined,
        )}
        {row(<ConflictActions onAction={close} />)}
      </>
    )
  }
  if (issue === 'folder_missing') {
    return (
      <>
        {head(t('docBanner.folderMissingTitle'))}
        {row(
          <Button variant="primary" size="sm" data-folder-missing-action onClick={done(startRelocate)}>
            {t('docBanner.folderMissingChoose')}
          </Button>,
        )}
      </>
    )
  }
  if (issue === 'save_error') {
    return (
      <>
        {head(t('topbar.saveError'), t('docBanner.saveErrorBody'))}
        {row(
          <Button variant="primary" size="sm" onClick={done(saveNow)}>
            {t('docBanner.retry')}
          </Button>,
        )}
      </>
    )
  }
  if (issue === 'restore' && restoreIssue) return <RestoreIssueBody issue={restoreIssue} close={close} />
  if (issue === 'restore_meta') return <RestoreMetaBody close={close} />
  if (issue === 'recovery' && notice?.kind === 'recovery') {
    const s = notice.summary
    const review = (choose: typeof recoverLocalCopy) => () => {
      if (choose(notice)) close()
      else setReviewError(useDocumentStore.getState().docNotice === notice ? 'unavailable' : 'changed')
    }
    return (
      <>
        {head(
          t('docBanner.recoveryTitle'),
          // 文档名是用户内容，作为插值原样透出
          t('docBanner.recoveryBody', {
            name: s.name,
            canvases: s.canvases,
            objects: s.objects,
            time: formatTime(s.savedAt),
          }),
        )}
        {reviewError && (
          <p className="type-reading text-ink" role="alert" data-recovery-review={reviewError}>
            {reviewError === 'changed' ? t('docBanner.recoveryChanged') : t('docBanner.recoveryUnavailable')}
          </p>
        )}
        {row(
          <>
            <Button variant="primary" size="sm" data-recovery-action="recover" onClick={review(recoverLocalCopy)}>
              {t('docBanner.recover')}
            </Button>
            <Button size="sm" data-recovery-action="keep-main" onClick={review(discardLocalCopy)}>
              {t('docBanner.keepMain')}
            </Button>
          </>,
        )}
      </>
    )
  }
  if (issue === 'last_doc' && lastDoc) {
    return (
      <>
        {/* 文档名是用户内容，作为插值原样透出 */}
        {head(t('docBanner.lastDocTitle', { name: lastDoc.name || t('docBanner.lastDocUnnamed') }), t('docBanner.lastDocBody'))}
        {row(
          <>
            <Button variant="primary" size="sm" onClick={done(() => useProjectStore.getState().openLastDocument())}>
              {t('docBanner.lastDocOpen')}
            </Button>
            <Button size="sm" onClick={done(() => useProjectStore.getState().dismissLastDocumentIssue())}>
              {t('docBanner.dismiss')}
            </Button>
          </>,
        )}
      </>
    )
  }
  if (issue === 'too_new' && notice?.kind === 'schema_too_new') {
    const browserFeedback = isDesktop() || !canSendFeedback ? undefined : feedbackAction()
    return (
      <>
        {head(t('docBanner.tooNewTitle', { product: PRODUCT_NAME }), t('docBanner.tooNewBody', { product: PRODUCT_NAME }))}
        {row(
          <>
          {/* 桌面版：主按钮直接去查新版（查到顺手下载）。浏览器版没有壳里的更新通道：主按钮是
              「发送问题反馈」（#1920 合同裁定，ADR 0176 第 9 行的 ③），不留一个只会「知道了」的死胡同 */}
          {isDesktop() ? (
            <Button variant="primary" size="sm" data-docbanner-check-update onClick={done(() => void checkNewerBuild())}>
              {t('docBanner.checkUpdate')}
            </Button>
          ) : (
            browserFeedback && (
              <Button variant="primary" size="sm" data-docbanner-feedback onClick={done(browserFeedback.run)}>
                {formatMessage(browserFeedback.label)}
              </Button>
            )
          )}
          <Button
            size="sm"
            onClick={done(() => {
              // 「上次的排版没打开」指的若是同一份：一起收掉，否则关掉这句后又冒出一个只会失败的重试
              if (lastDoc?.id === notice.docId) useProjectStore.getState().dismissLastDocumentIssue()
              dismissDocNotice()
            })}
          >
            {t('docBanner.dismiss')}
          </Button>
          </>,
        )}
      </>
    )
  }
  return null
}

export function DocumentMenu() {
  const { t } = useTranslation('workspace')
  const name = useDocumentStore((s) => s.projectMeta.name)
  const documentId = useDocumentStore((s) => s.documentId)
  const recentDocs = useDocumentStore((s) => s.recentDocs)
  const hasMultipleCanvases = useDocumentStore((s) => s.canvases.length > 1)
  const originOn = useOriginSwitch((s) => s.on)
  const hasOriginProject = useDocumentStore((s) => s.canvases.some(canvas => {
    const objects = canvas.id === s.activeCanvasId ? s.doc.objects : canvas.objects
    return objects.some(o => o.type === 'panel' && !!o.originProject)
  }))
  const projectFile = useActiveProjectFile()
  // 「始终保存」时文档名旁没有「项目里那份落后」的空心环（ADR 0211 第二期 PR 3）；只有应急回退才保留
  const alwaysSavedUi = useProjectStore((s) => !!s.project?.open && s.project.autosave_into_project === true)
  // 顶栏「命名排版」按钮收起（窄窗口）时，排版菜单里补一条同样的入口
  const keepVersionInBar = useKeepVersionButtonShown()
  const squeeze = useTopBarSqueeze()
  const [editing, setEditing] = useState(false)
  const [packageSelectionOpen, setPackageSelectionOpen] = useState(false)
  const [draft, setDraft] = useState(name)
  const triggerRef = useRef<HTMLButtonElement>(null)
  // Enter / Esc 收起改名把焦点还给文档名按钮；点别处收的（失焦）不还（Codex #833，判据见 `ui/useRenameFocusReturn`）
  const markKeyFinish = useRenameFocusReturn(editing, triggerRef)

  useEffect(() => setDraft(name), [name])

  const recent = useMemo(
    () => recentDocs.filter((r) => r.id !== documentId),
    [recentDocs, documentId],
  )

  if (editing) {
    return (
      <TextInput
        autoFocus
        value={draft}
        aria-label={t('topbar.documentName')}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          setEditing(false)
          if (draft.trim() && draft !== name) setDocumentName(draft.trim())
        }}
        onKeyDown={(e) => {
          e.stopPropagation()
          if (e.key === 'Enter') {
            markKeyFinish()
            ;(e.target as HTMLInputElement).blur()
          }
          if (e.key === 'Escape') {
            markKeyFinish()
            setDraft(name)
            setEditing(false)
          }
        }}
        // 可编辑框只有一副（宪法第五节）：聚焦态由 fieldBox 给，不自己画一圈 accent 实线。
        // 画布页签的重命名早就是 TextInput，这里是最后一处手写的（2026-09-15 打磨 T4）
        className="w-40"
      />
    )
  }

  const menu = (
    <Menu
      // 非模态：单击开菜单、双击改名（2026-10-07 设计审计 §10.1 P2）——模态菜单一开，第二下落不回触发器上
      modal={false}
      trigger={
        <Button
          ref={triggerRef}
          size="md"
          // 文档名最后才截断（`topBarSqueeze` 第 6 级），截也留出 96 px，不会只剩省略号
          className={cn(
            'max-w-52 text-ink-2',
            squeeze >= SQUEEZE.truncateNames
              ? 'min-w-24 shrink max-[899px]:min-w-0'
              : 'shrink-0 max-[899px]:min-w-0 max-[899px]:shrink',
          )}
          aria-label={t('topbar.documentLabel', { name })}
          data-document-menu
          title={t('topbar.documentRenameHint')}
          onDoubleClick={() => setEditing(true)}
          onKeyDown={(e) => {
            if (e.key !== 'F2') return
            e.preventDefault()
            setEditing(true)
          }}
        >
          <span className="truncate">{name}</span>
          {/* 点的词汇（2026-10-07 设计审计 §10.1 P2）：**空心环 = 还没写进项目文件**（ADR 0096，项目里那份落后于这份排版）；
              实心 accent 点只留给「有更新」（「更多」上那颗）。画布页签上不再有「未保存」点 */}
          {projectFile?.dirty && !alwaysSavedUi && (
            <span
              data-project-file-dirty
              aria-label={t('topbar.projectFileUnsaved', { file: projectFile.file })}
              title={t('topbar.projectFileUnsaved', { file: projectFile.file })}
              className="size-1.5 shrink-0 rounded-full ring-1 ring-ink-3"
            />
          )}
          <ChevronDown size={ICON_SIZE.xs} className="shrink-0 text-ink-3" />
        </Button>
      }
    >
      <MenuItem onSelect={() => setEditing(true)} shortcut={keyOf('tabRename')}>
        {t('topbar.renameDocument')}
      </MenuItem>
      <MenuItem data-new-document onSelect={newBlankDocument}>{t('topbar.newBlankDocument')}</MenuItem>

      <MenuSeparator />
      <MenuLabel>{t('topbar.projectDocuments')}</MenuLabel>
      {!keepVersionInBar && (
        <MenuItem data-keep-version-item onSelect={() => void keepVersionFromMenu()} shortcut={keyOf('save')}>
          {t('topbar.keepVersionMenu')}
        </MenuItem>
      )}
      <MenuItem
        onSelect={() => useUiStore.getState().setLayoutOpen(true, 'save')}
        shortcut={keyOf('saveAs')}
      >
        {t('topbar.saveDocumentAs')}
      </MenuItem>
      <MenuItem data-open-document onSelect={() => useUiStore.getState().setLayoutOpen(true, 'load')}>
        {t('topbar.openDocument')}
      </MenuItem>
      {originOn && (
        <MenuSub label={t('topbar.originIntegration')} width={264} data-origin-menu>
          <MenuItem onSelect={openOriginGraph}>{t('topbar.openOriginGraph')}</MenuItem>
          <SaveOriginCopyItem />
          {hasOriginProject && (
            <MenuItem data-export-origin-package onSelect={() => void exportPackage('origin-project')}>
              {t('topbar.exportOriginPackage')}
            </MenuItem>
          )}
        </MenuSub>
      )}
      <MenuItem onSelect={() => void exportPackage()}>{t('topbar.exportPackage')}</MenuItem>
      {hasMultipleCanvases && (
        <>
          <MenuItem onSelect={() => void exportPackage('canvas')}>{t('topbar.exportCanvasPackage')}</MenuItem>
          <MenuItem onSelect={() => setPackageSelectionOpen(true)}>{t('topbar.exportSelectedCanvases')}</MenuItem>
        </>
      )}
      <MenuItem onSelect={importPackage}>{t('topbar.importPackage')}</MenuItem>

      <MenuSeparator />
      <MenuLabel>{t('topbar.recentDocuments')}</MenuLabel>
      {recent.length === 0 ? (
        <MenuItem disabled>{t('topbar.noOtherDocuments')}</MenuItem>
      ) : (
        recent.map((r) => (
          <MenuItem
            key={r.id}
            data-recent-document={r.id}
            onSelect={() => void openRecentEntry(r)}
            shortcut={formatTime(r.savedAt)}
          >
            {/* 文档名是用户内容，作为插值原样透出 */}
            {(r.canvases ?? 1) > 1
              ? t('topbar.recentEntryMulti', {
                  name: r.name,
                  canvases: r.canvases,
                  count: r.objects,
                })
              : t('topbar.recentEntry', { name: r.name, count: r.objects })}
            {/* 索引跨项目共用一份：别的项目的文档要标出来，否则用户会把它当成
                本项目的一份版本打开，而它引用的素材在这个项目里根本不存在
                （审计 T04）。归属未记的旧条目**什么都不标**——那是「不知道」。 */}
            {foreignProjectLabel(r, currentProjectId()) && (
              <span className="ml-1 shrink-0 text-xs text-ink-faint">
                {foreignProjectLabel(r, currentProjectId())}
              </span>
            )}
          </MenuItem>
        ))
      )}
    </Menu>
  )
  return (
    <>
      {menu}
      {packageSelectionOpen && <CanvasPackageDialog onClose={() => setPackageSelectionOpen(false)} />}
    </>
  )
}

/** 撤销 / 重做：挨着导出（2026-10-07 设计审计 §10.1 P2） */
function UndoRedo() {
  const { t } = useTranslation(['workspace', 'common'])
  const fmt = useFormatMessage()
  const canUndo = useDocumentStore((s) => s.past.length > 0)
  const canRedo = useDocumentStore((s) => s.future.length > 0)
  const undoLabel = useDocumentStore((s) => s.past.at(-1)?.label)
  const redoLabel = useDocumentStore((s) => s.future[0]?.label)

  // 必须走带 undoRedoBlocked 守卫的入口：拖动进行中点撤销会把事务当场结算，
  // 后续位移绕过历史（真实撞见过的数据损坏路径）
  const runUndo = () => runUndoRedo(false)
  const runRedo = () => runUndoRedo(true)

  return (
    <div className="flex shrink-0 items-center gap-0.5">
      <Tip
        label={
          undoLabel
            ? t('workspace:topbar.undoWith', { label: fmt(undoLabel) })
            : t('workspace:topbar.undo')
        }
        shortcut={keyOf('undo')}
      >
        <Button
          size="icon"
          disabled={!canUndo}
          onClick={runUndo}
          data-history-action="undo"
          aria-label={t('workspace:topbar.undo')}
        >
          <Undo2 size={ICON_SIZE.md} />
        </Button>
      </Tip>
      <Tip
        label={
          redoLabel
            ? t('workspace:topbar.redoWith', { label: fmt(redoLabel) })
            : t('workspace:topbar.redo')
        }
        shortcut={keyOf('redo')}
      >
        <Button
          size="icon"
          disabled={!canRedo}
          onClick={runRedo}
          data-history-action="redo"
          aria-label={t('workspace:topbar.redo')}
        >
          <Redo2 size={ICON_SIZE.md} />
        </Button>
      </Tip>
    </div>
  )
}

function ExportButton() {
  const { t } = useTranslation('workspace')
  return (
    <Tip label={t('topbar.exportTip')} shortcut={keyOf('export')}>
      <Button
        variant="primary"
        size="md"
        className="rounded-full px-3.5"
        data-onboarding-anchor="export"
        onClick={() => useUiStore.getState().setExportOpen(true)}
      >
        <Download size={ICON_SIZE.md} />
        {/* 窄于 900 只留图标：文字进读屏（sr-only），按钮的可达名不变 */}
        <span className="max-[899px]:sr-only">{t('topbar.export')}</span>
      </Button>
    </Tip>
  )
}

/** 低频全局动作收进「更多」：刷新 / 接入状态 / 命令面板 / 帮助（样式与画布设置各有唯一的家：左栏「样式」、右栏「画布」页签，审计 A2） */
export function MoreMenu({ writeBackItem }: { writeBackItem: ReactNode }) {
  const { t } = useTranslation('workspace')
  const ui = () => useUiStore.getState()
  // 打招呼的是启动时那个 UpdateNoticeDialog（「稍后」按版本记住）；这里只在
  // 「更多」上点一个圆点、菜单里给一条入口——用户说过稍后之后仍留着的安静提醒。
  const update = useUpdateStore((s) => s.status)
  const desktopUpdate = useUpdateStore((s) => s.desktopUpdate)
  const hasUpdate = !!update?.update_available || !!desktopUpdate
  const latest = desktopUpdate?.version ?? update?.latest
  const tutorialKind = useOnboardingStore((s) => tutorialEntry(s.status))
  // 顶栏「新手教程」胶囊还在时，菜单里不重复列这一项（同一个判据）
  const chipVisible = useTutorialChipVisible()
  return (
    <Menu
      width={196}
      // 从触发钮右缘垂下（与缩放菜单同一规则）：默认 align=start 时 Radix 碰到视口右缘
      // 会把整块贴到窗口边上，与顶栏 12 的内边距不齐（2026-09-15 打磨 T3）
      align="end"
      trigger={
        // data-more-menu：e2e 的稳定锚点，写回入口住在这个菜单里、要先打开它
        <Button size="icon" data-more-menu aria-label={t(hasUpdate ? 'topbar.moreWithUpdate' : 'topbar.more')}>
          <span className="relative">
            <Ellipsis size={ICON_SIZE.md} />
            {hasUpdate && (
              <span
                aria-hidden
                // 实心 accent 点 = 有更新（点的词汇：空心环是「还没写进项目文件」，见文档名）
                data-update-dot
                className="absolute -right-0.5 -top-0.5 size-1.5 rounded-full bg-accent"
              />
            )}
          </span>
        </Button>
      }
    >
      {hasUpdate && (
        <>
          <MenuItem onSelect={() => ui().setSettingsOpen(true, 'about')}>
            <span className="flex items-center gap-2">
              <span className="size-1.5 shrink-0 rounded-full bg-accent" aria-hidden />
              {t('topbar.updateAvailable', { version: latest })}
            </span>
          </MenuItem>
          <MenuSeparator />
        </>
      )}
      {/* 按用户目的分两组、各带小标题（2026-10 UI 审计 D2）：文件｜帮助。
          「论文样式 · 画布设置」已收敛到左栏「样式」与右栏「画布」页签（审计 A2），「视图」组随之没有了 */}
      <MenuLabel>{t('topbar.moreGroup.file')}</MenuLabel>
      {writeBackItem}
      {/* 与命令面板同一批 helper：刷新走统一刷新端点，接入状态走 readiness store */}
      <MenuItem onSelect={() => void refreshProjectNow()}>{t('topbar.refreshProject')}</MenuItem>
      <MenuItem
        onSelect={() => useProjectReadinessStore.getState().openCenter({ source: 'palette' })}
      >
        {t('topbar.readiness')}
      </MenuItem>
      <MenuSeparator />
      <MenuLabel>{t('topbar.moreGroup.help')}</MenuLabel>
      <MenuItem onSelect={() => usePalette.getState().setOpen(true)} shortcut={keyOf('palette')}>
        {t('topbar.commandPalette')}
      </MenuItem>
      <MenuItem onSelect={() => ui().setShortcutHelpOpen(true)} shortcut={keyOf('help')}>
        {t('topbar.shortcutHelp')}
      </MenuItem>
      {/* 开始 / 继续 / 重新开始教程：文案与动作都来自 lib/onboarding/tutorial，不在这里判状态 */}
      {!chipVisible && (
        <MenuItem onSelect={() => void runTutorialEntry('help')} data-onboarding-anchor="help-tutorial">
          {t(`topbar.tutorial.${tutorialKind}`)}
        </MenuItem>
      )}
    </Menu>
  )
}

/**
 * 顶栏的**项目锚点**（2026-10 设计审计第二轮）：项目接入状态贴在项目名后面——此前是工作面板里的一条提示条
 * 「已找到 N 张图：……」，把画布往下推。
 *
 * 判据只有一份：出不出现、显示哪一份报告都是 `bannerReport`（全部可编辑 / 空项目 / 报告未到 / 这一版已关掉都不出现）；
 * 接入中心开着时不重复说。胶囊只说最要紧的一个数：有待连接的 → warn「N 张待连接」，否则中性「N 张仅版面」——
 * `layout_only` 不是错误（那些图照样能排版、裁剪、标注和导出），不画成警告。点开是与文档芯片同一副 320 宽说明块：
 * 全句 + 「查看接入状态」（打开接入中心）+ 「关闭」（按报告指纹关掉，事实变了会再出现——所以文案不许诺「不再」）。
 */
export function ProjectStatusPill() {
  const { t } = useTranslation(['workspace', 'common'])
  const fullReport = useProjectReadinessStore(bannerReport)
  const assetPanels = useAssetStore((s) => s.panels)
  const viewScope = useAssetStore((s) => s.viewScope)
  const centerOpen = useUiStore((s) => s.registryOpen)
  const [open, setOpen] = useState(false)
  // 按看得见的图计数（ADR 0184）：同一张图的几份文件算一张；从脚本进来时范围外的散图不算、也不出胶囊
  const chartFiles = useChartFileIds()
  // 已作为计算图表打开的 Origin 图改得动，不算「仅可排版」
  const report = useMemo(
    () => (fullReport ? chartsEditable(scopeReadiness(fullReport, assetPanels, viewScope), chartFiles) : null),
    [fullReport, assetPanels, viewScope, chartFiles],
  )
  if (!report || centerOpen || report.summary.total <= 0 || allEditable(report.summary)) return null
  const { total, editable, layout_only: layoutOnly } = report.summary
  const pending = pendingCount(report.summary)
  const tone: StatusTone = pending > 0 ? 'warn' : 'neutral'
  const text =
    pending > 0
      ? t('workspace:readiness.pillPending', { count: pending })
      : t('workspace:readiness.pillLayoutOnly', { count: layoutOnly })
  const summary = t('workspace:readiness.bannerSummary', { total, editable, pending, layoutOnly })
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      width={320}
      align="start"
      ariaLabel={summary}
      trigger={
        <button
          type="button"
          data-project-status-pill={tone}
          aria-label={t('workspace:readiness.pillAria', { status: text })}
          title={summary}
          className={cn(
            'inline-flex h-6 min-w-0 shrink items-center gap-1 rounded-full px-2 text-xs font-medium outline-none',
            'focus-visible:focus-ring',
            PILL_TONE[tone],
          )}
        >
          <Images size={ICON_SIZE.sm} className="shrink-0" aria-hidden />
          <span className="truncate max-[899px]:sr-only">{text}</span>
        </button>
      }
    >
      <div data-project-status-popover className="flex flex-col gap-2 p-1">
        <p className="type-title text-ink">{summary}</p>
        <div className="flex flex-wrap items-center gap-1.5 pt-1">
          <Button
            variant="primary"
            size="sm"
            data-project-status-action="open-center"
            onClick={() => {
              setOpen(false)
              // 遥测的入口值沿用 'banner'：后端白名单是闭集，它说的是「项目接入状态的那句提示」，换了位置不换语义
              useProjectReadinessStore.getState().openCenter({ source: 'banner' })
            }}
          >
            {t('workspace:readiness.openCenter')}
          </Button>
          <Button
            size="sm"
            data-project-status-action="dismiss"
            onClick={() => {
              setOpen(false)
              useProjectReadinessStore.getState().dismissBanner()
            }}
          >
            {t('workspace:readiness.pillDismiss')}
          </Button>
        </div>
      </div>
    </Popover>
  )
}
