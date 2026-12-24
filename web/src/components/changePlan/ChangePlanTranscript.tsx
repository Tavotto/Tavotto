import { useMemo } from 'react'
import { BookOpen, ListChecks } from '../ui/icons'
import { isCanvasPlan, isTodoPlan, panelOf, sourceOf, useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { openJournalPicker } from '@/store/journalPickerRequest'
import { journalCatalogUi } from '@/lib/journalUi'
import { apiUrlFor } from '@/lib/session'
import type { ChangePlanOptionRef } from '@/lib/api'
import { Button } from '@/components/ui/Button'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { ThinkingOrb } from '@/components/ui/ThinkingOrb'
import { Markdown } from '../ai/Markdown'
import { AssistantNoteBubble } from './AssistantNoteBubble'
import { BatchGroup } from './BatchGroup'
import { ChangePlanCard } from './ChangePlanCard'
import { AnswerBlocks } from './AnswerBlocks'
import { AnswerBoundary } from './AnswerBoundary'
import { useLiveAnswer } from './useLiveAnswer'
import { cp, effectiveStatus, planUndecided, todoScriptCardShown } from './changePlanModel'
import { ReviewNoteCard } from './ReviewNoteCard'
import { planShownFor, usePlanPanel, usePlanSource } from './usePlanFigure'

/**
 * 助手里要画的方案条目（创建顺序，旧 → 新）：见 `planShownFor`。
 */
export function usePanelPlanEntries(panelId: string | undefined): PlanEntry[] {
  const order = useChangePlanStore((s) => s.order)
  const entries = useChangePlanStore((s) => s.entries)
  const documentId = useDocumentStore((s) => s.documentId)
  const loadSeq = useDocumentStore((s) => s.loadSeq)
  const canvasId = useDocumentStore((s) => s.activeCanvasId)
  return useMemo(
    () =>
      order
        .map((k) => entries[k])
        .filter((e) => e && planShownFor(e, panelId, { documentId, loadSeq, canvasId })),
    [order, entries, panelId, documentId, loadSeq, canvasId],
  )
}

/** 最新一张**待确认**的方案卡（它的「查看」实心，旧的降次级） */
export function useLatestReadyKey(mine: PlanEntry[], panelId: string): string | undefined {
  const panel = usePlanPanel(mine.find((e) => !isCanvasPlan(e)) ?? { panelId, documentId: '', loadSeq: 0, canvasId: '' })
  const source = usePlanSource(panel)
  useDocumentStore((s) => s.past.at(-1))
  useDocumentStore((s) => s.future.at(-1))
  // 没选图时列的是排版审阅那一批（各张图各自的卡）：每张卡对着它自己那张图判
  useDocumentStore((s) => (panelId ? null : s.doc.objects))
  useAssetStore((s) => (panelId ? null : s.byId))
  return [...mine].reverse().find((e) => {
    if (e.todoOf) return false
    if (panelId || isCanvasPlan(e)) return effectiveStatus(e, panel?.overrides ?? null, source) === 'ready'
    const own = panelOf(e)
    return effectiveStatus(e, own?.overrides ?? null, own ? sourceOf(own) : null) === 'ready'
  })?.key
}

/** 一次方案的一轮：审阅来源 = 审阅意见卡 + 方案卡；助手来源 = 用户的指令气泡 + 方案卡（交给改脚本之后只剩那一行灰字，气泡由改脚本那一轮画） */
/** 提问里提到期刊 / 投稿 / 标准 / 规范：回答之后顺手给「选期刊」 */
const JOURNAL_ASK = /期刊|投稿|标准|规范|journal/i

export function ChangePlanTurn({
  entry,
  latest,
  panelId,
  onSay,
  live = false,
}: {
  entry: PlanEntry
  latest: boolean
  /** 对话的最后一项、或这张图最近一份可核对的检查清单（`liveChecklistKeys`）：回答卡跟着图走（`useLiveAnswer`）；更早的回答是当时的记录，不改也不注明 */
  live?: boolean
  /** 结构块里可点的东西（ADR 0245）：把一句话当作用户的下一句发出去；不给 = 结构块只显示不可点（调用方只给对话最后一项、且能发送时） */
  onSay?: (text: string, fromOption?: ChangePlanOptionRef) => void
  /** 助手此刻在看哪张图（与 `usePanelPlanEntries` 同一个）：选了图时只列这张图的卡，批里别的图不在——不成组，这张卡照单张画 */
  panelId?: string
}) {
  const { answer, changed } = useLiveAnswer(entry, entry.from === 'assistant' && entry.status === 'answered' ? entry.plan?.answer : undefined, live)
  // 「改脚本做剩下的」的脚本方案卡：同一条指令只画一次用户气泡——前一张卡还显示着它就不再画（前一张已收成一行灰字则由这张画）
  const prevShowsBubble = useChangePlanStore((s) => {
    const prev = entry.followsKey ? s.entries[entry.followsKey] : undefined
    return !!prev && prev.status !== 'handoff'
  })
  // 已转给画布矢量方案的原卡（handoff + canvasStarted）自己不画用户气泡，由接在后面的矢量卡代画；那张卡被收起 / 放弃之后，
  // 这一轮的用户原话由原卡自己画回来（否则收起一张卡，连带这一轮的话也从对话里消失）
  const canvasFollowerGone = useChangePlanStore((s) => entry.status === 'handoff' && !!entry.canvasStarted && !Object.values(s.entries).some((x) => x.followsKey === entry.key))
  const noJournal = useDocumentStore((s) => !s.doc.profile?.journalRef)
  // 审阅来源的脚本方案卡接在原审阅卡后面：那几条意见已经在上面的审阅意见卡里，不再画第二张
  const prevExists = useChangePlanStore((s) => !!entry.followsKey && !!s.entries[entry.followsKey])
  // 排版审阅按图拆出来的一批卡：没选图（排版里）时整批画成一组（由这一批第一张卡画，其余不单画）；
  // 选了其中一张图时转录只列这张图的卡，照单张画（否则第一张不归这张图时整组都不画，或把别的图的卡和应用按钮也画进来）
  const batch = panelId ? undefined : entry.request.batch
  const batchKeys = useChangePlanStore((s) => (batch ? s.order.filter((k) => s.entries[k]?.request.batch === batch).join('\n') : ''))
  const keys = useMemo(() => (batchKeys ? batchKeys.split('\n') : []), [batchKeys])
  // 建议待办卡自动续出来的脚本方案卡：生成中 / 已应用 / 要回答数据变化都由那张建议卡说话；失败 / 越界 / 图已改过时才露面（走现有的卡）
  // 改数据要先问的那一句也在建议卡里问（不单画这张卡）；答了「先不改」（本地码）同样不画，那一项就是「没改」
  // 没做成的原因也并进建议卡（一条一句），只有越界那张带「恢复」动作的卡还单独露面（`todoScriptCardShown`）
  if (entry.todoOf && !todoScriptCardShown(entry)) return null
  if (batch && keys.length >= 2) return keys[0] === entry.key ? <BatchGroup batch={batch} keys={keys} /> : null
  // 助手给建议：回答画成助手正文（与对话里的助手文字同一排版，不是气泡），待办卡在它下面
  const reply = entry.from === 'assistant' ? entry.plan?.reply : undefined
  const asked = entry.request.instruction ?? entry.instruction
  return (
    <div className="flex flex-col gap-(--item-gap)" data-change-plan-turn={entry.key}>
      {entry.from === 'assistant' ? (entry.status !== 'handoff' || canvasFollowerGone) && !prevShowsBubble && <AssistantNoteBubble entry={entry} /> : !(entry.followsKey && prevExists) && <ReviewNoteCard entry={entry} />}
      {planUndecided(entry) ? (
        <p className="flex items-center gap-1 text-sm text-ink-3" data-change-plan-thinking>
          <IconSlot className="mr-1">
            <ThinkingOrb form="connecting" />
          </IconSlot>
          <span className="text-shimmer" role="status">
            {cp('card.thinking')}
          </span>
        </p>
      ) : entry.status === 'answered' ? (
        reply ? (
          <div className="animate-settle-in flex flex-col items-start gap-1" data-change-plan-reply>
            {/* 提问回答的结构块（ADR 0245）：后端只在开关开着时给；给了 `onSay` 才可点，否则照样显示、不可点 */}
            {answer ? (
              // 卡片画不出来：只有这张卡退回等价的文字；图改过的那句说明照样带上（文字是回答那一刻的，不说「数据已更新」）
              <AnswerBoundary
                resetKey={`${entry.planId}:${changed ?? ''}`}
                fallback={
                  <>
                    <Markdown text={reply} />
                    {changed && <p className="type-meta">{cp(`answer.changed.${changed.startsWith('figure') ? 'figure' : 'standard'}`)}</p>}
                  </>
                }
              >
                <AnswerBlocks answer={answer} changed={changed} onAgain={onSay && asked ? () => onSay(asked) : undefined} onSay={onSay} interactive={!!onSay} panelId={panelOf(entry)?.id} planId={entry.planId} imageSrc={(p) => apiUrlFor(p, entry.pj)} />
              </AnswerBoundary>
            ) : (
              <Markdown text={reply} />
            )}
            {/* 两个下一步同一排：写成待办 / 选期刊（agy 审后的同一款安静按钮），都没有就不占行 */}
            {(!entry.todosKey || (noJournal && journalCatalogUi() && JOURNAL_ASK.test(entry.instruction ?? ''))) && (
              <div className="-ml-2.5 flex flex-wrap items-center gap-1" data-change-plan-reply-actions>
                {/* 提问只回答：想让它动手，点这里把上面的建议写成待办卡（点过就不再出现） */}
                {!entry.todosKey && (
                  <Button variant="ghost" size="sm" className="gap-1.5 text-ink-2 hover:text-ink" onClick={() => void useChangePlanStore.getState().requestTodos(entry.key)} data-change-plan-to-todos>
                    {/* 一个清单小图标 + 深一档的字：一眼认得出是下一步的入口，不是回答的尾注（agy 审 2026-11-27） */}
                    <ListChecks size={ICON_SIZE.sm} aria-hidden className="shrink-0" />
                    {cp('todo.toTodos')}
                  </Button>
                )}
                {/* 提问提到期刊、而这份排版还没选期刊：再给一个安静的「选期刊」，打开问题页签顶部的期刊选择器 */}
                {noJournal && journalCatalogUi() && JOURNAL_ASK.test(entry.instruction ?? '') && (
                  <Button variant="ghost" size="sm" className="gap-1.5 text-ink-2 hover:text-ink" onClick={openJournalPicker} data-change-plan-pick-journal>
                    <BookOpen size={ICON_SIZE.sm} aria-hidden className="shrink-0" />
                    {cp('todo.pickJournal')}
                  </Button>
                )}
              </div>
            )}
          </div>
        ) : null
      ) : entry.from === 'assistant' ? (
        // 从思考那一行长出来：与对话新一轮同一个落位动效（agy 审 2026-11-27：别硬切成一张大卡）
        <div className="animate-settle-in flex flex-col gap-(--item-gap)">
          {reply && isTodoPlan(entry) && (
            <div data-change-plan-reply>
              <Markdown text={reply} />
            </div>
          )}
          <ChangePlanCard entry={entry} latest={latest} />
        </div>
      ) : (
        <ChangePlanCard entry={entry} latest={latest} />
      )}
    </div>
  )
}

/**
 * 助手转录里这张图的方案卡（数据来自 `changePlanStore`，按项目 + 图分键；切图 / 换项目跟着走）：
 * 一次「交给 Agent 修改」= 一张审阅意见卡（用户一侧）+ 一张修改方案卡（助手一侧）。最新一张**待确认**的方案卡「查看」实心，旧的降次级。
 * 作为转录列表的子项直接排在同一个 flex 容器里（节奏由容器的 gap 管）。
 * 助手面板里它与改脚本的会话按时间穿插（`AiPanel` 用 `usePanelPlanEntries` + `ChangePlanTurn` 自己排）；这个整块版本给单测与只有方案的场合。
 */
export function ChangePlanTranscript({ panelId }: { panelId: string }) {
  const mine = usePanelPlanEntries(panelId)
  const latest = useLatestReadyKey(mine, panelId)
  return (
    <>
      {mine.map((e) => (
        <ChangePlanTurn key={e.key} entry={e} latest={e.key === latest} panelId={panelId} />
      ))}
    </>
  )
}
