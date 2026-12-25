// 从每个合法样例自动派生的坏值：Python 的结论写在 tests/golden/chart_model_mutations.json 里
// （scripts/gen_chart_model_vectors.py 生成），前端在这里逐条复跑。只比「接受 / 拒绝」，
// 不比错误码。新字段只校验了名字时，这里会变红。
//
// 文件里每个样例一行：节点总数，后面是「节点序号.坏值编号」，带 + 表示引擎接受。节点序号是
// 对 { model, binding } 的先序遍历位置（对象键排序、数组只走首尾两项），两端规则相同。
import { describe, expect, it } from 'vitest'
import mutations from '../../../tests/golden/chart_model_mutations.json'
import vectors from '../../../tests/golden/chart_model_vectors.json'
import { digestOf, validateChartBinding, validateChartModel, type ChartModel } from './chartModel'

type Path = (string | number)[]
type Doc = Record<string, any>

const seeds = new Map((vectors.vectors as { name: string; model: unknown; binding: unknown }[]).map(v => [v.name, v]))

function walk(value: unknown, path: Path = [], out: Path[] = []): Path[] {
  out.push(path)
  if (Array.isArray(value)) {
    for (const i of new Set(value.length ? [0, value.length - 1] : [])) walk(value[i], [...path, i], out)
  } else if (value !== null && typeof value === 'object') {
    for (const key of Object.keys(value).sort()) walk((value as Doc)[key], [...path, key], out)
  }
  return out
}

function apply(document: Doc, path: Path, mutation: string): void {
  let node: any = document
  for (const part of path.slice(0, -1)) node = node[part]
  const last = path[path.length - 1]
  if (mutation === 'null') node[last] = null
  else if (mutation === 'string') node[last] = 'zz_unknown'
  else if (mutation === 'number') node[last] = 1
  else if (mutation === 'object') node[last] = {}
  else if (mutation === 'int_as_float') return // JavaScript 里 1.0 就是 1
  else if (mutation === 'negative') node[last] = node[last] === -1 ? -2 : -1
  else if (mutation === 'flipped') node[last] = !node[last]
  else if (mutation === 'emptied') node[last] = []
  else if (mutation === 'shortened') node[last].pop()
  else if (mutation === 'lengthened') node[last].push(structuredClone(node[last][node[last].length - 1]))
  else if (mutation === 'extra_key') node[last].zz_unknown = 1
  else if (mutation !== 'without') throw new Error(`unknown mutation ${mutation}`)
  else if (Array.isArray(node)) node.splice(last as number, 1)
  else delete node[last]
}

function accepts(source: { model: unknown; binding: unknown }, path: Path, mutation: string): boolean {
  const document = structuredClone({ model: source.model, binding: source.binding }) as Doc
  apply(document, path, mutation)
  const dataset = document.model?.dataset
  // 改数据后重算摘要，否则两端都只会因摘要不符而拒绝。
  if (path[0] === 'model' && path[1] === 'dataset' && dataset && typeof dataset === 'object' && !Array.isArray(dataset)) {
    const grids = dataset.grids
    const payload = grids && Object.keys(grids).length ? { columns: dataset.columns ?? null, grids } : { columns: dataset.columns ?? null }
    try {
      document.model.data_digest = digestOf(payload)
    } catch {
      // 算不出摘要的数据两端都会拒绝
    }
  }
  return validateChartModel(document.model).ok
    && validateChartBinding(document.binding, document.model as ChartModel).ok
}

describe('chart model derived bad values', () => {
  it('agrees with the engine on accept or reject', () => {
    const known = new Set(Object.keys(mutations.known_divergences))
    const unexplained: string[] = []
    const seen = new Set<string>()
    let total = 0
    for (const [seed, line] of Object.entries(mutations.seeds as Record<string, string>)) {
      const source = seeds.get(seed)!
      const nodes = walk({ model: source.model, binding: source.binding })
      const [count, ...cases] = line.split(' ')
      expect(nodes.length, `${seed} walk`).toBe(Number(count))
      for (const token of cases) {
        total += 1
        const accepted = token.endsWith('+')
        const [position, code] = (accepted ? token.slice(0, -1) : token).split('.').map(Number)
        const path = nodes[position]
        const mutation = mutations.classes[code]
        let verdict: boolean | string
        try {
          verdict = accepts(source, path, mutation)
        } catch (error) {
          verdict = `throws ${(error as Error).message}`
        }
        if (verdict === accepted) continue
        if (verdict === true && known.has(mutation)) {
          seen.add(mutation)
          continue
        }
        unexplained.push(`${seed} ${path.join('.')} ${mutation}: engine ${accepted ? 'accepts' : 'rejects'}, web ${verdict}`)
      }
    }
    expect(unexplained).toEqual([])
    expect([...known].filter(name => !seen.has(name))).toEqual([])
    expect(total).toBeGreaterThan(1000)
  })
})
