/** 扇出的一批：顶上画用户在整张画布上说的那句话（BatchGroup）；画布回合还在对话里时不重复；审阅来源的批不画。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useLayoutArrangeStore } from '@/store/layoutArrangeStore'
import { BatchGroup } from './BatchGroup'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement
const entry = (key: string, from: 'assistant' | 'review', req: Record<string, unknown>): PlanEntry =>
  ({ key, from, panelId: key, status: 'generating', instruction: `改写-${key}`, createdAt: 1, comments: [], request: { batch: 'b1', ...req }, documentId: 'd', loadSeq: 0, canvasId: 'c' }) as unknown as PlanEntry
const seed = (from: 'assistant' | 'review', req: Record<string, unknown>) => {
  const es = [entry('k1', from, req), entry('k2', from, req)]
  useChangePlanStore.setState({ entries: Object.fromEntries(es.map((e) => [e.key, e])), order: es.map((e) => e.key) } as never)
}
const show = async () => {
  await act(async () => root.render(<BatchGroup batch="b1" keys={['k1', 'k2']} />))
}
const bubbles = () => Array.from(host.querySelectorAll('[data-change-plan-user]')).map((b) => b.textContent)

beforeEach(() => {
  useChangePlanStore.getState().clear()
  useLayoutArrangeStore.getState().clear()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('BatchGroup 的用户气泡', () => {
  it('助手来源 + canvasInstruction：顶上一条用户气泡，是整张画布上的原话（不是发给某张图的改写）', async () => {
    seed('assistant', { canvasInstruction: '统一这几张图' })
    await show()
    expect(bubbles()).toEqual(['统一这几张图'])
  })
  it('画布回合还在对话里：不重复画', async () => {
    seed('assistant', { canvasInstruction: '统一这几张图' })
    useLayoutArrangeStore.setState({ turns: { t: { key: 't', instruction: '统一这几张图', fanned: true } as never }, order: ['t'] })
    await show()
    expect(bubbles()).toEqual([])
  })
  it('没有 canvasInstruction（单图助手 / 审阅来源的批）：不画', async () => {
    seed('assistant', {})
    await show()
    expect(bubbles()).toEqual([])
    seed('review', { canvasInstruction: '不该出现' })
    await show()
    expect(bubbles()).toEqual([])
  })
})
