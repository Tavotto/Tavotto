import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Markdown } from '@/components/ai/Markdown'
import { Button } from '@/components/ui/Button'
import { AskForm } from '@/components/changePlan/AnswerBlocks'
import { ICON_SIZE } from '@/components/ui/Icon'
import { ArrowUp, CircleAlert, CircleQuestionMark, CircleX, Square } from '@/components/ui/icons'
import { fitTextAreaHeight } from '@/components/ui/Input'
import { scrollFadeStyle, useScrollFade } from '@/components/ui/scrollFade'
import { TaskChecklist, type TaskStep } from '@/components/ui/TaskChecklist'
import { useFormatMessage } from '@/i18n/react'
import type { AiPrepareStepCode, AiPrepareTranscriptItem } from '@/lib/api'
import { cn } from '@/lib/utils'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { PREPARE_REASON_KNOWN, prepareKey, usePrepareStore, type PrepareSess } from '@/store/dataPrepareStore'
import { usePrepareNoticeStore } from '@/store/prepareNoticeStore'
import { DataFeedbackLink } from './DataFeedbackLink'
import { PrivacyNote } from './PrivacyNote'
import { requestConnectAi } from '@/store/connectAiStore'
import { usePrepareAvailable } from './usePrepareAvailable'

/** 行内「重新开始」：与大文件读取行的「取消」同一副（无框，悬停才有底） */
const INLINE = 'h-6 shrink-0 rounded-full px-2.5 text-xs text-ink-3 outline-none hover:bg-surface-hover hover:text-ink focus-visible:focus-ring'
/** 输入框最多长到几行，再多在框内滚动 */
const INPUT_MAX_ROWS = 5
const STEP_ORDER: AiPrepareStepCode[] = ['reading', 'writing', 'running', 'checking']

type Outcome = { kind: 'running' | 'ok' | 'asked' | 'cancelled' } | { kind: 'failed'; reason: string; connection?: string }
type StepItem = Extract<AiPrepareTranscriptItem, { kind: 'step' }>
type AiItem = Extract<AiPrepareTranscriptItem, { kind: 'ai' }>
interface Round {
  n: number
  user: { text: string; isDefault: boolean } | null
  steps: StepItem[]
  ai: AiItem[]
  outcome: Outcome
}

/** 这一轮怎么收的：最新一轮认轮询给的事实（对话记录里的 `end` 比状态翻转晚一拍），旧的几轮认对话记录里的 `end` */
function outcomeOf(end: Extract<AiPrepareTranscriptItem, { kind: 'end' }> | undefined, latest: boolean, sess: PrepareSess): Outcome {
  if (latest) {
    if (sess.state === 'running') return { kind: 'running' }
    if (sess.state === 'asking') return { kind: 'asked' }
    if (sess.state === 'cancelled') return { kind: 'cancelled' }
    if (sess.state === 'failed') return sess.reason === 'cancelled' ? { kind: 'cancelled' } : { kind: 'failed', reason: sess.reason, connection: end?.connection }
    if (sess.question) return { kind: 'asked' }
    const lr = sess.lastRound
    if (lr && !lr.ok) return lr.reason === 'asked' ? { kind: 'asked' } : lr.reason === 'cancelled' ? { kind: 'cancelled' } : { kind: 'failed', reason: lr.reason, connection: end?.connection }
    return { kind: 'ok' }
  }
  if (end && !end.ok) return end.reason === 'asked' ? { kind: 'asked' } : end.reason === 'cancelled' ? { kind: 'cancelled' } : { kind: 'failed', reason: end.reason, connection: end.connection }
  return { kind: 'ok' }
}

/** 对话记录按轮分组；最新一轮即使记录还没取回来也有一个位置（在途的那一句先画成气泡） */
function roundsOf(sess: PrepareSess): Round[] {
  const by = new Map<number, { user?: Extract<AiPrepareTranscriptItem, { kind: 'user' }>; steps: StepItem[]; ai: AiItem[]; end?: Extract<AiPrepareTranscriptItem, { kind: 'end' }> }>()
  const slot = (n: number) => {
    let r = by.get(n)
    if (!r) by.set(n, (r = { steps: [], ai: [] }))
    return r
  }
  for (const it of sess.items) {
    const r = slot(it.round)
    if (it.kind === 'user') r.user = it
    else if (it.kind === 'step') r.steps.push(it)
    else if (it.kind === 'ai') r.ai.push(it)
    else r.end = it
  }
  slot(sess.round)
  const nums = [...by.keys()].sort((a, b) => a - b)
  return nums.map((n) => {
    const r = by.get(n)!
    const latest = n === sess.round
    const user = r.user ? { text: r.user.text, isDefault: r.user.default } : latest && sess.state === 'running' && sess.pending != null ? { text: sess.pending, isDefault: sess.pending === '' } : null
    return { n, user, steps: r.steps, ai: r.ai, outcome: outcomeOf(r.end, latest, sess) }
  })
}

/** 四步清单的状态：只往前走（进行中的那一步由轮询的 `phase` 定，已出现过的步骤算做完），收场的好轮次全部做完 */
function stepsOf(round: Round, phase: PrepareSess['phase'], label: (c: AiPrepareStepCode) => string): TaskStep[] {
  const seen = new Set(round.steps.map((s) => s.code))
  const reachedSeen = Math.max(-1, ...STEP_ORDER.map((c, i) => (seen.has(c) ? i : -1)))
  const live = round.outcome.kind === 'running'
  const phaseIdx = phase ? STEP_ORDER.indexOf(phase as AiPrepareStepCode) : -1
  const reached = Math.max(reachedSeen, phaseIdx, live ? 0 : -1)
  return STEP_ORDER.map((c, i) => ({
    id: c,
    label: label(c),
    state: round.outcome.kind === 'ok' ? 'done' : live ? (i < reached ? 'done' : i === reached ? 'active' : 'pending') : seen.has(c) ? 'done' : 'pending',
  }))
}

/** 没做成 / 在等回复 / 已停下的那一轮：标题行左边的静态小图标（灰色，不转、不用红） */
function RoundMark({ kind }: { kind: 'asked' | 'cancelled' | 'failed' | 'running' | 'ok' }) {
  const I = kind === 'asked' ? CircleQuestionMark : kind === 'cancelled' ? CircleX : CircleAlert
  return <I size={ICON_SIZE.sm} className="text-ink-3" />
}

/**
 * 数据页右栏的「让 AI 整理数据」：一段真的对话（ADR 0215 修订 2026-12-01），夹在文件名与列角色之间。
 *  - 记录（按轮）：用户的话（靠右气泡，同改图助手）→ 这一轮的四步清单（`TaskChecklist`，一开始列全、高度不变；过去的轮收成一行）→ AI 说的话（靠左，Markdown）
 *    → 没做成的一行灰字；AI 提问时输入框自动聚焦、占位换成「回复 AI…」。
 *  - 输入框在记录底部：多行自增高（最多 5 行）+ 发送 / 停止；Enter 发送、Shift+Enter 换行（输入法组字中的 Enter 不算）。
 *  - 整理好：自动用整理好的表出备选（`dataFigureStore.applyPrepared`）；之后接着说 = 同一个会话的下一轮。
 *  - 没连 AI / 两道开关没开：整块不出现（判据见 `hasPrepareConnection` 与探测）。
 * 对话文字只在内存里的 store；隐私说明（`PrivacyNote`）在输入框下面。
 */
export function PrepareThread() {
  const { t } = useTranslation('ai')
  const fm = useFormatMessage()
  const selected = useDataFigureStore((s) => s.selected)
  const group = useDataFigureStore((s) => s.group)
  const drawing = useDataFigureStore((s) => s.drawingId != null)
  const preparedKey = useDataFigureStore((s) => s.preparedKey)
  const path = selected?.path ?? ''
  const key = prepareKey(path)
  const sess = usePrepareStore((s) => (selected ? s.sessions[key] : undefined))
  const refused = usePrepareStore((s) => (selected ? s.errors[key] : undefined))
  const [text, setText] = useState('')
  const [choosing, setChoosing] = useState(false)
  const choosingRef = useRef(false)
  const pathRef = useRef('')
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const logRef = useRef<HTMLDivElement>(null)
  const { fade } = useScrollFade(logRef, 'y')
  useEffect(() => {
    pathRef.current = path
    setText('')
  }, [path])
  const ready = sess?.state === 'ready'
  // 回到一份已经整理好的文件 / 读原文件把整理好的表挤掉了：补出备选（出图中等它结束）
  useEffect(() => {
    if (ready && sess && !group) useDataFigureStore.getState().applyPrepared(sess.sid, sess.round)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, sess?.sid, sess?.round, preparedKey, group, drawing, path])
  // 对话记录落后于服务器（上次没取到）：界面一出现就补一次
  const behind = sess != null && sess.serverRev > sess.rev
  useEffect(() => {
    if (behind && path) void usePrepareStore.getState().refreshTranscript(path)
  }, [behind, path, sess?.sid])
  // AI 在等回复：输入框自动聚焦（不靠颜色 / 提示块，用户一眼看到光标在闪）
  const waiting = sess?.question === true && sess.state !== 'running'
  useEffect(() => {
    if (waiting) inputRef.current?.focus({ preventScroll: true })
  }, [waiting, sess?.sid, sess?.round])
  // 进行中：焦点让给停止键（输入框此刻不能发新话）
  const formRef = useRef<HTMLFormElement>(null)
  useEffect(() => {
    if (sess?.state === 'running') formRef.current?.querySelector<HTMLButtonElement>('[data-prepare-send]')?.focus({ preventScroll: true })
  }, [sess?.state, sess?.sid, sess?.round])
  // 输入框自增高
  useLayoutEffect(() => {
    if (inputRef.current) fitTextAreaHeight(inputRef.current, INPUT_MAX_ROWS)
  }, [text])
  // 记录区有上限、内部滚动，新内容进来贴底（下面的列角色不被一路推下去）
  const tail = sess ? `${sess.items.length}|${sess.state}|${sess.round}|${sess.pending ?? ''}` : ''
  useLayoutEffect(() => {
    const el = logRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [tail])

  const available = usePrepareAvailable()
  // 子开关「让 AI 整理数据」开着（后端给的 `prepare`）：没有可用连接时输入框也显示，发送改为打开「连接 AI」
  const switchOn = useDataFigureStore((s) => s.understandingChoice?.prepare === true)
  const running = sess?.state === 'running'
  if (!selected || group || !(available || sess || switchOn)) return null
  // 顶部渐隐拉高到 24px，最上面 6px 完全透明（过渡到面板底色），不留半截字贴在标题下沿
  // 顶 / 底渐隐用共享的 scrollFadeStyle（24px），不另写一份 mask
  const fadeStyle = scrollFadeStyle(fade, 'y', 24)

  // 登录失败且知道是哪一个连接：写明名字与怎么处理；其余（内置 AI、取不到名字）用通用那一句
  const reasonText = (r: string, connection?: string) =>
    r === 'auth' && connection ? t('dataFigureV2.prepare.authNamed', { name: connection }) : (PREPARE_REASON_KNOWN.includes(r) ? t(`dataFigureV2.prepare.reason.${r}`) : '')
  const budgetOut = refused?.code === 'prepare_budget_exhausted'
  const cancelling = sess?.phase === 'cancelling'
  const rounds = sess ? roundsOf(sess) : []
  const lastRound = rounds[rounds.length - 1]
  const retry = !waiting && lastRound != null && (lastRound.outcome.kind === 'failed' || lastRound.outcome.kind === 'cancelled')
  const started = sess != null && sess.state !== 'adopted'
  const choiceOptions = waiting && lastRound?.outcome.kind === 'asked' ? lastRound.ai.filter((m) => m.role === 'question').at(-1)?.options : undefined
  const placeholder = running ? t('dataFigureV2.prepare.placeholderBusy') : !started ? t('dataFigureV2.prepare.placeholder') : waiting ? t(choiceOptions?.length ? 'dataFigureV2.prepare.placeholderChoose' : 'dataFigureV2.prepare.placeholderReply') : retry ? t('dataFigureV2.prepare.placeholderRetry') : t('dataFigureV2.prepare.placeholderMore')
  // 还没说过：空着也能发（= 默认要求）；其余状态空着不能发
  const canSend = !running && !drawing && !budgetOut && (!started || retry || text.trim() !== '')

  const send = async () => {
    if (!canSend) return
    // 没有可用连接：什么都不外发，打开「连接 AI」；输入框里的字保留，连上后可直接再发
    if (!available) {
      requestConnectAi()
      return
    }
    const sentPath = path
    const sent = text
    useDataFigureStore.getState().noteUserText(sentPath, sent)
    const ok = await usePrepareStore.getState().submit(sentPath, sent)
    if (ok) usePrepareNoticeStore.getState().markSeen() // 发出过一次整理要求：隐私说明以后默认折叠
    // 请求在途时输入框可能又被改过、或已经切到别的文件：只在当前文件仍是发出去的那份、输入框仍是发出去的那段时才清空
    if (ok && pathRef.current === sentPath) setText((cur) => (cur === sent ? '' : cur))
  }
  // 点一个选项 = 把这句话原样作为回复（与发送钮同一条路径、同样的禁用条件）；发送期间不接第二次点击
  const choose = async (option: string) => {
    if (choosingRef.current || !available || running || drawing || budgetOut) return
    choosingRef.current = true
    setChoosing(true)
    try {
      await usePrepareStore.getState().submit(path, option)
    } finally {
      choosingRef.current = false
      setChoosing(false)
    }
  }
  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (running) void usePrepareStore.getState().cancel(path)
    else void send()
  }

  let okSoFar = false
  const blocks = rounds.map((r) => {
    const latest = r === lastRound
    const kind = r.outcome.kind
    const title =
      kind === 'running'
        ? sess?.phase === 'cancelling'
          ? t('dataFigureV2.prepare.phase.cancelling')
          : t(r.n > 1 && (sess?.phase == null || sess.phase === 'reading') ? 'dataFigureV2.prepare.phase.readingMore' : `dataFigureV2.prepare.phase.${sess?.phase && STEP_ORDER.includes(sess.phase as AiPrepareStepCode) ? sess.phase : 'reading'}`)
        : kind === 'ok'
          ? t('dataFigureV2.prepare.ready')
          : kind === 'asked'
            ? t('dataFigureV2.prepare.asked')
            : kind === 'cancelled'
              ? t('dataFigureV2.prepare.stopped')
              : t('dataFigureV2.prepare.failedTitle')
    let line = ''
    if (r.outcome.kind === 'failed') {
      const why = reasonText(r.outcome.reason, r.outcome.connection)
      // 前面有做成的一轮（或会话此刻还是「整理好」）= 手里还是上一张表
      const kept = okSoFar || (latest && sess?.state === 'ready')
      // 标题已经写了「没整理成」：这一行只说原因（原因不在闭集里就不说）；手里还是上一张表时加上这半句
      line = kept ? (why ? t('dataFigureV2.prepare.keptOld', { reason: why }) : t('dataFigureV2.prepare.keptOldPlain')) : why ? t('dataFigureV2.prepare.failed', { reason: why }) : ''
    }
    if (kind === 'ok') okSoFar = true
    return (
      <section key={r.n} data-prepare-round={r.n} data-prepare-outcome={kind} className="flex flex-col gap-2">
        {r.user &&
          (r.user.isDefault ? (
            <p data-prepare-user="default" className="self-end px-3.5 text-base leading-5 text-ink-3">
              {t('dataFigureV2.prepare.defaultSaid')}
            </p>
          ) : (
            <div data-prepare-user className="flex flex-col items-end">
              <div className="flex max-w-[85%] flex-col items-end rounded-lg bg-surface-hover px-3.5 py-[9px]">
                <p className="type-reading self-stretch leading-5 whitespace-pre-wrap break-words select-text">{r.user.text}</p>
              </div>
            </div>
          ))}
        <TaskChecklist
          data-prepare-checklist
          title={title}
          steps={stepsOf(r, sess?.phase ?? null, (c) => t(`dataFigureV2.prepare.step.${c}`))}
          busyIcon={kind === 'running' ? undefined : kind === 'ok' ? null : <RoundMark kind={kind} />}
          collapsed={kind !== 'running'}
          titleAside={latest && sess && (sess.state === 'failed' || sess.state === 'cancelled') && (kind === 'failed' || kind === 'cancelled') ? <DataFeedbackLink context={{ prepared: sess.sid }} flush /> : undefined}
        />
        {/* 进行中只显示最新一句途中的话（次级灰）；一轮结束后途中的话不再留，只剩总结 / 提问（主文字色，提问加粗一档） */}
        {(kind === 'running' ? r.ai.filter((m) => m.role === 'note').slice(-1) : r.ai.filter((m) => m.role !== 'note')).map((m, i) => (
          <div
            key={i}
            data-prepare-ai={m.role}
            className={cn('select-text px-3.5 [&_p]:leading-5', m.role === 'note' && 'type-reading leading-5 text-ink-2', m.role === 'question' && 'font-medium')}
          >
            {m.role === 'note' ? <p className="whitespace-pre-wrap break-words">{m.text}</p> : <Markdown text={m.text} />}
          </div>
        ))}
        {latest && kind === 'asked' && sess?.question && r.ai.filter((m) => m.role === 'question').at(-1)?.fields?.length ? (
          <div data-prepare-ask className="px-3.5 pb-1 pt-1">
            <AskForm
              key={`${sess.sid}:${r.n}`}
              fields={r.ai.filter((m) => m.role === 'question').at(-1)!.fields!}
              say=""
              onSay={choosing || !available || drawing || budgetOut ? undefined : (t) => void choose(t)}
            />
          </div>
        ) : null}
        {latest && kind === 'asked' && sess?.question && r.ai.filter((m) => m.role === 'question').at(-1)?.options?.length ? (
          <div data-prepare-choices role="group" aria-label={t('dataFigureV2.prepare.choicesLabel')} className="flex flex-wrap gap-2 px-3.5">
            {r.ai.filter((m) => m.role === 'question').at(-1)!.options!.map((o) => (
              <button
                key={o}
                type="button"
                data-prepare-choice
                disabled={choosing || !available || drawing || budgetOut}
                onClick={() => void choose(o)}
                className="min-h-7 max-w-full rounded-full border border-border bg-surface px-3 py-[3px] text-left text-base leading-5 text-ink outline-none transition-colors duration-fast hover:bg-surface-hover active:bg-surface-active focus-visible:focus-ring disabled:opacity-40 disabled:hover:bg-surface"
              >
                <span className="line-clamp-2 break-words">{o}</span>
              </button>
            ))}
          </div>
        ) : null}
        {line && (
          <p data-prepare-line className="type-reading px-3.5 leading-5 text-ink-2">
            {line}
          </p>
        )}
      </section>
    )
  })

  return (
    <div data-data-prepare data-prepare-state={running ? 'running' : (sess?.state ?? 'idle')} className="mb-5 flex flex-col gap-1">
      {blocks.length > 0 && (
        <div ref={logRef} data-prepare-thread role="log" aria-label={t('dataFigureV2.prepare.threadLabel')} style={fadeStyle} className={cn('flex max-h-[min(24rem,50vh)] flex-col gap-5 overflow-y-auto', waiting ? 'mb-2' : 'mb-3')}>
          {blocks}
        </div>
      )}
      <form
        ref={formRef}
        onSubmit={onSubmit}
        data-prepare-form
        className="relative flex items-end gap-2 rounded-lg border border-border/60 bg-surface pl-[13px] pr-1.5 text-ink transition-[border-color] duration-fast focus-within:border-border-strong"
      >
        <textarea
          ref={inputRef}
          data-prepare-input
          rows={1}
          value={text}
          maxLength={2000}
          disabled={running || drawing || budgetOut}
          placeholder={placeholder}
          aria-label={placeholder}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            e.stopPropagation() // 打字不触发全局快捷键
            // 输入法组字中的 Enter 是选词，不是发送
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void send()
            }
          }}
          className="block min-h-[38px] w-full min-w-0 resize-none bg-transparent py-[9px] text-base leading-5 text-ink outline-none placeholder:text-ink-3 disabled:opacity-40"
        />
        <Button
          type="submit"
          variant="primary"
          size="icon-sm"
          data-prepare-send={running ? 'stop' : 'send'}
          className="mb-1.5 h-[26px] w-[26px] shrink-0"
          title={running ? t('dataFigureV2.prepare.cancelTip') : undefined}
          disabled={running ? cancelling : !canSend}
          aria-label={running ? t('dataFigureV2.prepare.stop') : t('dataFigureV2.prepare.send')}
        >
          {running ? <Square size={ICON_SIZE.sm} className="fill-current" /> : <ArrowUp size={ICON_SIZE.sm} />}
        </Button>
      </form>
      {(refused || budgetOut) && (
        <p data-prepare-line="refused" className={cn('mt-0.5 flex items-baseline gap-2 text-xs text-ink-2')}>
          <span className="min-w-0 truncate">{refused ? fm(refused.msg) : ''}</span>
          {budgetOut && (
            <button type="button" data-prepare-restart onClick={() => void usePrepareStore.getState().restart(path)} className={INLINE}>
              {t('dataFigureV2.prepare.restart')}
            </button>
          )}
        </p>
      )}
      <div className="mt-0.5"><PrivacyNote kind="send" auto={sess?.auto === true} /></div>
    </div>
  )
}
