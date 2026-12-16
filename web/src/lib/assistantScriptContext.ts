/**
 * 「改脚本做剩下的」交给改图助手的指令 = 用户原话 + 一段**确定性**的上下文（不经模型）：
 * 哪些已经在图内改好（不必再改）/ 用户还没应用的图内修改（别在脚本里重复）、剩下只需做什么。
 * 只列勾选的组；没有一处图内修改（整条都要改脚本）时就是原话，一个字不加。
 */
import type { ChangePlan, ChangePlanChange, ChangePlanCoverage } from '@/lib/api'

const MAX_LINES = 20
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}…` : s)

/** 属性新值的一小段文字（只给人 / Agent 看，不回写） */
export function valueText(v: unknown): string {
  if (typeof v === 'string') return clip(v, 40)
  if (typeof v === 'number' || typeof v === 'boolean') return String(v)
  try {
    return clip(JSON.stringify(v) ?? String(v), 40)
  } catch {
    return '…'
  }
}

const MAX_BUCKETS = 12

const tally = (m: Record<string, number>, blank = '') =>
  Object.entries(m)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, MAX_BUCKETS)
    .map(([k, n]) => `${k || blank} ${n}`)
    .join('、')

/**
 * 批量改动没改全（`coverage` 里 `reached < matched`）：告诉脚本 Agent 还差哪些——属性 + 目标值 + 还差几处 + 所在 role / 子图的分布。
 * 分布由后端按批量规则**自己的选择范围**算好（`gaps`，与 `bulk_targets` 同一判据），这里只格式化；只有 role 名与子图 gid 与数字，**不含图内文字**。
 */
function coverageGapLines(rows: ChangePlanCoverage[]): string[] {
  const out: string[] = []
  for (const r of rows) {
    if (!(r.reached < r.matched)) continue
    const val = typeof r.value === 'string' || typeof r.value === 'number' || typeof r.value === 'boolean' ? valueText(r.value) : '目标值'
    out.push(`核对：${r.prop} 目标 ${val}，共 ${r.matched} 处，图内已达到 ${r.reached} 处，还差 ${r.matched - r.reached} 处没改到。`)
    if (r.gaps && Object.keys(r.gaps.roles).length) out.push(`还差的分布——元素类型：${tally(r.gaps.roles)}；所在子图：${tally(r.gaps.axes, '（图级）')}。`)
    out.push(`请在脚本里把这些没改到的也改到目标值（比如脚本里写死的 ${r.prop}、样式表或绘图参数），已达到的不要动。`)
  }
  return out
}

export function scriptHandoffPrompt(
  instruction: string,
  plan: Pick<ChangePlan, 'groups' | 'coverage'> | undefined,
  opts: { applied: boolean; unchecked: Record<string, boolean>; labelOf: (gid: string) => string | undefined },
): string {
  const changes: ChangePlanChange[] = (plan?.groups ?? []).filter((g) => !opts.unchecked[g.key]).flatMap((g) => g.changes)
  if (!changes.length) return instruction
  const lines = changes.slice(0, MAX_LINES).map((c) => `- ${opts.labelOf(c.target_gid) || c.target_gid} · ${c.prop} → ${valueText(c.after)}`)
  if (changes.length > MAX_LINES) lines.push(`- （另有 ${changes.length - MAX_LINES} 处）`)
  const head = opts.applied
    ? '下面这些已经在图内改好（不必再改）：'
    : '下面这些图内修改用户还没应用，不要在脚本里重复它们（用户应用后就会生效）：'
  // 取消勾选过组：覆盖率说的是整份方案，不再适用
  const anyOff = Object.values(opts.unchecked).some(Boolean)
  const gap = anyOff ? [] : coverageGapLines(plan?.coverage ?? [])
  return [instruction, '', head, ...lines, ...(gap.length ? ['', ...gap] : []), '', `只需做：${instruction}（上面这些图内修改已经覆盖的部分除外）`].join('\n')
}
