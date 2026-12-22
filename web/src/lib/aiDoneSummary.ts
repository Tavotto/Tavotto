/**
 * 任务 `done` 收尾时的那一句：状态行与完成提示共用；任务历史的一个词用同一份对外动作清单。
 * 只照抄后端记下的事实（`task.layout_written` / `exports` / `outward` …）：做成了才会有。
 */
import { t as translate } from '@/i18n'
import type { AiOutward } from '@/lib/api'

const ai = (key: string, values?: Record<string, unknown>) => translate(key, { ns: 'ai', ...(values ?? {}) })

const NAMES: Record<AiOutward, string> = {
  review_shared: 'reviewShared',
  review_updated: 'reviewUpdated',
  reply_sent: 'replySent',
  env_set: 'envSet',
}

export interface DoneFacts {
  changed: boolean
  outcome?: string | null
  corrections?: number
  layout_written?: boolean
  run_settings_written?: boolean
  exports?: unknown[] | null
  outward?: AiOutward[] | null
}

const known = (outward: AiOutward[] | null | undefined) => (outward ?? []).filter((x) => x in NAMES)

const UNFINISHED = new Set(['failed', 'timeout', 'cancelled', 'interrupted'])

/** 脚本 / 排版 / 运行参数 / 导出这几样的现有整句 */
function headline(f: DoneFacts): string {
  if (f.changed) {
    if (f.outcome === 'completed') {
      const n = f.corrections ?? 0
      return n > 0 ? ai('session.taskVerifiedCorrected', { count: n }) : ai('session.taskVerified')
    }
    if (f.outcome === 'partial') return ai('session.taskPartial')
    if (f.outcome === 'failed') return ai('session.taskFailedChanged')
    return ai('session.doneChanged')
  }
  // 只改了排版、脚本没动
  if (f.layout_written) return ai(f.run_settings_written ? 'session.doneLayoutRunSettings' : 'session.doneLayout')
  if (f.run_settings_written && f.exports?.length) return ai('session.doneRunSettingsExported')
  if (f.exports?.length) return ai('session.doneExported')
  if (f.run_settings_written) return ai('session.doneRunSettings')
  return ai('session.doneNoChange')
}

/** 做过对外动作时接在现有整句后面；什么别的都没做就只说这些动作（不能再说「脚本没有变化」） */
export function doneSummary(f: DoneFacts): string {
  const items = known(f.outward)
    .map((x) => ai(`session.did.${NAMES[x]}`))
    .join(ai('session.actionSep'))
  if (!items) return headline(f)
  const bare = !f.changed && !f.layout_written && !f.run_settings_written && !f.exports?.length
  return bare ? ai('session.doneWith', { items }) : ai('session.andDid', { head: headline(f), items })
}

/** 任务历史：`base` 是现有的状态词（没有任何别的改动时传 null） */
export function historyWord(base: string | null, outward: AiOutward[] | null | undefined): string | null {
  const names = known(outward).map((x) => NAMES[x])
  if (!names.length) return base
  const head = base ?? ai(`history.state.${names.shift()}`)
  const items = names.map((n) => ai(`session.did.${n}`)).join(ai('session.actionSep'))
  return items ? ai('session.andDid', { head, items }) : head
}

/** 任务没正常完成（失败 / 超时 / 被停止 / 中断），但这几件已经做成了：一件一句，别让用户再发一遍 */
export function sentButFailedLines(status: string, outward: AiOutward[] | null | undefined): string[] {
  if (!UNFINISHED.has(status)) return []
  return known(outward).map((x) => ai(`session.sentButFailed.${NAMES[x]}`))
}
