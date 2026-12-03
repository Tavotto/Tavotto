import { describe, expect, it } from 'vitest'
import examples from './fixtures/examples.json'
import { localizeExampleText } from './exampleText'

const [weight] = examples as { id: string; text: Record<'zh-CN' | 'en-US', { label: string; why: string }> }[]

describe('离线快照里示例方案的文字按舞台语言换', () => {
  const plan = {
    entries: {
      e1: {
        plan: { todos: [{ label: weight!.text['zh-CN'].label, why: weight!.text['zh-CN'].why, kind: 'figure' }], comments: [{ text: weight!.text['zh-CN'].label }] },
        // 不是示例原文的字段一律不动（包括只含有原文片段的）
        note: `${weight!.text['zh-CN'].label}（其他）`,
        n: 3,
      },
    },
  }

  it('英文：与示例中文原文整串相同的标题与理由换成英文那一套，其余不动、入参不改', () => {
    const before = JSON.stringify(plan)
    const out = localizeExampleText(plan, 'en-US')
    expect(out.entries.e1.plan.todos[0]).toEqual({ label: weight!.text['en-US'].label, why: weight!.text['en-US'].why, kind: 'figure' })
    expect(out.entries.e1.plan.comments[0]!.text).toBe(weight!.text['en-US'].label)
    expect(out.entries.e1.note).toBe(plan.entries.e1.note)
    expect(out.entries.e1.n).toBe(3)
    expect(JSON.stringify(plan)).toBe(before)
  })

  it('中文（抓取语言）原样返回', () => {
    expect(localizeExampleText(plan, 'zh-CN')).toBe(plan)
  })

  it('对照表每条都有中英两套标题与理由', () => {
    expect(examples.map((x) => x.id)).toEqual(['weight', 'ticks', 'legend'])
    for (const ex of examples) for (const lng of ['zh-CN', 'en-US'] as const) expect(ex.text[lng].label && ex.text[lng].why).toBeTruthy()
  })
})
