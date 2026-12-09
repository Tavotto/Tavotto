import { ListChecks } from '../ui/icons'
import { PRO_NAME } from '@/lib/brand'
import { intentForLayout, useLayoutArrangeStore, type ArrangeTurn } from '@/store/layoutArrangeStore'
import type { ArrangedLayout } from '@/store/quickLayoutActions'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { ThinkingOrb } from '@/components/ui/ThinkingOrb'
import { Markdown } from '../ai/Markdown'
import { cp, failureText } from './changePlanModel'

/** 「实际版面」一句：只按求解结果（`turn.layout`）说，不经模型（ADR 0235 2026-12-09 修订） */
export function layoutText(l: ArrangedLayout): string {
  if (!l.main) return cp('canvas.layoutGrid', { rows: l.rows, cols: l.cols })
  const v = { rows: l.rows, cols: l.cols, label: l.main.label, spanRows: l.main.span[0], spanCols: l.main.span[1] }
  return l.main.side ? cp(`canvas.layoutMainSide.${l.main.side}`, v) : cp('canvas.layoutMain', v)
}

/**
 * 「这一轮的结果」一句（ADR 0235 2026-12-09 修订（二））：没排的原因、或排了但位置与大小没变。只按程序已知的事实说，不经模型；
 * 排好了的情形由「实际版面为 …」那一句说，这里不重复。→ `canvas.outcome.*` 的键；不需要说话时 `null`。
 */
export function outcomeKey(turn: ArrangeTurn): string | null {
  const plan = turn.plan
  if (turn.status !== 'ready' || !plan) return null
  switch (turn.arranged) {
    case 'applied':
      return turn.unchanged ? 'unchanged' : null
    case 'stale': // 「排版在生成期间有变动」那一句另有
      return null
    case 'not_licensed':
      return 'notLicensed'
    case 'busy':
      return 'busy'
    case 'too_few':
    case 'failed':
      return 'failed'
    default:
      break
  }
  if (turn.chosen) return null
  if (plan.choices?.length) return 'choices'
  if (plan.intent === 'arrange') {
    if (!plan.layout_intent) return plan.intent_dropped ? 'intentInvalid' : 'noIntent'
    return intentForLayout(plan) ? null : 'intentInvalid' // 能排的正在排（`arranged` 还没回来）
  }
  return plan.intent === 'edit' ? 'edit' : 'question'
}

/**
 * 画布回合（ADR 0235）：用户在整张画布上说的一句话 + 助手的回答 / 排版建议 / 待办 / 选择题。
 * 逐图修改不画在这里——它们是各自的方案卡（同一批、由 `BatchGroup` 叠起来画）；这里只在超出上限时说一句。
 */
export function LayoutArrangeTurn({ turn }: { turn: ArrangeTurn }) {
  const store = useLayoutArrangeStore.getState
  const plan = turn.plan
  const figureTodos = plan?.todos.filter((t) => t.kind === 'figure' && t.panel_id && t.instruction) ?? []
  const picked = plan ? plan.todos.filter((t, i) => t.kind === 'figure' && t.panel_id && t.instruction && !turn.unchecked[i]).length : 0
  const choice = !turn.chosen ? plan?.choices?.[0] : undefined
  const note = outcomeKey(turn)
  return (
    <div className="flex flex-col gap-(--item-gap)" data-layout-arrange-turn={turn.key}>
      <div data-change-plan-user className="flex flex-col items-end">
        <div className="flex max-w-[85%] flex-col items-end rounded-lg bg-surface-hover px-3 py-2">
          <p className="type-reading line-clamp-3 self-stretch select-text whitespace-pre-wrap break-words">{turn.instruction}</p>
        </div>
      </div>
      {turn.status === 'generating' ? (
        <p className="flex items-center gap-1 text-sm text-ink-3" data-layout-arrange-thinking>
          <IconSlot className="mr-1">
            <ThinkingOrb form="connecting" />
          </IconSlot>
          <span className="text-shimmer" role="status">
            {cp('card.thinking')}
          </span>
        </p>
      ) : turn.status === 'failed' ? (
        <p className="px-1 text-sm text-ink-3" data-layout-arrange-failed>
          {failureText(turn.failure?.code ?? 'change_plan_failed', turn.failure?.params, true)}
        </p>
      ) : (
        <div className="animate-settle-in flex flex-col items-start gap-2" data-layout-arrange-result>
          {plan?.reply ? <Markdown text={plan.reply} /> : null}
          {plan && plan.todos.length > 0 && (
            <ul className="flex w-full flex-col" data-layout-arrange-todos>
              {plan.todos.map((t, i) => {
                const actionable = t.kind === 'figure' && !!t.panel_id && !!t.instruction
                return (
                  <li key={i}>
                    {actionable ? (
                      <label className="-mx-1.5 flex min-h-7 items-center gap-2.5 rounded-md px-1.5 transition-colors duration-fast hover:bg-surface-hover" data-layout-arrange-todo={i}>
                        <Checkbox checked={!turn.unchecked[i]} disabled={turn.fanned} onChange={() => store().toggleTodo(turn.key, i)} aria-label={t.label} className="size-[15px] [&>input:checked]:border-ink-2 [&>input:checked]:bg-ink-2" />
                        <span className="min-w-0 text-sm text-ink">{t.label}</span>
                      </label>
                    ) : (
                      <p className="flex min-h-7 items-center text-sm text-ink-2" data-layout-arrange-todo={i} data-todo-kind="layout">
                        {t.label}
                      </p>
                    )}
                  </li>
                )
              })}
            </ul>
          )}
          {figureTodos.length > 0 && !turn.fanned && (
            <div className="-ml-2.5 flex items-center gap-1">
              <Button variant="ghost" size="sm" className="gap-1.5 text-ink-2 hover:text-ink" disabled={picked === 0} onClick={() => void store().applyTodos(turn.key)} data-layout-arrange-apply>
                <ListChecks size={ICON_SIZE.sm} aria-hidden className="shrink-0" />
                {cp('canvas.applyTodos', { count: picked })}
              </Button>
            </div>
          )}
          {choice && (
            <div className="flex w-full flex-col gap-1.5" data-layout-arrange-choices>
              <p className="text-sm text-ink">{choice.question}</p>
              <div className="flex flex-wrap gap-1.5">
                {choice.options.map((o) => (
                  <Button key={o} variant="secondary" size="sm" className="rounded-full" onClick={() => void store().choose(turn.key, o)} data-layout-arrange-choice>
                    {o}
                  </Button>
                ))}
              </div>
            </div>
          )}
          {plan && plan.over_limit > 0 && (
            <p className="text-xs text-ink-3" data-layout-arrange-over-limit>
              {cp('canvas.overLimit', { count: plan.over_limit })}
            </p>
          )}
          {turn.arranged === 'applied' && turn.layout && !turn.unchanged && (
            <p className="text-sm text-ink-2" data-layout-arrange-layout>
              {layoutText(turn.layout)}
            </p>
          )}
          {note && (
            <p className="text-xs text-ink-3" data-layout-arrange-outcome={note}>
              {cp(`canvas.outcome.${note}`, { pro: PRO_NAME })}
            </p>
          )}
          {turn.arranged === 'stale' && (
            <p className="text-xs text-ink-3" data-layout-arrange-stale>
              {cp('canvas.arrangeStale')}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
