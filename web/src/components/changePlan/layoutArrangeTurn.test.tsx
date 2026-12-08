/** 画布回合的画法（ADR 0235）：回答、待办（figure 可勾 / layout 只是一行）、选择题、超出上限一句、失败一句。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { LayoutArrangeResult } from '@/lib/api'
import { useLayoutArrangeStore, type ArrangeTurn } from '@/store/layoutArrangeStore'
import { cp } from './changePlanModel'
import { LayoutArrangeTurn } from './LayoutArrangeTurn'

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
