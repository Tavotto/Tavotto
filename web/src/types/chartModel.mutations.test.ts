// 从每个合法样例自动派生的坏值：Python 的结论写在 tests/golden/chart_model_mutations.json 里
// （scripts/gen_chart_model_vectors.py 生成），前端在这里逐条复跑。只比「接受 / 拒绝」，
// 不比错误码。新字段只校验了名字时，这里会变红。
import { describe, expect, it } from 'vitest'
import mutations from '../../../tests/golden/chart_model_mutations.json'
import vectors from '../../../tests/golden/chart_model_vectors.json'
import { validateChartBinding, validateChartModel, type ChartModel } from './chartModel'

type Case = [seed: string, path: (string | number)[], op: 'set' | 'del' | 'dup', value: unknown, digest: string | null, accepted: number, mutation: string]

const seeds = new Map((vectors.vectors as { name: string; model: unknown; binding: unknown }[]).map(v => [v.name, v]))
const cases = mutations.cases as unknown as Case[]

function accepts([seed, path, op, value, digest]: Case): boolean {
  const source = seeds.get(seed)!
  const document = structuredClone({ model: source.model, binding: source.binding }) as Record<string, any>
  let node: any = document
  for (const part of path.slice(0, -1)) node = node[part]
  const last = path[path.length - 1]
  if (op === 'set') node[last] = structuredClone(value)
  else if (op === 'dup') node[last].push(structuredClone(node[last][node[last].length - 1]))
  else if (Array.isArray(node)) node.splice(last as number, 1)
  else delete node[last]
  if (digest) document.model.data_digest = digest
  return validateChartModel(document.model).ok
    && validateChartBinding(document.binding, document.model as ChartModel).ok
}

describe('chart model derived bad values', () => {
  it('agrees with the engine on accept or reject', () => {
    const known = new Set(Object.keys(mutations.known_divergences))
    const unexplained: string[] = []
    const seen = new Set<string>()
    for (const item of cases) {
      const [seed, path, op, value, , accepted, mutation] = item
      let verdict: boolean | string
      try {
        verdict = accepts(item)
      } catch (error) {
        verdict = `throws ${(error as Error).message}`
      }
      if (verdict === Boolean(accepted)) continue
      if (verdict === true && known.has(mutation)) {
        seen.add(mutation)
        continue
      }
      unexplained.push(`${seed} ${path.join('.')} ${op} ${JSON.stringify(value)?.slice(0, 80)}: engine ${accepted ? 'accepts' : 'rejects'}, web ${verdict}`)
    }
    expect(unexplained).toEqual([])
    expect([...known].filter(name => !seen.has(name))).toEqual([])
    expect(cases.length).toBeGreaterThan(1000)
  })
})
