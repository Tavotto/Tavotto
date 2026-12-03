/**
 * 离线快照里示例方案的文字按舞台语言换（ADR 0229）：快照是按中文抓的，方案里写着示例的标题与理由（内容数据，后端按语言写入的那一种）。
 * 舞台在别的语言下放回快照时，把与某条示例中文原文**整串相同**的值换成那一语言的原文；其余一律不动。
 * 对照表 `fixtures/examples.json` 由 `scripts/gen_onboarding_stage_fixture.py` 从后端 `engine/onboardingstage.EXAMPLES` 生成（唯一出处）。
 */
import examples from './fixtures/examples.json'
import type { StageLocale } from './protocol'

type ExampleText = { label: string; why: string }
const TABLE = examples as { id: string; text: Record<StageLocale, ExampleText> }[]
/** 快照抓取时的语言 */
const CAPTURED: StageLocale = 'zh-CN'

/** 抓取语言的原文 → 目标语言的原文（标题、理由各一条） */
function swapsFor(locale: StageLocale): Map<string, string> {
  const out = new Map<string, string>()
  if (locale === CAPTURED) return out
  for (const ex of TABLE) {
    const from = ex.text[CAPTURED]
    const to = ex.text[locale]
    if (!from || !to) continue
    out.set(from.label, to.label)
    out.set(from.why, to.why)
  }
  return out
}

/** 换一份状态里的示例原文（纯函数，不改入参；只走普通对象与数组） */
export function localizeExampleText<T>(state: T, locale: StageLocale): T {
  const swaps = swapsFor(locale)
  if (!swaps.size) return state
  const walk = (v: unknown): unknown => {
    if (typeof v === 'string') return swaps.get(v) ?? v
    if (Array.isArray(v)) return v.map(walk)
    if (v && typeof v === 'object' && Object.getPrototypeOf(v) === Object.prototype) return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, walk(x)]))
    return v
  }
  return walk(state) as T
}
