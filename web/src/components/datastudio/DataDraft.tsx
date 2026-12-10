import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { Segmented } from '@/components/ui/Segmented'
import { canRevealInFileManager, revealProjectFile } from '@/lib/desktop'
import { feedbackAction } from '@/lib/canvasFileIntake'
import { DATA_READ_FAILURE_CODES, KNOWN_NOTHING_REASONS, isLargeFile, noteJoin } from '@/lib/dataFigure'
import { useFormatMessage } from '@/i18n/react'
import { useDataBatchStore } from '@/store/dataBatchStore'
import '@/lib/dataFigureHost'
import { overviewKeyOf, useDataFigureStore } from '@/store/dataFigureStore'
import { useDocumentStore } from '@/store/documentStore'
import { cn } from '@/lib/utils'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'
import { AiLine, CandidateStage, useDrawingLine } from './CandidateStage'
import { groupBasisOf, xBasisOf, yNotAdopted } from '@/lib/dataBasis'
import { useConnectAiWatch } from './useConnectAi'
import { DataFeedbackLink, INLINE_TEXT_BUTTON } from './DataFeedbackLink'
import { DataStrip } from './DataStrip'
import { useReadProgress } from './useReadProgress'
import { usePrepareAvailable } from './usePrepareAvailable'
import { prepareKey, usePrepareStore } from '@/store/dataPrepareStore'

/** 正文字号、左对齐、没有底色块和图标的一句话（失败 / 说明都用它） */
function Line({ children, anchor, withFeedback }: { children: React.ReactNode; anchor?: string; withFeedback?: boolean }) {
  // 失败 / 画不出的那一行：行末多一个行内的「反馈绘图问题」（开关关着时不渲染，行与原来逐像素相同）
  if (withFeedback)
    return (
      <p {...(anchor ? { [anchor]: '' } : {})} className="flex items-baseline justify-center gap-2.5 text-base text-ink">
        <span>{children}</span>
        <DataFeedbackLink />
      </p>
    )
  return (
    <p {...(anchor ? { [anchor]: '' } : {})} className="text-base text-ink">
      {children}
    </p>
  )
}

/**
 * 大文件（> 5 MiB）读表 / 出候选时的一句话 + 行内的「取消」：没有百分比（后端没有进度信号，不编造）；取消 = 不再等这次请求（后端没有取消接口）。
 * 小文件不渲染它，界面与原来逐像素相同。按钮在一行里、不撑高（负外边距吃掉按钮比文字行多出的高度）。
 */
function LargeReadLine({ lead }: { lead?: boolean }) {
  const { t } = useTranslation('ai')
  const rid = useDataFigureStore((s) => s.readRid)
  const p = useReadProgress(rid)
  // 有比例才显示（indeterminate / none / 请求失败 = 只有那一句话）；比例由后端保证单调不减
  const f = p?.state === 'running' && !p.indeterminate && typeof p.fraction === 'number' ? Math.min(1, Math.max(0, p.fraction)) : null
  const pct = f == null ? null : Math.floor(f * 100)
  // 后端说这一步不能取消（或已经结束 / 已被取消）就不给按钮；还没拿到进度时先给
  const cancellable = p == null || p.state === 'none' || (p.state === 'running' && p.cancellable !== false)
  return (
    <p data-large-read {...(lead ? { 'data-draft-lead': '' } : {})} className={cn('flex items-baseline gap-2.5 text-base text-ink-2', lead && 'mb-3.5 h-5')} role="status">
      <span className="min-w-0 truncate">
        {t('dataFigureV2.working.readingLarge')}
        {pct != null && <span data-large-read-pct className="ml-1.5 tabular-nums">{pct}%</span>}
      </span>
      {cancellable && (
        <button
          type="button"
          data-large-read-cancel
          title={t('dataFigureV2.working.cancelHint')}
          onClick={() => void useDataFigureStore.getState().cancelRead()}
          className="-my-0.5 h-6 shrink-0 rounded-full px-2.5 text-sm text-ink-2 outline-none hover:bg-surface-hover hover:text-ink focus-visible:focus-ring"
        >
          {t('dataFigureV2.working.cancel')}
        </button>
      )}
    </p>
  )
}

/**
 * 临时标签的内容区（画布标签栏里的临时标签激活时，盖在画布位置上；画布与文档原样不动）：
 * 上面是候选画法网格（或一句话的说明），下面是数据条。出图中被点的那张带扫光、其余淡掉。
 * Esc 关临时标签；切到别的画布标签时临时标签留着但不激活。
 */
export function DataDraft() {
  const { t, i18n } = useTranslation('ai')
  const fm = useFormatMessage()
  useConnectAiWatch() // 连接变化的观察（常驻宿主；重跑「读懂数据」不依赖右栏 / 抽屉是否开着）
  const open = useDataFigureStore((s) => s.draftOpen)
  const active = useDataFigureStore((s) => s.draftActive)
  const selected = useDataFigureStore((s) => s.selected)
  const group = useDataFigureStore((s) => s.group)
  const sources = useDataFigureStore((s) => s.sources)
  const overviewGen = useDataFigureStore((s) => s.overviewGen)
  const overviews = useDataFigureStore((s) => s.overviews)
  const headerRows = useDataFigureStore((s) => s.headerRows)
  const autoHeaderRows = useDataFigureStore((s) => s.autoHeaderRows)
  const prepareAvailable = usePrepareAvailable()
  const files = useDataFigureStore((s) => s.files)
  // 合画的数据条此刻看第几个文件（默认第一个）；换了一组就回到第一个
  const [stripIdx, setStripIdx] = useState(0)
  const groupKey = group ? group.map((r) => `${r.path}|${r.sheet}`).join('\n') : null
  useEffect(() => setStripIdx(0), [groupKey])
  const stripRef = group ? (group[Math.min(stripIdx, group.length - 1)] ?? selected) : selected
  const stripKey = stripRef ? `${stripRef.path}|${stripRef.sheet}|${headerRows[stripRef.path] ?? ''}` : null
  // 切到某个文件才读它的概览（读过的不重读；该文件的表头行换了键就变，会重读）
  useEffect(() => {
    if (group && stripRef) useDataFigureStore.getState().ensureOverview(stripRef)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stripKey, groupKey, overviewGen])
  const phase = useDataFigureStore((s) => s.phase)
  const allCandidates = useDataFigureStore((s) => s.candidates)
  const thumbs = useDataFigureStore((s) => s.thumbs)
  const glyphGaps = useDataFigureStore((s) => s.glyphGaps)
  const session = useDataFigureStore((s) => s.session)
  const headerRowUsed = useDataFigureStore((s) => s.headerRowUsed)
  const unitsRow = useDataFigureStore((s) => s.unitsRow)
  const reasons = useDataFigureStore((s) => s.nothingReasons)
  const nothingN = useDataFigureStore((s) => s.nothingN)
  const nothingMax = useDataFigureStore((s) => s.nothingMax)
  const xNotes = useDataFigureStore((s) => s.xNotes)
  const askedY = useDataFigureStore((s) => s.answers.y)
  const adoptedY = useDataFigureStore((s) => s.roles?.yAll ?? null)
  const rolesNow = useDataFigureStore((s) => s.roles)
  const answersNow = useDataFigureStore((s) => s.answers)
  const autoPicksNow = useDataFigureStore((s) => s.autoPicks)
  const error = useDataFigureStore((s) => s.error)
  const errorCode = useDataFigureStore((s) => s.errorCode)
  const drawingId = useDataFigureStore((s) => s.drawingId)
  const purpose = useDataFigureStore((s) => s.purpose)
  const previewKey = useDataFigureStore((s) => s.previewKey)
  const problem = useDataFigureStore((s) => s.problem)
  const preparedInfo = useDataFigureStore((s) => s.preparedInfo)
  const groupLevels = useDataFigureStore((s) => s.groupLevels)
  const understanding = useDataFigureStore((s) => s.understanding)
  const aiOutcome = useDataFigureStore((s) => s.aiOutcome)
  // AI 此刻在不在为这份数据出力：「读懂数据」在跑 = 正在分析；刚出结论 = 已调整 / 已核对（停留几秒）。合画不显示
  // 整理脚本在跑（自动启动的或用户自己发的）= 正在写 / 跑分析脚本：优先于「正在分析」；规则先画出来的那张图在这期间不当结果
  const scripting = usePrepareStore((s) => (selected && !group ? s.sessions[prepareKey(selected.path)]?.state === 'running' : false))
  const ai = group ? null : scripting ? 'scripting' : understanding ? 'thinking' : aiOutcome
  const root = useRef<HTMLDivElement>(null)
  const st = useDataFigureStore.getState
  // 大文件：清单里的大小（> 5 MiB）、读过之后后端给的大表标记（不到 5 MiB 但行数多）任一成立
  const ovNow = (stripRef ?? selected) ? overviews[overviewKeyOf((stripRef ?? selected)!, headerRows)]?.data : null
  const large = !group && (isLargeFile(files.status === 'idle' ? null : files.entries, selected) || ovNow?.large === true)
  // 大文件的缩略图是后端当场画的、要等一阵：沿用已有的那句慢提示（8 秒后换句），不新增文案
  const waitingThumbs = large && phase === 'ready' && allCandidates.length > 0 && !allCandidates.every((c) => thumbs[c.id] === 'ready' || thumbs[c.id] === 'failed')
  const drawingLine = useDrawingLine(drawingId != null || waitingThumbs)
  const feedback = feedbackAction()
  const projectRoot = useProjectStore((s) => s.project?.figures_dir)

  // 切到别的画布（点真标签、新建、别处打开）：临时标签留在标签栏里，但不再激活
  const activeCanvasId = useDocumentStore((s) => s.activeCanvasId)
  const lastCanvas = useRef(activeCanvasId)
  useEffect(() => {
    if (lastCanvas.current !== activeCanvasId) {
      lastCanvas.current = activeCanvasId
      useDataFigureStore.getState().deactivateDraft()
    }
  }, [activeCanvasId])

  // 窄屏（左抽屉是覆盖式的）：点了文件、临时标签激活，抽屉就收起，免得盖住候选
  const draftKey = active && selected ? `${selected.path}|${selected.sheet}` : null
  useEffect(() => {
    if (!draftKey) return
    const ui = useUiStore.getState()
    if (ui.layout === 'narrow' && ui.leftOpen) ui.toggleLeft()
  }, [draftKey])

  // Esc 关临时标签（激活时；对话框 / 菜单自己收的 Esc 不算）
  useEffect(() => {
    if (!active) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      if (document.querySelector('[role="dialog"][data-state="open"], [role="menu"]')) return
      e.preventDefault()
      useDataFigureStore.getState().closeDraft()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active])

  if (!open || !active || !selected) return null
  // 取不到图的（422）静默去掉；推荐标记在剩下的第一张上
  const candidates = allCandidates.filter((c) => thumbs[c.id] !== 'failed')
  const settled = candidates.length > 0 && candidates.every((c) => thumbs[c.id] === 'ready')
  const shown = stripRef ?? selected
  const ovState = overviews[overviewKeyOf(shown, headerRows)]
  const ov = ovState?.data ?? null
  const setRow = (line: number) => st().setHeaderRow(shown.path, shown.sheet, line)
  // 合画：这个文件各自的表头行 / 单位行（响应的 `sources`；没有就退回概览猜的）
  const src = group ? sources?.find((s) => s.path === shown.path && s.sheet === shown.sheet) : undefined
  const labelOf = (r: { path: string; sheet: string | null }): string => {
    const hit = sources?.find((s) => s.path === r.path && s.sheet === r.sheet)
    if (hit) return hit.label
    const base = r.path.slice(r.path.lastIndexOf('/') + 1)
    const name = base.includes('.') ? base.slice(0, base.lastIndexOf('.')) : base
    return r.sheet ? `${name} · ${r.sheet}` : name
  }
  const stripTabs = group ? (
    <Segmented
      ariaLabel={t('dataFigureV2.list.heading')}
      value={String(Math.min(stripIdx, group.length - 1))}
      onChange={(v) => setStripIdx(Number(v))}
      className="w-auto"
      items={group.map((r, i) => ({ value: String(i), label: <span className="whitespace-nowrap px-1">{labelOf(r)}</span> }))}
    />
  ) : undefined

  let top: React.ReactNode
  // 说一句话的空 / 失败 / 提问状态（没有候选可看）：在可用空间里水平垂直居中、文字居中、按钮在文字下面；读表中 / 出候选的状态仍从左上排
  let centered = true
  if (problem?.kind === 'mismatch') {
    const reveal = projectRoot && canRevealInFileManager() ? () => void revealProjectFile(projectRoot, problem.script) : null
    top = (
      <div data-studio-problem className="flex flex-col items-center gap-2">
        <Line>{t('dataFigureV2.result.mismatch')}</Line>
        <p className="text-sm text-ink-2">{t('dataFigureV2.problem.mismatchNext')}</p>
        <p className="w-full min-w-0 font-mono text-xs text-ink-3" data-studio-script-path title={problem.script}>
          <MiddleEllipsis text={problem.script} kind="path" title={false} />
        </p>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <Button variant="primary" size="lg" data-studio-primary onClick={() => st().dismissProblem()}>
            {t('dataFigureV2.problem.otherWay')}
          </Button>
          {reveal && (
            <Button variant="secondary" size="lg" onClick={reveal}>
              {t('dataFigureV2.problem.reveal')}
            </Button>
          )}
          {feedback && (
            <Button variant="ghost" size="lg" onClick={feedback.run}>
              {fm(feedback.label)}
            </Button>
          )}
        </div>
      </div>
    )
  } else if (problem?.kind === 'unwritable') {
    top = (
      <div data-studio-problem className="flex flex-col items-center gap-2">
        <Line>{t('dataFigureV2.problem.unwritable')}</Line>
        <Button variant="primary" size="lg" className="mt-1" data-studio-primary onClick={() => useProjectStore.getState().showPicker()}>
          {t('dataFigureV2.problem.otherFolder')}
        </Button>
      </div>
    )
  } else if (problem?.kind === 'commit' || phase === 'failed') {
    const err = problem?.kind === 'commit' ? problem.error : error
    const canRetry = problem?.kind !== 'commit' || problem.retryable
    top = (
      <div data-studio-problem className="flex flex-col items-center gap-2">
        {/* 数据本身读不成时不再说「数据没问题」；出图 / 提交失败等其余原因仍是原句 */}
        <Line withFeedback>{problem?.kind !== 'commit' && errorCode != null && DATA_READ_FAILURE_CODES.includes(errorCode) ? t('dataFigureV2.draft.failedData') : t('dataFigureV2.draft.failed')}</Line>
        {err && <p className="text-sm text-ink-2">{fm(err)}</p>}
        {canRetry && (
          <Button variant="primary" size="lg" className="mt-1" data-studio-primary data-studio-retry onClick={() => void st().retry()}>
            {t('dataFigureV2.problem.retry')}
          </Button>
        )}
      </div>
    )
  } else if (group && (phase === 'mergeFailed' || (phase === 'nothing' && reasons.includes('table_not_found')))) {
    // 合画的出路（`MERGE_FAILURE_CODES` 里的稳定码，以及某份表不在了的 `nothing`）：一句话 + 回到「各画一张」（它的出路）——恢复刚才的选择、回数据抽屉、直接开始
    top = (
      <div data-studio-problem data-studio-group-problem={phase} className="flex flex-col items-center gap-2">
        <Line>{phase === 'mergeFailed' ? (error ? fm(error) : t('dataFigureV2.draft.failed')) : t('dataFigureV2.reason.table_not_found')}</Line>
        <Button variant="primary" size="lg" className="mt-1" data-studio-primary data-studio-group-each onClick={() => useDataBatchStore.getState().drawEach(group)}>
          {t('dataFigureV2.batch.draw')}
        </Button>
      </div>
    )
  } else if (phase === 'unreadable') {
    top = <Line anchor="data-studio-unreadable">{t('dataFigureV2.draft.unreadable')}</Line>
  } else if (phase === 'text') {
    top = <Line anchor="data-studio-text-only">{t('dataFigureV2.draft.allText')}</Line>
  } else if (phase === 'pickrow') {
    // 用户自己点过某一行、按它仍读不成表：说明是哪一行（AI 建议写入的表头行不算）；整理可用时再引导到右侧
    const picked = headerRows[selected.path]
    const userPicked = picked != null && autoHeaderRows[selected.path] !== picked
    top = userPicked ? (
      <div data-studio-pickrow-failed={picked} className="flex flex-col items-center gap-1.5">
        <Line anchor="data-studio-pickrow">{t('dataFigureV2.preview.pickFailed', { n: picked })}</Line>
        {prepareAvailable && <p data-studio-pickrow-prepare className="text-sm text-ink-2">{t('dataFigureV2.preview.pickFailedPrepare')}</p>}
      </div>
    ) : (
      <Line anchor="data-studio-pickrow">{t('dataFigureV2.preview.pickHint')}</Line>
    )
  } else if (phase === 'nothing') {
    const first = reasons.find((r) => KNOWN_NOTHING_REASONS.includes(r))
    // 点名的分组列被拒（取值太多 / 每个取值一行……）：原因那一句之后接上后端说的这一句（码 + 参数），不改写
    const gb = groupLevels?.status === 'rejected' ? groupBasisOf(groupLevels) : null
    const groupWhy = gb ? t(gb.key, gb.params) : null
    top =
      first === 'too_few_points' ? (
        // 只有一两行：说明 + 行内的「仍然绘图」（与大文件那行的「取消」同一种行内文字按钮，没有底色块 / 图标）
        <p data-studio-nothing data-studio-few-points className="flex items-baseline justify-center gap-2.5 text-base text-ink">
          <span>{t('dataFigureV2.reason.too_few_points', { n: nothingN ?? 0 })}</span>
          <button
            type="button"
            data-studio-draw-anyway
            onClick={() => useDataFigureStore.getState().drawAnyway()}
            className={cn('-my-0.5', INLINE_TEXT_BUTTON)}
          >
            {t('dataFigureV2.nothing.drawAnyway')}
          </button>
          <DataFeedbackLink />
        </p>
      ) : (
        <div className="flex flex-col items-center gap-2">
          <Line anchor="data-studio-nothing" withFeedback>
            {[first ? t(`dataFigureV2.reason.${first}`, { max: nothingMax ?? 0 }) : t('dataFigureV2.nothing.generic'), ...xNotes.map((n) => t(n.why === 'id_like' ? 'dataFigureV2.basis.xNotUsedId' : 'dataFigureV2.basis.xNotUsedSingle', { column: n.column }))].join(noteJoin(i18n.language))}
          </Line>
          {groupWhy && <p data-studio-group-levels={groupLevels!.status} className="text-sm text-ink-2">{groupWhy}</p>}
        </div>
      )
  } else if (phase === 'cancelled') {
    top = (
      <div data-studio-cancelled className="flex flex-col items-center gap-2">
        <Line>{t('dataFigureV2.draft.cancelled')}</Line>
        <Button variant="primary" size="lg" className="mt-1" data-studio-primary data-studio-retry onClick={() => void st().retry()}>
          {t('dataFigureV2.draft.readAgain')}
        </Button>
      </div>
    )
  } else if (phase === 'reading') {
    centered = false
    top = large ? <LargeReadLine /> : <p className="text-base text-ink-2" role="status">{t('dataFigureV2.working.reading')}</p>
  } else {
    centered = false
    const pending = phase === 'loading' || phase === 'idle'
    // 依据行末尾的两句（只拼后端给的码与数，不另作判断）：横轴凭什么定下；宽表系列多于默认列数时只画了前几列
    const xb = xBasisOf(rolesNow, answersNow, autoPicksNow)
    const roleNotes = [
      xb ? t(xb.key, { column: xb.column }) : null,
      rolesNow?.yDefault && !('y' in answersNow) ? t('dataFigureV2.basis.yDefault', { count: rolesNow.yDefault.total, shown: rolesNow.yDefault.shown }) : null,
    ].filter((x): x is string => x != null)
    top = (
      <>
        {large && phase === 'loading' ? (
          <LargeReadLine lead />
        ) : (
          drawingId || waitingThumbs || !settled || !ai ? (
            <p data-draft-lead className="mb-1 h-5 text-base text-ink-2" role="status">
              {drawingId || waitingThumbs ? drawingLine : settled ? '' : t('dataFigureV2.working.drawing')}
            </p>
          ) : (
            <div data-draft-lead className="mb-1">
              <AiLine state={ai} />
            </div>
          )
        )}
        <CandidateStage purposeCode={purpose?.code ?? null} items={candidates} thumbs={thumbs} glyphGaps={glyphGaps} pending={pending} drawingId={drawingId} previewKey={previewKey} onPreview={(id) => st().selectPreview(id)} onCreate={(id) => void st().draw(id)} onThumb={(id, ok) => session && st().thumbSettled(session, id, ok)} prepared={preparedInfo} ai={ai} xNotes={xNotes} yNote={yNotAdopted(askedY, adoptedY)} roleNotes={roleNotes} groupLevels={groupLevels} />
      </>
    )
  }

  // 读的是 AI 整理好的表时，底下那条是原文件的前几行与「把第几行当列名」的猜测，对这张表没有意义：不显示
  const noStrip = preparedInfo != null || ((phase === 'unreadable' || phase === 'cancelled') && !ov?.raw_lines?.length)
  return (
    <div
      ref={root}
      data-data-draft
      role="tabpanel"
      aria-label={group ? t('dataFigureV2.batch.groupTitle', { count: group.length }) : selected.path.slice(selected.path.lastIndexOf('/') + 1)}
      // z-sticky：盖住画布，但压在通知轨（z-canvas-chrome）与准备卡（z-drawer）下面，出图期间的通知不会被盖住
      className="absolute inset-0 z-sticky flex flex-col bg-surface"
    >
      <div key={`top|${selected.path}|${selected.sheet}`} className="min-h-0 flex-1 animate-fade-in overflow-auto px-7 pb-6 pt-5" style={{ containerType: 'size' }}>
        {centered ? (
          <div data-draft-centered className="flex min-h-full flex-col items-center justify-center text-center">
            {top}
          </div>
        ) : (
          top
        )}
      </div>
      {!noStrip && (
        <DataStrip
          key={`strip|${selected.path}|${selected.sheet}`}
          ov={ov}
          // 要用户点一行（没出候选）时不显示概览里猜的那一行：0 = 明确没有
          guessRow={phase === 'pickrow' ? 0 : group ? (src?.headerRow ?? null) : headerRowUsed}
          unitsRow={group ? (src?.unitsRow ?? false) : unitsRow}
          tabs={stripTabs}
          loading={ovState?.status === 'loading'}
          forceOpen={phase === 'text' || phase === 'pickrow' || (ov != null && (ov.status === 'unsure' || ov.status === 'unreadable') && ov.raw_lines.length > 0)}
          onHeaderRow={setRow}
        />
      )}
    </div>
  )
}
