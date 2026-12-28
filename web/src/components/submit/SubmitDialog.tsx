/**
 * 「投稿核对」对话框（ADR 0216 §二，高级功能 `submission-pack`）：一个对话框换正文——
 * 起步（期刊 + 各画布编号）→ 核对中（清单 + 外框描边）→ 结果（左列各张图，右列逐条要求：判过的在上，「需要你确认」在下，
 * 每条能改的一颗按钮）。一块画布 = 一张 Figure，按画布顺序编号。
 *
 * 结果页之后：核对报告（预览）→ 保存到文件夹…（保存中：导出、量、写报告）→ 存好了（§二.4 / §八.5）。
 * 计算与落地在 `store/submissionCheckActions`，保存在 `store/submissionSaveActions`；这里只画。
 */
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { Dialog } from '@/components/ui/Dialog'
import { Button } from '@/components/ui/Button'
import { TaskChecklist, type TaskStep } from '@/components/ui/TaskChecklist'
import { EdgeProgress } from '@/components/ui/EdgeProgress'
import { Spinner } from '@/components/ui/Spinner'
import { Tip } from '@/components/ui/Tooltip'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import {
  ArrowLeft,
  BookOpen,
  Check,
  ChevronRight,
  CircleCheck,
  CircleDashed,
  CircleQuestionMark,
  File,
  Folder,
  FolderOpen,
  Minus,
} from '@/components/ui/icons'
import { Segmented } from '@/components/ui/Segmented'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { Select } from '@/components/ui/Select'
import { SummaryRow } from '@/components/ui/SummaryRow'
import { DirBrowser } from '@/components/DirBrowser'
import { CanvasThumb } from '@/components/CanvasThumb'
import { hasFigureSnapshotPreview } from '@/lib/figureSnapshotPreview'
import type { CanvasData, FigureDocument, PanelObject } from '@/types/document'
import type { ThumbObject } from '@/types/thumb'
import { JournalPicker, type JournalPickTarget } from '@/components/journal/JournalPicker'
import { SourceButton } from '@/components/journal/SourceButton'
import { cn } from '@/lib/utils'
import { PRO_NAME } from '@/lib/brand'
import { journalSources } from '@/lib/journals'
import { pickJournal } from '@/lib/journalPick'
import { applyV2, pickV2OnlyJournal } from '@/lib/journalV2'
import type { SubmissionCheckRequirement } from '@/lib/api'
import { columnName, fixLabel, rowEntry, rowName, rowResult, rowStrength, rowWant } from '@/lib/submitRows'
import { useDocumentStore } from '@/store/documentStore'
import { useJournalCatalogStore } from '@/store/journalCatalogStore'
import { canRevealInFileManager, fileManagerKind, revealExportedFile } from '@/lib/desktop'
import { outputName } from '@/lib/exportName'
import { submitFileBases, type SubmitFormat, type SubmitNaming } from '@/lib/submitReport'
import {
  chooseFolderAndSave,
  currentReport,
  replaceAndSave,
  saveSubmission,
  setSubmitColor,
  setSubmitFormat,
  setSubmitNaming,
  showSubmitReport,
  stopSaving,
  useSubmitSaveStore,
} from '@/store/submissionSaveActions'
import {
  ackRequirements,
  closeSubmitDialog,
  columnChoices,
  fixTarget,
  layoutCanvasToWidth,
  layoutChoices,
  isJudged,
  isOutOfLimit,
  openConfirm,
  runSubmitCheck,
  setSubmitJournal,
  stopSubmitCheck,
  submitView,
  useSubmitStore,
  type SubmitCanvas,
} from '@/store/submissionCheckActions'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`submissionCheck.${key}`, { ns: 'dialogs', ...(values ?? {}) })
const fmt = (n: number) => String(Math.round(n * 10) / 10)

/** 选择器写进对话框自己的状态，不碰任何画布的绑定（照「从数据到图」的写法） */
function useDialogTarget(): JournalPickTarget {
  const journal = useSubmitStore((s) => s.journal)
  return useMemo(
    () => ({
      ref: journal ? { id: journal.id, label: journal.label } : undefined,
      select: (journalId, v2) => {
        const catalog = useJournalCatalogStore.getState().catalog
        const pageW = useDocumentStore.getState().doc.page.w
        const pick = pickJournal(journalId, catalog, { pageW })
        setSubmitJournal({ id: journalId, label: pick.label, binding: applyV2(pick.binding, v2) })
      },
      selectV2Only: (entry, patch) => {
        const pageW = useDocumentStore.getState().doc.page.w
        const pick = pickV2OnlyJournal(entry, patch, { pageW })
        setSubmitJournal({ id: entry.id, label: pick.label, binding: pick.binding })
      },
      clear: () => setSubmitJournal(null),
      origin: () => 'submission-check',
    }),
    [journal],
  )
}

function FieldLabel({ children }: { children: React.ReactNode }) {
  return <span className="flex h-7 w-14 shrink-0 items-center text-sm text-ink-3">{children}</span>
}

/**
 * 缩略图里重开后只挂着存档预览的图（没真渲染过，runtime 的「最近一次渲染」缓存地址取不到，会显示成破图「?」）按存档取图。
 * 只认存档预览：核对途中后端占着这些图的 worker，缩略图不再另发一次引擎往返。
 */
function archivedPanelOf(o: ThumbObject): PanelObject | null {
  const panel = o as PanelObject
  return panel.type === 'panel' && hasFigureSnapshotPreview(panel) ? panel : null
}

// ───────────────────────────── 起步 / 核对中 ─────────────────────────────

function Setup({ running }: { running: boolean }) {
  const target = useDialogTarget()
  const journal = useSubmitStore((s) => s.journal)
  const canvases = useDocumentStore((s) => s.canvases)
  const activeId = useDocumentStore((s) => s.activeCanvasId)
  const doc = useDocumentStore((s) => s.doc)
  return (
    <div className="flex flex-col gap-5">
      <div className="flex items-start gap-3">
        <FieldLabel>{st('field.journal')}</FieldLabel>
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <JournalPicker target={target} disabled={running} anchor="data-submit-journal" />
          {!journal && <span className="text-xs text-ink-3">{st('journalHint')}</span>}
        </div>
      </div>
      <div className="flex items-start gap-3 [&>span]:h-auto">
        <FieldLabel>{st('field.figures')}</FieldLabel>
        <ol
          className={cn(
            'grid min-w-0 flex-1 grid-cols-4 gap-3 transition-opacity duration-base',
            !journal && 'opacity-50',
          )}
        >
          {canvases.map((c, i) => {
            const live = submitView<FigureDocument | CanvasData>(c.id === activeId ? doc : c)
            return (
              <li key={c.id} className="flex min-w-0 flex-col gap-1.5" data-submit-figure={c.id}>
                {/* 底框的左缘就是这一列的左缘：缩略图自带一圈留白、页面比例又不一，直接摆会比上下两行缩进一截 */}
                <div className="rounded-md bg-surface-2 p-1">
                  <CanvasThumb page={live.page} objects={live.objects} editedPanel={archivedPanelOf} className={cn('block aspect-[4/3] h-auto w-full', running && 'opacity-60')} />
                </div>
                <div className="flex min-w-0 items-baseline gap-1.5">
                  <span className="text-sm font-medium text-ink">{st('figure', { n: i + 1 })}</span>
                  <span className="min-w-0 truncate text-xs text-ink-3">{c.name}</span>
                </div>
              </li>
            )
          })}
        </ol>
      </div>
      {!running && <FilesRow />}
    </div>
  )
}

/** 「文件」一行：命名与格式收在一行摘要里，点开再改（照原型；不撑大起步页） */
function FilesRow() {
  const canvases = useDocumentStore((s) => s.canvases)
  const naming = useSubmitSaveStore((s) => s.naming)
  const format = useSubmitSaveStore((s) => s.format)
  const ppi = useSubmitSaveStore((s) => s.ppi)
  const color = useSubmitSaveStore((s) => s.color)
  const cmykOnly = useSubmitSaveStore((s) => s.cmykOnly)
  const [open, setOpen] = useState(false)
  const bases = submitFileBases(canvases.map((c) => c.name), naming, [st('report.fileName')])
  if (!bases.length) return null
  const first = outputName(bases[0], format)
  const label = bases.length > 1 ? `${first} … ${outputName(bases[bases.length - 1], format)}` : first
  return (
    <div className="flex items-start gap-3 [&>span]:h-8">
      <FieldLabel>{st('field.files')}</FieldLabel>
      <SummaryRow
        className="-mr-1 ml-0 min-w-0 flex-1"
        label={<span className="truncate text-sm text-ink">{label}</span>}
        value={format === 'pdf' ? st('files.vector') : st('files.ppi', { ppi })}
        open={open}
        onToggle={() => setOpen((v) => !v)}
        data-submit-files=""
      >
        <div className="flex flex-col gap-2 pb-1 pt-2">
          <div className="flex items-center gap-3">
            <span className="w-14 shrink-0 text-xs text-ink-3">{st('files.naming')}</span>
            <Segmented<SubmitNaming>
              value={naming}
              onChange={setSubmitNaming}
              ariaLabel={st('files.naming')}
              className="w-auto"
              items={[
                { value: 'figure', label: 'Figure 1' },
                { value: 'fig', label: 'Fig1' },
                { value: 'name', label: st('files.canvasName') },
              ]}
            />
          </div>
          <div className="flex items-center gap-3">
            <span className="w-14 shrink-0 text-xs text-ink-3">{st('files.format')}</span>
            <Select<SubmitFormat>
              value={format}
              onChange={setSubmitFormat}
              ariaLabel={st('files.format')}
              className="w-44"
              options={[
                { value: 'pdf', label: st('files.pdf') },
                { value: 'tiff', label: st('files.tiff', { ppi }) },
                { value: 'png', label: st('files.png', { ppi }) },
              ]}
            />
          </div>
          {cmykOnly && format !== 'png' && (
            <div className="flex items-center gap-3" data-submit-color="">
              <span className="w-14 shrink-0 text-xs text-ink-3">{st('files.color')}</span>
              <Segmented<'cmyk' | 'rgb'>
                value={color}
                onChange={setSubmitColor}
                ariaLabel={st('files.color')}
                className="w-auto"
                items={[
                  { value: 'cmyk', label: 'CMYK' },
                  { value: 'rgb', label: 'RGB' },
                ]}
              />
            </div>
          )}
        </div>
      </SummaryRow>
    </div>
  )
}

// ───────────────────────────── 结果 ─────────────────────────────

function FigureRow({ c, n }: { c: SubmitCanvas; n: number }) {
  const reqs = useSubmitStore((s) => s.requirements)
  const busy = useSubmitStore((s) => s.busy)
  const pendingId = useSubmitStore((s) => s.pendingId)
  // 激活画布读 doc（canvases 里那份是快照）；分开订阅，选择器不新建对象（否则每次渲染都是新值，重渲染停不下来）
  const isActive = useDocumentStore((s) => s.activeCanvasId === c.id)
  const doc = useDocumentStore((s) => s.doc)
  const snap = useDocumentStore((s) => s.canvases.find((x) => x.id === c.id))
  const raw = isActive ? doc : snap
  if (!raw) return null
  const canvas = submitView<FigureDocument | CanvasData>(raw)
  const choices = c.skipped ? [] : columnChoices(reqs, c.id)
  const w = canvas.page.w
  const panels = canvas.objects.filter((o) => o.type === 'panel' && !o.hidden).length
  // 几张图拼在一块画布上、宽度不是任何一档：按钮交给一键排版排到那一档
  const layouts = c.skipped || choices.length ? [] : layoutChoices(reqs, w, panels)
  const changed = Math.abs(w - c.fromW) > 0.05
  // 右边已写明这张图小于下限 / 超过上限：左边不说「不用改」，也不打勾
  const out = reqs
    .filter((r) => r.check === 'width_min' || r.check === 'height_max')
    .flatMap((r) => r.per_canvas.filter((pc) => pc.canvas === c.id))
  const narrow = out.some((pc) => pc.under)
  const offPage = narrow || out.some((pc) => pc.over)
  const line = c.skipped
    ? st(`skipped.${c.skipped}`)
    : choices.length
      ? st('fig.chooseColumn', { w: fmt(w) })
      : layouts.length
        ? st('fig.layoutHint', { w: fmt(w), count: panels })
      : changed
        ? st('fig.widthChanged', { from: fmt(c.fromW), to: fmt(w) })
        : st(narrow ? 'fig.widthOnly' : 'fig.width', { w: fmt(w) })
  return (
    <li className="flex flex-col gap-2 rounded-lg px-2 py-2" data-submit-result-figure={c.id}>
      <div className="flex items-center gap-3">
        <CanvasThumb page={canvas.page} objects={canvas.objects} editedPanel={archivedPanelOf} className={cn('h-12 w-16 shrink-0', c.skipped && 'opacity-40 grayscale')} />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex min-w-0 items-baseline gap-1.5">
            <span className="shrink-0 text-sm font-medium text-ink">{st('figure', { n })}</span>
            <span className="min-w-0 truncate text-xs text-ink-3">{c.name}</span>
          </div>
          <span className="truncate text-xs tabular-nums text-ink-3" title={line}>{line}</span>
        </div>
        {!c.skipped && !choices.length && !layouts.length && !offPage && (
          <CircleCheck size={ICON_SIZE.sm} className="shrink-0 text-ink-2" aria-label={st('state.ok')} />
        )}
      </div>
      {layouts.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 pl-[76px]">
          {layouts.map((l) => {
            const id = `layout@${c.id}@${l.widthMm}`
            return (
              <Button
                key={l.widthMm}
                variant="secondary"
                size="sm"
                disabled={busy}
                data-submit-layout={l.widthMm}
                onClick={() => void layoutCanvasToWidth(c.id, l.widthMm)}
              >
                {pendingId === id && <Spinner size={ICON_SIZE.sm} />}
                {st('fig.layoutTo', { value: fmt(l.widthMm) })}
              </Button>
            )
          })}
        </div>
      )}
      {choices.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 pl-[76px]">
          {choices.map((ch) => (
            <Button
              key={ch.id}
              variant="secondary"
              size="sm"
              disabled={busy}
              data-submit-column={ch.id}
              onClick={() => void runSubmitCheck([`${ch.id}@${c.id}`], `${ch.id}@${c.id}`)}
            >
              {pendingId === `${ch.id}@${c.id}` && <Spinner size={ICON_SIZE.sm} />}
              {[columnName(ch.column), `${fmt(ch.widthMm)} mm`].filter(Boolean).join(' ')}
            </Button>
          ))}
        </div>
      )}
    </li>
  )
}

function StateMark({ r, done }: { r: SubmissionCheckRequirement; done?: 'fixed' | 'acked' }) {
  // 只是用户「看过了」：细勾，和引擎判过 / 改过的实心勾分开
  if (done === 'acked') return <Check size={ICON_SIZE.sm} className="text-ink-3" aria-label={rowResult(r, done)} />
  if (done || r.state === 'fixed' || r.state === 'pass')
    return <CircleCheck size={ICON_SIZE.sm} className="text-ink-2" aria-label={rowResult(r, done)} />
  if (r.state === 'not_applicable') return <Minus size={ICON_SIZE.sm} className="text-ink-faint" aria-label={rowResult(r, done)} />
  if (r.state === 'choose' && isJudged(r)) return <CircleDashed size={ICON_SIZE.sm} className="text-ink-3" aria-label={rowResult(r, done)} />
  return <CircleQuestionMark size={ICON_SIZE.sm} className="text-ink-3" aria-label={rowResult(r, done)} />
}

function ReqRow({
  r,
  journal,
  sources,
  figNo,
}: {
  r: SubmissionCheckRequirement
  journal: { id: string; label: string }
  sources: ReturnType<typeof journalSources> | null
  figNo: ReadonlyMap<string, number>
}) {
  const done = useSubmitStore((s) => s.done[r.id])
  const busy = useSubmitStore((s) => s.busy)
  const pendingId = useSubmitStore((s) => s.pendingId)
  const entry = rowEntry(r, sources)
  // 栏宽的按钮在左列那张图下面（只改那一张），这里不再给
  const target = !done && !isJudged(r) && r.check !== 'width_final' ? fixTarget(r) : null
  // 超过上限 / 小于下限、要另行转换色彩模式，都跟在这一行后面，不另起一行
  // 没转成 CMYK 是成品里量出来的：点过「看过了」也照写
  const over = (!done || r.saved_color) && isOutOfLimit(r) ? rowResult(r, undefined, figNo) : null
  const convert = !done && r.needs_conversion ? st('result.needsConversion') : null
  // 颜色会变是要让人知道的事：点过「看过了」也照写
  const cmyk =
    r.saved_color === 'cmyk' ? st('result.colorShift') : r.will_convert && !r.saved_color ? st('result.willConvert') : null
  const note = over ?? convert ?? cmyk
  // 要求值短（「CMYK」）时让提示截断；子图编号那一行的要求值是整句原文，改由原文截断、提示写全
  const keepWant = !!note && !r.per_canvas.some((pc) => pc.mismatch)
  const strength = [rowStrength(r), note].filter(Boolean).join(' · ')
  return (
    <li className="flex items-start gap-3 py-2.5" data-submit-req={r.id}>
      <IconSlot className="w-4 text-sm">
        <StateMark r={r} done={done} />
      </IconSlot>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex items-baseline gap-2">
          <span className="shrink-0 whitespace-nowrap text-sm font-medium text-ink">{rowName(r)}</span>
          {/* 有提示时要求值不让位（它本来就短），窄了省略的是提示 */}
          <span className={cn('text-sm text-ink-2', keepWant ? 'shrink-0 whitespace-nowrap' : 'min-w-0 truncate')}>{rowWant(r, entry)}</span>
          {strength && (
            <span className={cn('text-xs text-ink-3', keepWant ? 'min-w-0 truncate' : 'shrink-0')} title={note ? strength : undefined}>{strength}</span>
          )}
        </div>
        {(() => {
          // 「对着原文看一眼」逐行重复没信息量：没判过、没处理、也没有逐图说法时不写这一行
          const line = rowResult(r, done, figNo)
          return over || (!done && r.state === 'confirm' && line === rowResult(r, undefined) && !target) ? null : (
            <span className="text-xs text-ink-3">{line}</span>
          )
        })()}
      </div>
      {target && (
        <IconSlot className="text-sm">
          <Button
            variant="secondary"
            size="sm"
            className="shrink-0"
            disabled={busy}
            data-submit-fix={r.id}
            onClick={() => void runSubmitCheck([r.id], r.id)}
          >
            {pendingId === r.id && <Spinner size={ICON_SIZE.sm} />}
            {fixLabel(target)}
          </Button>
        </IconSlot>
      )}
      <IconSlot className="text-sm">
        <SourceButton journal={journal.label} journalId={journal.id} entries={[entry]} name={rowName(r)} compact />
      </IconSlot>
    </li>
  )
}

function Result() {
  const journal = useSubmitStore((s) => s.journal)!
  const canvases = useSubmitStore((s) => s.canvases)
  const reqs = useSubmitStore((s) => s.requirements)
  const done = useSubmitStore((s) => s.done)
  const busy = useSubmitStore((s) => s.busy)
  const catalog = useJournalCatalogStore((s) => s.catalog)
  const sources = useMemo(() => {
    try {
      return journalSources(journal.id, catalog)
    } catch {
      return null // 只在 v2 里的刊：出处按后端回的 origin 合成
    }
  }, [journal.id, catalog])
  const [confirmOpen, setConfirmOpen] = useState(true)
  const figNo = useMemo(() => new Map(canvases.map((c, i) => [c.id, i + 1])), [canvases])
  const judged = reqs.filter(isJudged)
  // 能照原文改的排在前面（按钮不埋在底下）；其余保持期刊库的顺序
  const confirm = reqs
    .filter((r) => !isJudged(r) && r.state !== 'not_applicable')
    .map((r, i) => ({ r, i, f: fixTarget(r) && !done[r.id] ? 0 : 1 }))
    .sort((a, b) => a.f - b.f || a.i - b.i)
    .map((x) => x.r)
  const open = openConfirm(reqs, done)
  const fixable = open.filter((r) => fixTarget(r))
  const handleAll = () => {
    const ids = fixable.map((r) => r.id)
    const rest = open.filter((r) => !fixTarget(r)).map((r) => r.id)
    ackRequirements(rest)
    if (ids.length) void runSubmitCheck(ids, '*').then(() => {
      // 点了却没改成的，也记「看过了」：按钮不再出现（ADR 0216 §二「改不了的记看过了」）
      const after = useSubmitStore.getState()
      ackRequirements(ids.filter((id) => !after.done[id]))
    })
  }
  return (
    <div className="grid grid-cols-[300px_1fr] gap-6">
      <section className="flex min-w-0 flex-col gap-1">
        <h3 className="px-2 pb-1 text-xs font-medium text-ink-3">{st('figuresTitle', { count: canvases.length })}</h3>
        <ol className="flex flex-col gap-0.5">
          {canvases.map((c, i) => (
            <FigureRow key={c.id} c={c} n={i + 1} />
          ))}
        </ol>
      </section>
      <section className="flex min-w-0 flex-col">
        <h3 className="pb-1 text-xs font-medium text-ink-3">{st('reqTitle', { journal: journal.label })}</h3>
        {judged.length > 0 && (
          <ul className="flex flex-col divide-y divide-border">
            {judged.map((r) => (
              <ReqRow key={r.id} r={r} journal={journal} sources={sources} figNo={figNo} />
            ))}
          </ul>
        )}
        {confirm.length > 0 && (
          <div className="mt-2 flex h-7 items-center justify-between gap-2">
            <button
              type="button"
              onClick={() => setConfirmOpen((v) => !v)}
              className="flex h-7 items-center gap-1.5 rounded-md text-left text-xs font-medium text-ink-3 outline-none hover:text-ink-2 focus-visible:focus-ring"
              aria-expanded={confirmOpen}
            >
              <ChevronRight size={ICON_SIZE.sm} className={cn('transition-transform duration-fast', confirmOpen && 'rotate-90')} aria-hidden />
              {open.length ? st('confirmGroup', { count: open.length }) : st('confirmAllDone')}
            </button>
            {open.length > 0 && (
              <Tip
                label={fixable.length ? st('handleAllTip', { count: fixable.length }) : st('ackAllTip')}
                side="top"
                tone="light"
              >
                <Button variant="secondary" size="sm" disabled={busy} onClick={handleAll} data-submit-handle-all>
                  {fixable.length ? st('handleAll') : st('ackAll')}
                </Button>
              </Tip>
            )}
          </div>
        )}
        {confirmOpen && confirm.length > 0 && (
          <ul className="flex flex-col divide-y divide-border">
            {confirm.map((r) => (
              <ReqRow key={r.id} r={r} journal={journal} sources={sources} figNo={figNo} />
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}

// ───────────────────────────── 核对报告（预览） ─────────────────────────────

/** 纸面预览：与写进文件夹的 PDF 同一份内容（`currentReport`）；保存前「核验」一栏只写「保存时量」 */
function ReportPreview() {
  // 订阅会改变报告内容的几份状态，内容本身每次现算
  useSubmitStore((s) => s.requirements)
  useSubmitStore((s) => s.done)
  useSubmitSaveStore((s) => s.naming)
  useSubmitSaveStore((s) => s.format)
  useDocumentStore((s) => s.canvases)
  const report = currentReport()
  if (!report) return null
  return (
    <div className="-mx-1 max-h-[min(60vh,560px)] overflow-y-auto rounded-lg bg-canvas px-6 py-6" data-submit-report>
      {/* 块级 + mx-auto（不是 flex 子项）：纸随内容长高，滚动的是外框 */}
      <article className="mx-auto w-full max-w-[600px] bg-paper px-11 py-10 text-paper-ink shadow-page ring-1 ring-paper-ink/10">
        <header className="flex flex-col gap-1 border-b border-paper-ink/15 pb-5">
          <span className="text-xs text-paper-ink-3">{report.kicker}</span>
          <h2 className="font-serif text-xl leading-tight">{report.title}</h2>
          <span className="text-xs text-paper-ink-3">{report.meta}</span>
        </header>
        <table className="mt-5 w-full border-collapse text-xs">
          <thead>
            <tr className="text-left text-paper-ink-3">
              {report.files.head.map((h, i) => (
                <th key={h} className={cn('pb-2 font-normal', i === 2 && 'text-right')}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {report.files.rows.map((row) => (
              <tr key={row[0]} className="border-t border-paper-ink/10">
                <td className="py-1.5 pr-2">{row[0]}</td>
                <td className="py-1.5 pr-2 tabular-nums">{row[1]}</td>
                {/* 保存前还没量：这一格是灰的（不抢文件名与尺寸） */}
                <td className="py-1.5 text-right text-paper-ink-3">{row[2]}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <ol className="mt-7 flex flex-col gap-5">
          {report.items.map((it, i) => (
            <li key={it.id} className="flex flex-col gap-1.5">
              <div className="flex items-baseline gap-2">
                <span className="w-5 shrink-0 text-xs tabular-nums text-paper-ink-3">{i + 1}</span>
                <span className="shrink-0 text-sm">{it.name}</span>
                <span className="min-w-0 truncate text-sm text-paper-ink-2">{it.want}</span>
                <span className="ml-auto shrink-0 pl-2 text-xs text-paper-ink-3">{it.result}</span>
              </div>
              <div className="ml-7 flex flex-col gap-1">
                {it.snapshotSrc ? (
                  <img src={it.snapshotSrc} alt="" className="max-h-44 w-auto max-w-[320px] border border-paper-ink/10 object-contain" />
                ) : it.quote ? (
                  <p className="font-serif text-sm italic leading-relaxed text-paper-ink-2">{it.quote}</p>
                ) : null}
                {it.source && <span className="text-xs text-paper-ink-3">{it.source}</span>}
              </div>
            </li>
          ))}
        </ol>
        <footer className="mt-8 border-t border-paper-ink/15 pt-3 text-xs leading-relaxed text-paper-ink-3">{report.footer}</footer>
      </article>
    </div>
  )
}

// ───────────────────────────── 保存中 / 存好了 ─────────────────────────────

function Saving() {
  const step = useSubmitSaveStore((s) => s.step)
  const current = useSubmitSaveStore((s) => s.current)
  const total = useSubmitSaveStore((s) => s.total)
  const conflict = useSubmitSaveStore((s) => s.conflict)
  const order = ['export', 'measure', 'report'] as const
  const at = order.indexOf(step)
  const steps: TaskStep[] = order.map((id, i) => ({
    id,
    label: id === 'export' ? st('save.step.export', { count: total }) : st(`save.step.${id}`),
    state: i < at ? 'done' : i === at ? (conflict ? 'pending' : 'active') : 'pending',
    meta: id === 'export' && i === at && total > 1 && !conflict ? st('save.of', { n: current, total }) : undefined,
  }))
  // 撞名时只问这一件事；清单等选了再接着走
  if (conflict)
    return (
      <p className="text-sm text-ink-2" data-submit-conflict>
        {st('save.conflict', {
          // 替换会换掉全部撞名的文件：三个以内逐个点名，多了说「等 N 个」，不藏数量
          names:
            conflict.length <= 3
              ? conflict.join(st('figSep'))
              : st('save.namesMore', { names: conflict.slice(0, 2).join(st('figSep')), rest: conflict.length - 2 }),
          count: conflict.length,
        })}
      </p>
    )
  return <TaskChecklist title={st('save.checklistTitle')} steps={steps} bare />
}

function Saved() {
  const files = useSubmitSaveStore((s) => s.files)
  const folder = useSubmitSaveStore((s) => s.folder)
  const reportName = useSubmitSaveStore((s) => s.reportName)
  const canvases = useDocumentStore((s) => s.canvases)
  const activeId = useDocumentStore((s) => s.activeCanvasId)
  const doc = useDocumentStore((s) => s.doc)
  const reqs = useSubmitStore((s) => s.requirements)
  const figures = useSubmitStore((s) => s.canvases)
  const figNo = new Map(figures.map((c, i) => [c.id, i + 1]))
  // 保存后才量得出、又没过的几项（文件大小、字体嵌入、没转成 CMYK）：各占一行
  const notMet = reqs.filter((r) => (r.file_size || r.check === 'font_embedding' || r.saved_color) && isOutOfLimit(r))
  const written = files.filter((f) => f.status === 'done')
  const failed = files.filter((f) => f.status !== 'done')
  return (
    <div className="flex flex-col items-center gap-5 py-2" data-submit-saved>
      <div className="flex items-end gap-3">
        {written.slice(0, 6).map((f, i) => {
          const c = canvases.find((x) => x.id === f.canvasId)
          if (!c) return null
          const live = submitView<FigureDocument | CanvasData>(c.id === activeId ? doc : c)
          return (
            <span
              key={f.canvasId}
              className={cn(
                'flex h-20 w-[104px] items-center justify-center rounded-lg border border-border bg-surface p-1.5',
                i % 2 ? 'translate-y-1' : '-translate-y-0.5',
              )}
            >
              <CanvasThumb page={live.page} objects={live.objects} editedPanel={archivedPanelOf} className="max-h-full max-w-full" />
            </span>
          )
        })}
      </div>
      <div className="flex max-w-full flex-col items-center gap-1">
        <p className="flex max-w-full items-center gap-1.5 text-sm text-ink-3" title={folder ?? undefined}>
          <Folder size={ICON_SIZE.sm} className="shrink-0" aria-hidden />
          {folder ? <MiddleEllipsis text={folder} kind="path" title={false} className="min-w-0" /> : null}
        </p>
        {failed.length > 0 && <p className="text-xs text-ink-3">{st('save.someFailed', { count: failed.length })}</p>}
        {notMet.map((r) => (
          <p key={r.id} className="text-xs text-ink-3" data-submit-not-met={r.check ?? 'color_mode'}>
            {/* 「字体未嵌入」自己说得清是哪一项，不再前缀「字体嵌入」 */}
            {[r.file_size ? rowName(r) : null, rowResult(r, undefined, figNo)].filter(Boolean).join(' · ')}
          </p>
        ))}
      </div>
      <ul className="grid w-full max-w-md grid-cols-2 gap-x-6 gap-y-1 border-t border-border pt-4">
        {written.map((f) => (
          <li key={f.canvasId} className="flex min-w-0 items-center gap-2 text-sm text-ink-2">
            <File size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />
            <MiddleEllipsis text={f.name} className="flex-1" />
          </li>
        ))}
        <li className="col-span-2 mt-2 flex min-w-0 items-center gap-2 border-t border-border pt-3 text-sm text-ink">
          <BookOpen size={ICON_SIZE.sm} className="shrink-0 text-ink-2" aria-hidden />
          <span className="truncate">{reportName ?? st('save.reportFailed')}</span>
        </li>
      </ul>
    </div>
  )
}

/** 选投稿文件夹：桌面版系统对话框；浏览器 / 远程引擎用目录浏览器 */
function useFolderPicker() {
  const [browsing, setBrowsing] = useState(false)
  const last = useSubmitSaveStore((s) => s.folder)
  const pick = async () => {
    if ((await chooseFolderAndSave()) === 'browse') setBrowsing(true)
  }
  const dialog = browsing ? (
    <DirBrowser
      mode="open"
      title={st('save.pickTitle')}
      initialPath={last ?? undefined}
      onClose={() => setBrowsing(false)}
      onPick={(dir) => {
        setBrowsing(false)
        void saveSubmission(dir)
      }}
    />
  ) : null
  return { pick, dialog }
}

// ───────────────────────────── 对话框 ─────────────────────────────

export function SubmitDialog() {
  useTranslation('dialogs')
  const open = useSubmitStore((s) => s.open)
  const phase = useSubmitStore((s) => s.phase)
  const journal = useSubmitStore((s) => s.journal)
  const busy = useSubmitStore((s) => s.busy)
  const failure = useSubmitStore((s) => s.failure)
  const canvases = useSubmitStore((s) => s.canvases)
  const reqs = useSubmitStore((s) => s.requirements)
  const count = useDocumentStore((s) => s.canvases.length)
  const view = useSubmitSaveStore((s) => (phase === 'result' ? s.view : null))
  const conflict = useSubmitSaveStore((s) => s.conflict)
  const saveFailure = useSubmitSaveStore((s) => s.failure)
  const folder = useSubmitSaveStore((s) => s.folder)
  const reportName = useSubmitSaveStore((s) => s.reportName)
  const files = useSubmitSaveStore((s) => s.files)
  const { pick, dialog: folderDialog } = useFolderPicker()

  const pendingFigs = canvases
    .map((c, i) => ({ c, n: i + 1 }))
    .filter(({ c }) => !c.skipped && columnChoices(reqs, c.id).some((ch) => ch.judged))
  const skippedFigs = canvases.map((c, i) => ({ c, n: i + 1 })).filter(({ c }) => c.skipped)
  const nothingJudged = phase === 'result' && !reqs.some((r) => isJudged(r) || isOutOfLimit(r) || r.needs_conversion || r.will_convert)
  const join = (xs: { n: number }[]) => xs.map((x) => x.n).join(st('figSep'))
  const savable = phase === 'result' && !busy && pendingFigs.length === 0 && canvases.some((c) => !c.skipped)

  const title =
    view === 'report'
      ? st('report.kicker')
      : view === 'saving'
        ? conflict
          ? st('save.conflictTitle')
          : st('save.title')
        : view === 'saved'
          ? st('save.doneTitle')
          : phase === 'result' && journal
            ? pendingFigs.length
              ? st('titlePending')
              : skippedFigs.length
                ? st('titlePartial', { count: canvases.length - skippedFigs.length })
                : nothingJudged
                  ? st('titleThin')
                  : st('titleDone', { journal: journal.label })
            : st('title')
  const description =
    view === 'saving'
      ? undefined
      : view === 'saved'
        ? files.some((f) => f.status !== 'done')
          ? st('save.doneDescPartial')
          : st('save.doneDesc')
        : view === 'report'
          ? undefined
          : saveFailure
            ? st(`save.failure.${saveFailure}`, { pro: PRO_NAME })
            : failure
              ? st(`failure.${failure}`, { pro: PRO_NAME })
              : phase === 'result'
                ? pendingFigs.length
                  ? st('descPending', { figs: join(pendingFigs) })
                  : skippedFigs.length
                    ? st('descSkipped', { figs: join(skippedFigs) })
                    : nothingJudged
                      ? st('descThin')
                      : st('descDone')
                : undefined

  const steps: TaskStep[] = [
    { id: 'check', label: journal ? st('step.check', { journal: journal.label }) : st('step.checkPlain'), state: 'active' },
    { id: 'fix', label: st('step.fix'), state: 'pending' },
  ]

  const saveButton = (
    <Tip label={pendingFigs.length ? st('save.pendingTip', { n: pendingFigs[0].n }) : st('save.tip')} side="top" tone="light">
      <span className="inline-flex">
        <Button
          variant={pendingFigs.length ? 'secondary' : 'primary'}
          size="lg"
          disabled={!savable}
          onClick={() => void pick()}
          data-submit-save
        >
          <FolderOpen size={ICON_SIZE.sm} />
          {st('save.button')}
        </Button>
      </span>
    </Tip>
  )

  const footer =
    phase === 'setup'
      ? {
          secondary: (
            <Button variant="secondary" size="lg" onClick={() => closeSubmitDialog()}>
              {st('cancel')}
            </Button>
          ),
          primary: (
            <Button variant="primary" size="lg" disabled={!journal || busy} onClick={() => void runSubmitCheck()} data-submit-start>
              {st('start')}
            </Button>
          ),
        }
      : phase === 'running'
        ? {
            secondary: (
              <Button variant="secondary" size="lg" onClick={stopSubmitCheck}>
                {st('stop')}
              </Button>
            ),
            primary: (
              <Button variant="primary" size="lg" disabled>
                {st('running')}
              </Button>
            ),
          }
        : view === 'report'
          ? {
              start: (
                <Button variant="ghost" size="lg" onClick={() => showSubmitReport(false)} data-submit-back>
                  <ArrowLeft size={ICON_SIZE.sm} />
                  {st('back')}
                </Button>
              ),
              primary: saveButton,
            }
          : view === 'saving'
            ? conflict
              ? {
                  // 换文件夹是没有后果的那一条，放在主按钮；替换会盖掉已有文件，退到次按钮
                  secondary: (
                    <Button variant="secondary" size="lg" onClick={() => void replaceAndSave()} data-submit-replace>
                      {st('save.replace')}
                    </Button>
                  ),
                  primary: (
                    <Button variant="primary" size="lg" onClick={() => { stopSaving(); void pick() }} data-submit-other-folder>
                      {st('save.otherFolder')}
                    </Button>
                  ),
                }
              : {
                  secondary: (
                    <Button variant="secondary" size="lg" onClick={stopSaving}>
                      {st('stop')}
                    </Button>
                  ),
                  primary: (
                    <Button variant="primary" size="lg" disabled>
                      {st('save.running')}
                    </Button>
                  ),
                }
            : view === 'saved'
              ? {
                  ...(canRevealInFileManager() && folder
                    ? {
                        secondary: (
                          <Button
                            variant="secondary"
                            size="lg"
                            onClick={() => void revealExportedFile(folder, reportName ?? files.find((f) => f.status === 'done')?.name ?? '')}
                          >
                            {st(`save.reveal.${fileManagerKind()}`)}
                          </Button>
                        ),
                      }
                    : {}),
                  primary: (
                    <Button variant="primary" size="lg" onClick={() => closeSubmitDialog({ toParent: false })} data-submit-done>
                      {st('done')}
                    </Button>
                  ),
                }
              : {
                  start: (
                    <span className="flex items-center gap-1">
                      <Button variant="ghost" size="lg" disabled={busy} onClick={() => showSubmitReport(true)} data-submit-report-open>
                        <BookOpen size={ICON_SIZE.sm} />
                        {st('report.open')}
                      </Button>
                      <Button variant="ghost" size="lg" disabled={busy} onClick={() => setSubmitJournal(journal)} data-submit-again>
                        {st('again')}
                      </Button>
                    </span>
                  ),
                  secondary: (
                    <Button variant="secondary" size="lg" disabled={busy} onClick={() => closeSubmitDialog()} data-submit-close>
                      {st('close')}
                    </Button>
                  ),
                  primary: saveButton,
                }

  const saving = view === 'saving' && !conflict
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (v) return
        // 撞名问的时候关掉 = 不存了（回结果页再关）；真在写的时候不让关
        if (view === 'saving' && conflict) stopSaving()
        if (view !== 'saving') closeSubmitDialog()
      }}
      anchor="submission-check"
      title={title}
      description={description}
      width={720}
      busy={phase === 'running' || saving}
      footer={footer}
      edge={<EdgeProgress phase={phase === 'running' || saving ? 'mid' : 'off'} label={saving ? st('save.running') : st('running')} />}
    >
      {phase !== 'result' && (
        <div className="flex flex-col gap-5">
          <Setup running={phase === 'running'} />
          {phase === 'running' && journal && (
            <div className="pl-[68px]">
              <TaskChecklist title={st('checklistTitle', { journal: journal.label, count })} steps={steps} bare />
            </div>
          )}
        </div>
      )}
      {phase === 'result' && journal && view === null && <Result />}
      {phase === 'result' && view === 'report' && <ReportPreview />}
      {phase === 'result' && view === 'saving' && <Saving />}
      {phase === 'result' && view === 'saved' && <Saved />}
      {folderDialog}
    </Dialog>
  )
}
