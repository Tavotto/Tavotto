import { afterEach, describe, expect, it, vi } from 'vitest'
import { createOnboardingExample } from '@/lib/api'
import { shortOf } from './example'

afterEach(() => vi.unstubAllGlobals())

// 后端 EXAMPLES 的形状（`engine/onboardingstage.EXAMPLES` 的标题与简称，经 `POST /api/onboarding-stage/suggest` 的 202 回包给出）
const EXAMPLES = [
  { label: '示例：坐标轴标题改为常规字重', short: '标题常规字重' },
  { label: '示例：刻度线改为朝外', short: '刻度朝外' },
]

describe('示例方案的简称', () => {
  it('按方案第一条待办的标签原文对上简称（后端给的标签与方案里是同一份原文）', () => {
    expect(shortOf(EXAMPLES, '示例：刻度线改为朝外')).toBe('刻度朝外')
    expect(shortOf(EXAMPLES, '坐标轴标题改为常规字重')).toBeNull()
  })

  it('对不上、没有清单（旧后端）、没有标签：一律 null（外面退回标题）', () => {
    expect(shortOf(EXAMPLES, '示例：图例字号与刻度数字一致')).toBeNull()
    expect(shortOf([], '示例：刻度线改为朝外')).toBeNull()
    expect(shortOf(undefined, '示例：刻度线改为朝外')).toBeNull()
    expect(shortOf(EXAMPLES, null)).toBeNull()
  })

  it('202 回包里的 examples 读出来，形状不对的条目丢掉；旧后端没有这一项不报错、是空表', async () => {
    const reply = (body: unknown) => vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 202 })))
    reply({ plan_id: 'p1', state: 'running', examples: [...EXAMPLES, { label: 1, short: 'x' }, null] })
    expect((await createOnboardingExample({ id: 'f', patches: [] })).examples).toEqual(EXAMPLES)
    reply({ plan_id: 'p2', state: 'running' })
    const old = await createOnboardingExample({ id: 'f', patches: [] })
    expect(old.plan_id).toBe('p2')
    expect(old.examples).toEqual([])
  })
})
