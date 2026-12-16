/**
 * 助手来源的方案请求带上「本图对话的上一轮」（ADR 0214 §二）：用户原话 + 助手的回答（或上一张建议卡的回答与待办一行一条），
 * 让「按你的建议改」「第二条不要」落得成具体待办。纯函数；后端还会再截断与转义，这里先按总长封顶。
 *
 * 上一轮 = 这张图上**最近一次已完成**的对话轮：普通助手会话（`AiSession`，取最后一段助手文字）与方案卡（`PlanEntry`）里更新的那个。
 */
import type { ChangePlan } from '@/lib/api'
import type { PlanEntry } from '@/store/changePlanStore'
import type { AiSession } from '@/store/aiStore'

/** 客户端先封顶的总字数（后端 `MAX_PREVIOUS_TURN_CHARS` 是 2,000，这里留余量不替它判） */
export const MAX_PREVIOUS_CHARS = 4000

export interface PreviousTurn {
  user: string
  assistant: string
}

/** 一轮会话里助手说的话：最后一串连续的正文（之后没有过程行的那一段）；没有 = 空串 */
export function sessionReply(s: Pick<AiSession, 'entries'>): string {
  const tail: string[] = []
  for (let i = s.entries.length - 1; i >= 0; i--) {
    const e = s.entries[i]
    if (e.kind === 'message') tail.unshift(e.text)
    else if (tail.length > 0) break
  }
  return tail.join('\n\n').trim()
}

/** 方案此刻是否在图上生效（卡片同一个有效状态；⌘Z 撤回过的「已应用」又算待确认）。只有 `applied` 的核对数字是图上的实际结果 */
export type PlanState = 'applied' | 'ready' | 'discarded' | 'stale' | 'other'

const STATE_OF: Record<string, PlanState> = { applied: 'applied', ready: 'ready', discarded: 'discarded', stale: 'stale' }

/** 一张已落定的方案卡对应的「助手说的话」：回答 + 待办标签（一行一条）；没有待办就列各组的标签 */
export function planReply(e: Pick<PlanEntry, 'plan'> & Partial<Pick<PlanEntry, 'status' | 'unchecked' | 'appliedPartial'>>, status?: PlanEntry['status']): string {
  const p = e.plan
  if (!p) return ''
  const rows = p.todos?.length ? p.todos.map((t) => t.label) : p.groups.map((g) => g.label)
  const state = STATE_OF[status ?? e.status ?? ''] ?? 'other'
  const partial = !!e.appliedPartial || Object.values(e.unchecked ?? {}).some(Boolean)
  return [p.reply ?? '', ...rows, ...checkLines(p, state, partial)].filter(Boolean).join('\n')
}

/**
 * 上一版方案的核对行：用户追问「你确定改了吗」时模型按它如实回答，不再出一张相同的方案。只有属性名与数字——不含图内文字；系统提示认「核对」开头的行。
 * **先写方案此刻的状态**：只有已应用的才是图上的实际结果；还没应用 / 已放弃或撤销 / 已不适用的，图没有按它改，数字只是方案预览里的。
 * 只应用了部分组时，整份方案的覆盖率不适用，只给实际应用的改动数。
 */
export function checkLines(p: Pick<ChangePlan, 'groups' | 'coverage'>, state: PlanState = 'applied', partial = false): string[] {
  if (state === 'discarded') return ['核对：这版方案已放弃或已撤销，图没有按它改。']
  if (state === 'stale') return ['核对：这版方案已不适用（原图改过了），图没有按它改。']
  if (state === 'other') return []
  const head = state === 'applied' ? '核对（已应用）' : '核对（方案还没有应用，图还没有改；以下是方案预览中的结果）'
  const rows = p.coverage ?? []
  if (rows.length && !partial) return rows.map((r) => `${head}：${r.prop}${typeof r.value === 'number' ? ` → ${r.value}` : ''}：共 ${r.matched} 处，已达到 ${Math.min(r.reached, r.matched)} 处`)
  const n = p.groups.reduce((a, g) => a + g.changes.length, 0)
  if (n <= 0) return []
  return [partial && state === 'applied' ? `${head}：只应用了方案中的部分修改` : `${head}：共改了 ${n} 处`]
}

const clip = (s: string, n: number) => (s.length > n ? s.slice(0, n) : s)

/** 这张图上最近一次完成的对话轮；一轮都没有 = undefined（请求里不带这个字段） */
export function previousTurnOf(
  panelId: string,
  sessions: readonly AiSession[],
  plans: readonly PlanEntry[],
  /** 方案此刻的有效状态（与卡片同一个 `effectiveStatus`）；不给 = 用存着的 `status` */
  statusOf?: (e: PlanEntry) => PlanEntry['status'],
): PreviousTurn | undefined {
  type Cand = { at: number; user: string; assistant: string }
  const cands: Cand[] = []
  for (const s of sessions) {
    if (s.panelId !== panelId || s.status !== 'done') continue
    const assistant = sessionReply(s)
    if (assistant) cands.push({ at: s.finishedAt ?? s.startedAt, user: s.prompt, assistant })
  }
  for (const e of plans) {
    if (e.panelId !== panelId || e.from !== 'assistant' || !e.instruction) continue
    if (e.status === 'generating' || e.status === 'failed' || e.status === 'handoff') continue
    const assistant = planReply(e, statusOf?.(e))
    if (assistant) cands.push({ at: e.createdAt, user: e.instruction, assistant })
  }
  const last = cands.sort((a, b) => b.at - a.at)[0]
  if (!last) return undefined
  const user = clip(last.user, 1000)
  return { user, assistant: clip(last.assistant, MAX_PREVIOUS_CHARS - user.length) }
}
