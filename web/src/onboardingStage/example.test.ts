import { afterEach, describe, expect, it, vi } from 'vitest'
import { createOnboardingExample } from '@/lib/api'
import { t } from '@/i18n'
import { setCurrentProjectId } from '@/lib/session'
import { useDocumentStore } from '@/store/documentStore'
import { exampleIdOf, exampleKey } from './example'
import { STAGE_EXAMPLE_IDS } from './protocol'

afterEach(() => vi.unstubAllGlobals())

// 后端 EXAMPLES 的形状（`engine/onboardingstage.EXAMPLES` 的 id 与写进方案的标题，经 `POST /api/onboarding-stage/suggest` 的 202 回包给出）
const EXAMPLES = [
  { id: 'weight', label: '示例：坐标轴标题改为常规字重' },
  { id: 'ticks', label: '示例：刻度线改为朝外' },
]

describe('示例方案对回 id', () => {
  it('按方案第一条待办的标题原文对回示例 id（后端给的标题与方案里是同一份原文）', () => {
    expect(exampleIdOf(EXAMPLES, '示例：刻度线改为朝外')).toBe('ticks')
    expect(exampleIdOf(EXAMPLES, '坐标轴标题改为常规字重')).toBeNull()
  })

  it('对不上、没有清单、没有标题、不认识的 id：一律 null（外面按默认那一条出字）', () => {
    expect(exampleIdOf(EXAMPLES, '示例：图例字号与刻度数字一致')).toBeNull()
    expect(exampleIdOf([], '示例：刻度线改为朝外')).toBeNull()
    expect(exampleIdOf(undefined, '示例：刻度线改为朝外')).toBeNull()
    expect(exampleIdOf(EXAMPLES, null)).toBeNull()
    expect(exampleIdOf([{ id: 'other', label: 'x' }], 'x')).toBeNull()
  })

  it('每个示例 id 都有中英两套界面词条', () => {
    for (const id of STAGE_EXAMPLE_IDS)
      for (const lng of ['zh-CN', 'en-US'])
        for (const k of ['todo', 'short']) {
          const key = `onboarding.story.assistant.example.${id}.${k}`
          expect(t(key, { ns: 'dialogs', lng }), `${lng} ${key}`).not.toBe(key)
        }
  })

  it('202 回包里的 examples 读出来，形状不对的条目丢掉；没有这一项不报错、是空表', async () => {
    const reply = (body: unknown) => vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 202 })))
    reply({ plan_id: 'p1', state: 'running', examples: [...EXAMPLES, { id: 1, label: 'x' }, { label: 'y' }, null] })
    expect((await createOnboardingExample({ id: 'f', patches: [] })).examples).toEqual(EXAMPLES)
    reply({ plan_id: 'p2', state: 'running' })
    const old = await createOnboardingExample({ id: 'f', patches: [] })
    expect(old.plan_id).toBe('p2')
    expect(old.examples).toEqual([])
  })
})

describe('示例方案按舞台的语言', () => {
  it('请求带上舞台此刻的语言（后端按它写方案的标题与理由）', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ plan_id: 'p1', state: 'running', examples: [] }), { status: 202 }))
    vi.stubGlobal('fetch', fetchMock)
    await createOnboardingExample({ id: 'f', patches: [], locale: 'en-US' })
    const body = JSON.parse(String((fetchMock.mock.calls[0]![1] as RequestInit).body))
    expect(body.locale).toBe('en-US')
  })

  it('备好的方案按语言区分：途中换语言，备好的那份对不上、重请', () => {
    setCurrentProjectId('stage-pj')
    const doc = useDocumentStore.getState().doc
    useDocumentStore.setState({ doc: { ...doc, objects: [{ id: 'p1', type: 'panel', fileId: 'f.pdf', overrides: [] } as never] } })
    const zh = exampleKey('zh-CN')
    const en = exampleKey('en-US')
    expect(zh).not.toBeNull()
    expect(en).not.toBeNull()
    expect(zh).not.toBe(en)
    useDocumentStore.setState({ doc })
    setCurrentProjectId(null)
  })

  it('演示指令中英两套（与第一条示例同一件事）', () => {
    expect(t('onboarding.story.assistant.demoInstruction', { ns: 'dialogs', lng: 'zh-CN' })).toBe('把坐标轴标题改为常规字重')
    expect(t('onboarding.story.assistant.demoInstruction', { ns: 'dialogs', lng: 'en-US' })).toBe('Set the axis titles to regular weight')
  })
})
