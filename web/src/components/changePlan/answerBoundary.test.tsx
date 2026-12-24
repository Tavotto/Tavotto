/** 一张回答卡画的时候抛错：只有它退回等价的文字，旁边的回答与整个界面都在；换一份回答再画卡片（ADR 0245 第三节）。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ChangePlan, ChangePlanAnswer } from '@/lib/api'
import type { PlanEntry } from '@/store/changePlanStore'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { TooltipProvider } from '../ui/Tooltip'
import { ChangePlanTurn } from './ChangePlanTranscript'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const GOOD: ChangePlanAnswer = { lead: '字号偏小。', main: { kind: 'checks', items: [{ label: '字号', value: '5 pt' }] } }
// 形状不对的数据：`items` 不是列表，`.map` 当场抛错
const BAD = { lead: '字号偏小。', main: { kind: 'checks', items: null } } as unknown as ChangePlanAnswer

const entry = (key: string, answer: ChangePlanAnswer, planId = key): PlanEntry => ({
  key, from: 'assistant', instruction: '字号够吗', pj: null, panelId: 'p1', fileId: 'f1', source: { fileId: 'f1', script: 'fig.py' },
  documentId: 'd', loadSeq: 0, canvasId: 'c', createdAt: 1, status: 'answered', planId,
  plan: { id: planId, version: 1, source: 'assistant', reply: '文字版：字号 5 pt', answer, base: { target: 'f1', fingerprint: 'fp' }, base_patches: [], candidate_patches: [], groups: [], unhandled: [], preview: { before: '', after: '' } } as ChangePlan,
  unchecked: {}, drafts: {}, request: { instruction: '字号够吗' }, comments: [], commentCount: 0,
})

let host: HTMLDivElement
let root: Root
const show = (...entries: PlanEntry[]) =>
  act(() =>
    root.render(
      <ErrorBoundary>
        <TooltipProvider>
          {entries.map((e) => <ChangePlanTurn key={e.key} entry={e} latest={false} panelId="p1" />)}
        </TooltipProvider>
      </ErrorBoundary>,
    ),
  )
beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.restoreAllMocks()
})

it('only the broken card falls back to its text; the other answer and the app stay', () => {
  show(entry('a', BAD), entry('b', GOOD))
  expect(host.querySelector('[data-crash-screen]')).toBeNull()
  expect(host.querySelectorAll('[data-change-plan-reply]')).toHaveLength(2)
  expect(host.textContent).toContain('文字版：字号 5 pt')
  expect(host.querySelectorAll('[data-answer-blocks="checks"]')).toHaveLength(1)
})

it('a new answer in the same place is drawn as a card again', () => {
  show(entry('a', BAD, 'p1'))
  expect(host.querySelector('[data-answer-blocks]')).toBeNull()
  show(entry('a', GOOD, 'p2'))
  expect(host.querySelector('[data-answer-blocks="checks"]')).not.toBeNull()
  expect(host.textContent).not.toContain('文字版')
})
