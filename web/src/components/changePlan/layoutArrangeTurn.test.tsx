/** 画布回合的画法（ADR 0235）：回答、待办（figure 可勾 / layout 只是一行）、选择题、超出上限一句、失败一句。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { LayoutArrangeResult } from '@/lib/api'
import { useLayoutArrangeStore, type ArrangeTurn } from '@/store/layoutArrangeStore'
import { cp } from './changePlanModel'
import { LayoutArrangeTurn, layoutText, outcomeKey } from './LayoutArrangeTurn'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}

let root: Root
let host: HTMLDivElement
const plan = (over: Partial<LayoutArrangeResult> = {}): LayoutArrangeResult => ({ intent: 'question', reply: '建议如下', todos: [], edits: [], over_limit: 0, unhandled: [], refs: {}, ...over })
const turn = (over: Partial<ArrangeTurn> = {}): ArrangeTurn => ({ key: 't1', instruction: '怎么排', createdAt: 1, documentId: 'd', loadSeq: 0, canvasId: 'c', status: 'ready', fanned: false, unchecked: {}, scope: [], plan: plan(), ...over })
const show = async (t: ArrangeTurn) => {
  useLayoutArrangeStore.setState({ turns: { [t.key]: t }, order: [t.key] })
  await act(async () => root.render(<LayoutArrangeTurn turn={t} />))
}
const q = (sel: string) => host.querySelector<HTMLElement>(sel)

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('实际版面一句（按求解结果，不按模型的话）', () => {
  it('排好后在回答下面说一句；主图贴哪边、占几格、没有主图各一种说法', async () => {
    const layout = { rows: 2, cols: 4, main: { label: 'a', span: [2, 2] as [number, number], side: 'left' as const } }
    await show(turn({ arranged: 'applied', layout }))
    expect(q('[data-layout-arrange-layout]')!.textContent).toBe('实际版面为 2 行 4 列，主图（图 a）占 2 行 2 列，位于左侧。')
    expect(layoutText({ rows: 2, cols: 2, main: { label: 'a', span: [1, 2], side: 'top' } })).toBe('实际版面为 2 行 2 列，主图（图 a）占 1 行 2 列，位于上方。')
    expect(layoutText({ rows: 3, cols: 3, main: { label: 'b', span: [1, 1], side: null } })).toBe('实际版面为 3 行 3 列，主图（图 b）占 1 行 1 列。')
    expect(layoutText({ rows: 1, cols: 3 })).toBe('实际版面为 1 行 3 列。')
  })
  it('没排（没授权 / 过期）：不说版面', async () => {
    const layout = { rows: 1, cols: 2 }
    await show(turn({ arranged: 'not_licensed', layout }))
    expect(q('[data-layout-arrange-layout]')).toBeNull()
    await show(turn({}))
    expect(q('[data-layout-arrange-layout]')).toBeNull()
  })
})

describe('画布回合', () => {
  it('回答 + 待办：figure 待办有勾选框与「按勾选的修改」，layout 待办只是一行', async () => {
    await show(turn({ plan: plan({ todos: [{ label: '统一字号', kind: 'figure', panel_id: 'a', instruction: 'x' }, { label: 'B 放第一行', kind: 'layout' }] }) }))
    expect(q('[data-layout-arrange-result]')!.textContent).toContain('建议如下')
    expect(host.querySelectorAll('[data-layout-arrange-todo] input[type=checkbox]')).toHaveLength(1)
    expect(q('[data-layout-arrange-todo="1"]')!.getAttribute('data-todo-kind')).toBe('layout')
    expect(q('[data-layout-arrange-apply]')!.textContent).toBe(cp('canvas.applyTodos', { count: 1 }))
  })
  it('只有 layout 待办：没有「按勾选的修改」', async () => {
    await show(turn({ plan: plan({ todos: [{ label: 'B 放第一行', kind: 'layout' }] }) }))
    expect(q('[data-layout-arrange-apply]')).toBeNull()
  })
  it('选择题：问题 + 选项；点过的不再给', async () => {
    const t = turn({ plan: plan({ choices: [{ question: '谁是主结果？', options: ['A', 'B'] }] }) })
    await show(t)
    expect(host.querySelectorAll('[data-layout-arrange-choice]')).toHaveLength(2)
    await show({ ...t, chosen: 'A' })
    expect(q('[data-layout-arrange-choices]')).toBeNull()
  })
  it('超出上限一句；失败一句；生成中是思考行', async () => {
    await show(turn({ plan: plan({ over_limit: 3 }) }))
    expect(q('[data-layout-arrange-over-limit]')!.textContent).toBe(cp('canvas.overLimit', { count: 3 }))
    await show(turn({ status: 'failed', plan: undefined, failure: { code: 'change_plan_no_connection' } }))
    expect(q('[data-layout-arrange-failed]')!.textContent!.length).toBeGreaterThan(0)
    await show(turn({ status: 'generating', plan: undefined }))
    expect(q('[data-layout-arrange-thinking]')).toBeTruthy()
  })
  it('生成期间排版变动（arranged = stale）：给一句再发一次；没有时不出现', async () => {
    await show(turn({ arranged: 'stale' }))
    expect(q('[data-layout-arrange-stale]')!.textContent).toBe(cp('canvas.arrangeStale'))
    await show(turn({ arranged: 'applied' }))
    expect(q('[data-layout-arrange-stale]')).toBeNull()
  })
})

describe('这一轮的结果一句（没排的原因 / 排了没变）', () => {
  const intent = { order: [], compare: [], emphasis: null, rationale: '按位置排' }
  const refs = { P1: 'a', P2: 'b' }
  const note = () => q('[data-layout-arrange-outcome]')?.textContent ?? null
  const cases: [string, Partial<ArrangeTurn>, string | null, string | null][] = [
    ['出了选择题', { plan: plan({ intent: 'arrange', refs, choices: [{ question: '谁是主图？', options: ['P1', '按位置排'] }] }) }, 'choices', '请从以下选项中选择一种排列方式，确认后将按所选方式完成排版。'],
    ['判成了修改', { plan: plan({ intent: 'edit', refs, edits: [{ ref: 'P1', panel_id: 'a', instruction: 'x' }] }) }, 'edit', '本次请求已作为图内容修改处理，版面保持不变。'],
    ['没有授权', { plan: plan({ intent: 'arrange', refs, layout_intent: intent }), arranged: 'not_licensed' }, 'notLicensed', '排版功能需开通 Pro，本次仅提供排版建议。'],
    ['另一次排版在进行', { plan: plan({ intent: 'arrange', refs, layout_intent: intent }), arranged: 'busy' }, 'busy', '当前已有排版任务正在进行，请稍候再试。'],
    ['没排成', { plan: plan({ intent: 'arrange', refs, layout_intent: intent }), arranged: 'failed' }, 'failed', '排版未能完成，请稍后重试。'],
    ['排了但没变', { plan: plan({ intent: 'arrange', refs, layout_intent: intent }), arranged: 'applied', unchanged: true, layout: { rows: 1, cols: 2 } }, 'unchanged', '排版已完成，各图的位置与大小均与原先一致。'],
  ]
  for (const [name, over, key, text] of cases) {
    it(`${name}：说一句`, async () => {
      const t = turn(over)
      expect(outcomeKey(t)).toBe(key)
      await show(t)
      expect(note()).toBe(text)
      expect(q('[data-layout-arrange-layout]')).toBeNull() // 与「实际版面」那句不同时出现
    })
  }
  it('按位置兜底排好：版面变了说「实际版面为 …」（无主图），没变说 unchanged', async () => {
    const t = turn({ plan: plan({ intent: 'arrange', refs }), arranged: 'applied', layout: { rows: 1, cols: 2 } })
    await show(t)
    expect(q('[data-layout-arrange-layout]')!.textContent).toBe('实际版面为 1 行 2 列。')
    expect(note()).toBeNull()
    await show({ ...t, unchanged: true })
    expect(q('[data-layout-arrange-layout]')).toBeNull()
    expect(note()).toBe('排版已完成，各图的位置与大小均与原先一致。')
  })
  it('真正的提问、意图缺失 / 被丢弃（会按位置排）：不出结果句', async () => {
    expect(outcomeKey(turn({ plan: plan({ intent: 'question', refs }) }))).toBeNull()
    expect(outcomeKey(turn({ plan: plan({ intent: 'arrange', refs, intent_dropped: 'intent_no_rationale' }) }))).toBeNull()
    expect(outcomeKey(turn({ plan: plan({ intent: 'arrange', refs }) }))).toBeNull()
    await show(turn({ plan: plan({ intent: 'question', refs }) }))
    expect(note()).toBeNull()
  })
  it('排好了且位置变了 / 正在排 / 版面已变 / 选择题点过：不另说（已有「实际版面」或别的句子）', async () => {
    const ok = plan({ intent: 'arrange', refs, layout_intent: intent })
    expect(outcomeKey(turn({ plan: ok, arranged: 'applied', layout: { rows: 1, cols: 2 } }))).toBeNull()
    expect(outcomeKey(turn({ plan: ok }))).toBeNull()
    expect(outcomeKey(turn({ plan: ok, arranged: 'stale' }))).toBeNull()
    expect(outcomeKey(turn({ plan: plan({ intent: 'arrange', refs, choices: [{ question: 'q', options: ['a', 'b'] }] }), chosen: 'a' }))).toBeNull()
    await show(turn({ plan: ok, arranged: 'applied', layout: { rows: 1, cols: 2 } }))
    expect(note()).toBeNull()
    expect(q('[data-layout-arrange-layout]')!.textContent).toBe('实际版面为 1 行 2 列。')
  })
})
