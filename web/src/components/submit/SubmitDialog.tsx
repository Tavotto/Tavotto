/**
 * 「投稿核对」对话框（ADR 0216 §二，高级功能 `submission-pack`）：一个对话框换正文——
 * 起步（期刊 + 各画布编号）→ 核对中（清单 + 外框描边）→ 结果（左列各张图，右列逐条要求：判过的在上，「需要你确认」在下，
 * 每条能改的一颗按钮）。一块画布 = 一张 Figure，按画布顺序编号。
 *
 * 导出到投稿文件夹、量一遍导出的文件、核对报告是下一期（§八.3 的后半），这一版的结果页只有「完成」。
 * 计算与落地都在 `store/submissionCheckActions`；这里只画。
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
import { ICON_SIZE } from '@/components/ui/Icon'
import { Check, ChevronRight, CircleCheck, CircleDashed, CircleQuestionMark, Minus } from '@/components/ui/icons'
import { CanvasThumb } from '@/components/CanvasThumb'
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
import {
  ackRequirements,
  closeSubmitDialog,
  columnChoices,
  fixTarget,
  layoutCanvasToWidth,
  layoutChoices,
  isJudged,
  openConfirm,
  runSubmitCheck,
  setSubmitJournal,
  stopSubmitCheck,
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
  return <span className="w-14 shrink-0 pt-1 text-sm text-ink-3">{children}</span>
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
          <span className="text-xs text-ink-3">{journal ? st('journalHintPicked', { journal: journal.label }) : st('journalHint')}</span>
        </div>
      </div>
      <div className="flex items-start gap-3">
        <FieldLabel>{st('field.figures')}</FieldLabel>
        <ol
          className={cn(
            'grid min-w-0 flex-1 grid-cols-4 gap-3 transition-opacity duration-base',
            !journal && 'opacity-50',
          )}
        >
          {canvases.map((c, i) => {
            const live = c.id === activeId ? { page: doc.page, objects: doc.objects } : c
            return (
              <li key={c.id} className="flex min-w-0 flex-col gap-1.5" data-submit-figure={c.id}>
                <div className="relative">
                  <CanvasThumb page={live.page} objects={live.objects} className={cn('aspect-[4/3] h-auto w-full', running && 'opacity-60')} />
                </div>
                <div className="flex min-w-0 items-baseline gap-1.5 px-0.5">
                  <span className="text-sm font-semibold text-ink">{st('figure', { n: i + 1 })}</span>
                  <span className="min-w-0 truncate text-xs text-ink-3">{c.name}</span>
                </div>
              </li>
            )
          })}
        </ol>
      </div>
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
  const canvas = isActive ? doc : snap
  if (!canvas) return null
  const choices = c.skipped ? [] : columnChoices(reqs, c.id)
  const w = canvas.page.w
  const panels = canvas.objects.filter((o) => o.type === 'panel' && !o.hidden).length
  // 几张图拼在一块画布上、宽度不是任何一档：按钮交给一键排版排到那一档
  const layouts = c.skipped || choices.length ? [] : layoutChoices(reqs, w, panels)
  const changed = Math.abs(w - c.fromW) > 0.05
  const line = c.skipped
    ? st(`skipped.${c.skipped}`)
    : choices.length
      ? st('fig.chooseColumn', { w: fmt(w) })
      : layouts.length
        ? st('fig.layoutHint', { w: fmt(w), count: panels })
      : changed
        ? st('fig.widthChanged', { from: fmt(c.fromW), to: fmt(w) })
        : st('fig.width', { w: fmt(w) })
  return (
    <li className="flex flex-col gap-2 rounded-lg px-2 py-2" data-submit-result-figure={c.id}>
      <div className="flex items-center gap-3">
        <CanvasThumb page={canvas.page} objects={canvas.objects} className={cn('h-12 w-16 shrink-0', c.skipped && 'opacity-40 grayscale')} />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex min-w-0 items-baseline gap-1.5">
            <span className="shrink-0 text-sm font-semibold text-ink">{st('figure', { n })}</span>
            <span className="min-w-0 truncate text-xs text-ink-3">{c.name}</span>
          </div>
          <span className="truncate text-xs tabular-nums text-ink-3">{line}</span>
        </div>
        {!c.skipped && !choices.length && !layouts.length && (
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
  const strength = rowStrength(r)
  return (
    <li className="flex items-start gap-3 py-2.5" data-submit-req={r.id}>
      <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center">
        <StateMark r={r} done={done} />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex items-baseline gap-2">
          <span className="shrink-0 whitespace-nowrap text-sm font-medium text-ink">{rowName(r)}</span>
          <span className="min-w-0 truncate text-sm text-ink-2">{rowWant(r, entry)}</span>
          {strength && <span className="shrink-0 text-xs text-ink-3">{strength}</span>}
        </div>
        {(() => {
          // 「对着原文看一眼」逐行重复没信息量：没判过、没处理、也没有逐图说法时不写这一行
          const line = rowResult(r, done, figNo)
          return !done && r.state === 'confirm' && line === rowResult(r, undefined) && !target ? null : (
            <span className="text-xs text-ink-3">{line}</span>
          )
        })()}
      </div>
      {target && (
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
      )}
      <SourceButton journal={journal.label} journalId={journal.id} entries={[entry]} name={rowName(r)} compact />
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

  const pendingFigs = canvases
    .map((c, i) => ({ c, n: i + 1 }))
    .filter(({ c }) => !c.skipped && columnChoices(reqs, c.id).some((ch) => ch.judged))
  const skippedFigs = canvases.map((c, i) => ({ c, n: i + 1 })).filter(({ c }) => c.skipped)
  const nothingJudged = phase === 'result' && !reqs.some(isJudged)
  const join = (xs: { n: number }[]) => xs.map((x) => x.n).join(st('figSep'))

  const title =
    phase === 'result' && journal
      ? pendingFigs.length
        ? st('titlePending')
        : skippedFigs.length
          ? st('titlePartial', { count: canvases.length - skippedFigs.length })
          : nothingJudged
            ? st('titleThin')
            : st('titleDone', { journal: journal.label })
      : st('title')
  const description =
    failure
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

  const footer =
    phase === 'setup'
      ? {
          secondary: (
            <Button variant="secondary" size="lg" onClick={closeSubmitDialog}>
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
        : {
            start: (
              <Button variant="ghost" size="lg" disabled={busy} onClick={() => setSubmitJournal(journal)}>
                {st('again')}
              </Button>
            ),
            primary: (
              <Button variant={pendingFigs.length ? 'secondary' : 'primary'} size="lg" disabled={busy} onClick={closeSubmitDialog} data-submit-done>
                {st('done')}
              </Button>
            ),
          }

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) closeSubmitDialog()
      }}
      anchor="submission-check"
      title={title}
      description={description}
      width={720}
      busy={phase === 'running'}
      footer={footer}
      edge={<EdgeProgress phase={phase === 'running' ? 'mid' : 'off'} label={st('running')} />}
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
      {phase === 'result' && journal && <Result />}
    </Dialog>
  )
}
