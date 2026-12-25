/** 显著性标注：用户自己填的「哪两组、P 值多少」（后端 `engine/ai_data_signif.py`，这里不做检验、不推荐检验） */

/** 图上的一个位置：`[类别, 分组]`；没有那一项是空字符串 */
export type SignifEnd = [string, string]
export type SignifStyle = 'star' | 'p'
export interface SignifPair {
  a: SignifEnd
  b: SignifEnd
  p: string
}
export interface SignifAnswer {
  as: SignifStyle
  pairs: SignifPair[]
}
/** 候选带的事实：这张图上能标的位置（从左到右）、此刻标上了几处 */
export interface AiDataSignif {
  at: SignifEnd[]
  count: number
}

/** 填的内容能不能当 P 值：(0, 1] 里的数；「小于」只认不超过 0.05 的界。与后端 `parse_p` 同一口径 */
export function validP(text: string): boolean {
  const m = text.length <= 32 ? /^([<＜]?)\s*((?:\d*\.?\d+|\d+\.)(?:[eE][+-]?\d{1,3})?)$/.exec(text.trim()) : null
  if (!m) return false
  const v = Number(m[2])
  return v > 0 && v <= 1 && !(m[1] && v > 0.05)
}

export const endKey = (e: SignifEnd): string => JSON.stringify(e)
export const endLabel = ([cat, group]: SignifEnd): string => (cat && group ? `${cat} · ${group}` : cat || group)

export const pairKey = (a: SignifEnd, b: SignifEnd): string => [endKey(a), endKey(b)].sort().join('\n')

export function signifOf(answers: Record<string, unknown>): SignifAnswer {
  const v = answers.signif as SignifAnswer | undefined
  return v && Array.isArray(v.pairs) ? v : { as: 'star', pairs: [] }
}

/** 这张图上有的那几处（两端都在）：换过列之后对不上的不算，也不丢 */
export function shownPairs(answer: SignifAnswer, at: SignifEnd[]): SignifPair[] {
  const keys = new Set(at.map(endKey))
  return answer.pairs.filter((p) => keys.has(endKey(p.a)) && keys.has(endKey(p.b)))
}

/** 「添加比较」默认给哪两组：先是相邻的，再隔一组……第一对还没用过的；都用过了 = null */
export function nextPair(at: SignifEnd[], used: { a: SignifEnd; b: SignifEnd }[]): [SignifEnd, SignifEnd] | null {
  const taken = new Set(used.map((u) => pairKey(u.a, u.b)))
  for (let gap = 1; gap < at.length; gap++)
    for (let i = 0; i + gap < at.length; i++) if (!taken.has(pairKey(at[i]!, at[i + gap]!))) return [at[i]!, at[i + gap]!]
  return null
}
