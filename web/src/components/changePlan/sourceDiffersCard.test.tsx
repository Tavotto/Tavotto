/**
 * 基线核对没过（`change_plan_source_differs`）：方案卡位置给选择卡，而不是一行报错。
 * 一句话 + 并排两张图 + 两个选项；「按脚本当前输出修改」= 同一份请求带着后端回的那一对摘要再发（只发一次）；
 * 「我已运行脚本，重新检查」= 不代跑脚本，同一份请求（不带确认）再发一次重走基线核对。图片在 jsdom 里不加载，只看结构与地址。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { ReviewComment } from '@/lib/api'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { useScriptRunStore } from '@/store/scriptRunStore'
import { emptyProject, type PanelObject } from '@/types/document'

vi.mock('@/hooks/useVariantPng', () => ({ useVariantPng: () => ({ url: null, loading: false, approximate: false }), variantNeedsRender: () => false }))
vi.mock('@/hooks/useRuntimePreview', () => ({ useRuntimePreview: () => ({ url: null, exact: false }) }))
const createPlan = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createChangePlan: (...a: unknown[]) => createPlan(...a),
  getChangePlan: () => new Promise(() => undefined),
  discardChangePlan: () => Promise.resolve(),
}))

import { TooltipProvider } from '../ui/Tooltip'
import { ChangePlanTranscript } from './ChangePlanTranscript'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const COMMENTS: ReviewComment[] = [
  { id: 'c1', v: 1, anchor: { kind: 'overall' }, author: '林悦', text: '去掉背景横线', resolved: false, created_at: '2026-12-07T10:00:00+08:00', replies: [] },
]
const PAIR = { file: 'a'.repeat(16), script: 'b'.repeat(16) }
const entry = (key = 'r1'): PlanEntry => {
  const s = useDocumentStore.getState()
  return {
    key,
    pj: null,
    planId: 'f'.repeat(24),
    panelId: 'p1',
    fileId: 'f_p1',
    source: { fileId: 'f_p1', script: 'fig.py' },
    documentId: s.documentId,
    loadSeq: s.loadSeq,
    canvasId: s.activeCanvasId,
    createdAt: 1,
    status: 'failed',
    failure: { code: 'change_plan_source_differs', params: { ...PAIR, script_name: 'fig.py' } },
    unchecked: {},
    drafts: {},
    request: { comments: COMMENTS },
    comments: COMMENTS,
    commentCount: 1,
  }
}

let host: HTMLDivElement
let root: Root
const q = (sel: string) => document.body.querySelector<HTMLElement>(sel)
const show = async () => {
  act(() => useChangePlanStore.setState({ entries: { r1: entry() }, order: ['r1'], dialogKey: null }))
  await act(async () => root.render(<TooltipProvider><ChangePlanTranscript panelId="p1" /></TooltipProvider>))
}

beforeEach(async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  createPlan.mockReset().mockResolvedValue({ plan_id: 'e'.repeat(24), state: 'running' })
  useChangePlanStore.setState({ entries: {}, order: [], dialogKey: null })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_source_differs')
  useDocumentStore.getState().commit(literal('放入'), (d) => {
    d.objects.push({ id: 'p1', type: 'panel', x: 0, y: 0, w: 80, h: 60, fileId: 'f_p1', fileKind: 'pdf', nativeW: 80, nativeH: 60, script: 'fig.py', overrides: [] } as PanelObject)
  })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

it('选择卡：一句话、并排两张图（图文件 / 脚本输出）、两个选项；没有通用的失败动作按钮，也没有带底色的状态块', async () => {
  await show()
  const card = q('[data-change-plan-code="change_plan_source_differs"]')!
  expect(card).toBeTruthy()
  expect(card.textContent).toContain('图文件与脚本当前的输出不一致')
  const imgs = [...card.querySelectorAll('img')].map((i) => i.getAttribute('src') ?? '')
  expect(imgs).toHaveLength(2)
  expect(imgs[0]).toContain(`/api/change-plans/${'f'.repeat(24)}/file.png`)
  expect(imgs[1]).toContain(`/api/change-plans/${'f'.repeat(24)}/script.png`)
  expect(q('[data-source-differs-use-script]')?.textContent).toBe('按脚本当前输出修改')
  expect(q('[data-source-differs-recheck]')?.textContent).toBe('我已运行脚本，重新检查')
  // 解释放 title，不在卡面上堆字
  expect(q('[data-source-differs-use-script]')?.getAttribute('title')).toBeTruthy()
  expect(card.querySelector('[data-change-plan-failed-action]')).toBeNull()
  expect(card.className).not.toMatch(/bg-(warn|danger|amber|yellow)|border-l-/)
})

it('「按脚本当前输出修改」：同一份请求带着那一对摘要再发一次', async () => {
  await show()
  await act(async () => q('[data-source-differs-use-script]')!.click())
  expect(createPlan).toHaveBeenCalledTimes(1)
  const body = createPlan.mock.calls[0][0]
  expect(body).toMatchObject({ source: 'review', id: 'f_p1', accept_source_differs: PAIR })
  // 旧的选择卡换成了新一份请求的卡
  expect(q('[data-change-plan-code="change_plan_source_differs"]')).toBeNull()
})

it('「我已运行脚本，重新检查」：不代跑脚本，同一份请求（不带确认）再发一次', async () => {
  const run = vi.fn().mockResolvedValue(undefined)
  useScriptRunStore.setState({ run: run as never })
  await show()
  await act(async () => q('[data-source-differs-recheck]')!.click())
  expect(run).not.toHaveBeenCalled()
  expect(createPlan).toHaveBeenCalledTimes(1)
  expect(createPlan.mock.calls[0][0]).toMatchObject({ source: 'review', id: 'f_p1' })
  expect(createPlan.mock.calls[0][0]).not.toHaveProperty('accept_source_differs')
})

it('重新检查后仍对不上：照常再出选择卡', async () => {
  await show()
  await act(async () => q('[data-source-differs-recheck]')!.click())
  act(() =>
    useChangePlanStore.setState((s) => {
      const key = Object.keys(s.entries)[0]
      return { entries: { ...s.entries, [key]: { ...s.entries[key], status: 'failed', failure: { code: 'change_plan_source_differs', params: { file: 'a'.repeat(16), script: 'b'.repeat(16), script_name: 'fig.py' } } } } }
    }),
  )
  expect(q('[data-change-plan-code="change_plan_source_differs"]')).toBeTruthy()
})

it('收起：不发请求', async () => {
  await show()
  await act(async () => q('[data-change-plan-dismiss]')!.click())
  expect(createPlan).not.toHaveBeenCalled()
  expect(q('[data-change-plan-code="change_plan_source_differs"]')).toBeNull()
})
