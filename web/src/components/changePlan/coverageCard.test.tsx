/**
 * 批量改动的覆盖率卡（ADR 0206 修订 2026-12-15）：方案带 `coverage` 时用一行说「N 处中已改 M 处」，没全达到时在已应用后给「剩下的改脚本来做」；
 * 全达到说「全部已改」；追问用的上一轮带「核对：」数字行；几百条改动不撑大卡片、清单只列前几行。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { ChangePlan } from '@/lib/api'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { type PanelObject } from '@/types/document'

vi.mock('@/hooks/useVariantPng', () => ({ useVariantPng: () => ({ url: null, loading: false, approximate: false }), variantNeedsRender: () => false }))
vi.mock('@/hooks/useRuntimePreview', () => ({ useRuntimePreview: () => ({ url: null, exact: false }) }))
const previewSnapshot = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  enginePreviewPngSnapshot: (...a: unknown[]) => previewSnapshot(...a),
}))
const connectAi = vi.fn()
vi.mock('@/store/connectAiStore', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/connectAiStore')>()),
  requestConnectAi: (...a: unknown[]) => connectAi(...a),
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

import { ChangeList } from './ChangeList'
import { coverageLine, coverageOf, coverageShort, type GroupView } from './changePlanModel'
import { checkLines, planReply } from '@/lib/previousTurn'
import { setLocale } from '@/i18n'
import { oldProject } from '@/test/oldProject'

const BASE = [{ gid: 'ax.title', prop: 'fontsize', value: 9 }]
const COV = (over: Partial<NonNullable<ChangePlan['coverage']>[number]> = {}) => ({ comment_id: 'a1', prop: 'fontsize', value: 7, matched: 62, reached: 11, ...over })
const PLAN_C = (coverage?: ChangePlan['coverage']): ChangePlan => ({
  id: 'p1',
  version: 1,
  source: 'assistant',
  base: { target: 'f_p1', fingerprint: 'fp' },
  base_patches: BASE,
  candidate_patches: [{ gid: 'ax.title', prop: 'fontsize', value: 7 }],
  groups: [
    {
      key: 'g1',
      label: '所有的字体都改为7pt大小',
      comment_id: 'a1',
      atomic: false,
      changes: [{ target_gid: 'ax.title', prop: 'fontsize', before: 9, after: 7, patch: { gid: 'ax.title', prop: 'fontsize', value: 7 } }],
      boxes: { before: [{ gid: 'ax.title', box: [0.1, 0.1, 0.2, 0.2] }], after: [{ gid: 'ax.title', box: [0.1, 0.1, 0.2, 0.2] }] },
    },
  ],
  unhandled: [],
  ...(coverage ? { coverage } : {}),
  preview: { before: '/b.png', after: '/a.png' },
})

const entry = (key: string, over: Partial<PlanEntry> = {}): PlanEntry => {
  const s = useDocumentStore.getState()
  return {
    key,
    pj: null,
    panelId: 'p1',
    fileId: 'f_p1',
    source: { fileId: 'f_p1', script: 'fig.py' },
    documentId: s.documentId,
    loadSeq: s.loadSeq,
    canvasId: s.activeCanvasId,
    createdAt: 1,
    status: 'ready',
    from: 'assistant',
    instruction: '所有的字体都改为7pt大小',
    plan: PLAN_C([COV()]),
    beforeSrc: '/b.png',
    afterSrc: '/a.png',
    unchecked: {},
    drafts: {},
    request: { instruction: '所有的字体都改为7pt大小' },
    comments: [],
    commentCount: 0,
    ...over,
  }
}
const put = (...es: PlanEntry[]) =>
  act(() => useChangePlanStore.setState({ entries: Object.fromEntries(es.map((e) => [e.key, e])), order: es.map((e) => e.key), dialogKey: null }))

let host: HTMLDivElement
let root: Root
const render = (el: React.ReactNode) => act(() => root.render(<TooltipProvider>{el}</TooltipProvider>))
const q = (sel: string) => document.body.querySelector<HTMLElement>(sel)
const run = vi.fn()
const applied = { status: 'applied' as const, appliedPatches: BASE }

beforeEach(async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  run.mockReset().mockResolvedValue(true)
  previewSnapshot.mockReset()
  useChangePlanStore.setState({ entries: {}, order: [], dialogKey: null, runScript: run as never })
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_coverage')
  useDocumentStore.getState().commit(literal('放入'), (d) => {
    d.objects.push({ id: 'p1', type: 'panel', x: 0, y: 0, w: 80, h: 60, fileId: 'f_p1', fileKind: 'pdf', nativeW: 80, nativeH: 60, script: 'fig.py', overrides: BASE } as PanelObject)
  })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

it('部分达到：一行替换原来的摘要句（待确认时没有「改脚本」链接）', async () => {
  await put(entry('a'))
  await render(<ChangePlanTranscript panelId="p1" />)
  const card = q('[data-change-plan-card="ready"]')!
  expect(card.textContent).toContain('已将 11 处文字改为 7 pt，另有 51 处未能改到。')
  expect(card.textContent).not.toContain('改了')
  expect(q('[data-change-plan-run-script]')).toBeNull()
})

it('部分达到且已应用：同一句后面接「剩下的改脚本来做 ›」，点了走 runScript；用过一次就不再出现', async () => {
  await put(entry('a', applied))
  await render(<ChangePlanTranscript panelId="p1" />)
  const link = q('[data-change-plan-card="applied"] [data-change-plan-run-script]')!
  // 部分达到：不用表示成功的绿勾
  expect(q('[data-change-plan-card="applied"] svg.text-ok')).toBeNull()
  expect(link.closest('p')!.textContent).toBe('已将 11 处文字改为 7 pt，另有 51 处未能改到。 剩下的改脚本来做 ›')
  await act(async () => link.click())
  expect(run).toHaveBeenCalledWith('a')
  await put(entry('a', { ...applied, scriptStarted: true }))
  expect(q('[data-change-plan-run-script]')).toBeNull()
})

it('全部达到：说「全部已改」，没有改脚本的链接', async () => {
  await put(entry('a', { ...applied, plan: PLAN_C([COV({ reached: 62 })]) }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(q('[data-change-plan-card="applied"] p')!.textContent).toContain('62 处文字已全部改为 7 pt。')
  expect(q('[data-change-plan-card="applied"] svg.text-ok')).toBeTruthy() // 全部达到才是绿勾
  expect(q('[data-change-plan-run-script]')).toBeNull()
})

it('没有批量规则：卡片原样（改了 N 处）', async () => {
  await put(entry('a', { plan: PLAN_C() }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(q('[data-change-plan-card="ready"]')!.textContent).toContain('改了 1 处')
})

it('说法：字号 7 pt、字体名原样、别的属性用通用句、多条规则合计；取消勾选过的组不再适用', () => {
  const e = (cov: ChangePlan['coverage'], over: Partial<PlanEntry> = {}) => entry('x', { plan: PLAN_C(cov), ...over })
  expect(coverageLine(e([COV({ value: 6.5 })]))).toBe('已将 11 处文字改为 6.5 pt，另有 51 处未能改到。')
  expect(coverageLine(e([COV({ prop: 'fontfamily', value: 'Arial', reached: 62 })]))).toBe('62 处文字已全部改为 Arial。')
  expect(coverageLine(e([COV({ prop: 'tick_fontsize', reached: 62 })]))).toBe('62 处文字已全部改为 7 pt。')
  expect(coverageLine(e([COV({ prop: 'linewidth', value: 1.5, matched: 18, reached: 12 })]))).toBe('已将 12 处元素改到位，另有 6 处未能改到。')
  expect(coverageLine(e([COV({ prop: 'linewidth', matched: 3, reached: 3 })]))).toBe('3 处元素已全部改到位。')
  const two = e([COV({ matched: 10, reached: 10 }), COV({ prop: 'fontfamily', value: 'Arial', matched: 5, reached: 2 })])
  expect(coverageOf(two)).toEqual({ matched: 15, reached: 12 })
  expect(coverageLine(two)).toBe('已将 12 处元素改到位，另有 3 处未能改到。')
  expect(coverageShort(two)).toBe(true)
  expect(coverageShort(e([COV({ reached: 62 })]))).toBe(false)
  expect(coverageLine(e([COV()], { unchecked: { g1: true } }))).toBeNull()
  expect(coverageLine(e(undefined))).toBeNull()
  expect(coverageLine(e([COV({ matched: 0, reached: 0 })]))).toBeNull()
})

it('英文：自然的说法与单复数', async () => {
  await setLocale('en-US')
  const e = (cov: ChangePlan['coverage']) => entry('x', { plan: PLAN_C(cov) })
  expect(coverageLine(e([COV()]))).toBe('11 text items are set to 7 pt; the other 51 could not be changed.')
  expect(coverageLine(e([COV({ reached: 62 })]))).toBe('All 62 text items are set to 7 pt.')
  expect(coverageLine(e([COV({ matched: 1, reached: 1 })]))).toBe('The text item is set to 7 pt.')
  expect(coverageLine(e([COV({ prop: 'linewidth', matched: 18, reached: 12 })]))).toBe('12 elements are updated; the other 6 could not be changed.')
  expect(coverageLine(e([COV({ prop: 'linewidth', matched: 18, reached: 18 })]))).toBe('All 18 elements are updated.')
})

it('追问：上一轮多一行「核对：」，只有属性名与数字，不含图内文字', () => {
  expect(checkLines(PLAN_C([COV()]))).toEqual(['核对（已应用）：fontsize → 7：共 62 处，已达到 11 处'])
  expect(checkLines(PLAN_C())).toEqual(['核对（已应用）：共改了 1 处'])
  expect(checkLines({ ...PLAN_C(), groups: [] })).toEqual([])
  const text = planReply({ plan: PLAN_C([COV()]), status: 'applied' })
  expect(text).toContain('核对（已应用）：fontsize → 7：共 62 处，已达到 11 处')
  // 字体名这类字符串目标值不进核对行
  expect(checkLines(PLAN_C([COV({ prop: 'fontfamily', value: 'Arial' })]))[0]).toBe('核对（已应用）：fontfamily：共 62 处，已达到 11 处')
})

it('追问：核对行先写方案此刻的状态，没应用 / 撤销过的不说成图上的结果（Codex P2）', () => {
  const p = PLAN_C([COV()])
  expect(checkLines(p, 'ready')[0]).toMatch(/^核对（方案还没有应用，图还没有改；以下是方案预览中的结果）：fontsize → 7：共 62 处/)
  expect(checkLines(p, 'discarded')).toEqual(['核对：这版方案已放弃或已撤销，图没有按它改。'])
  expect(checkLines(p, 'stale')).toEqual(['核对：这版方案已不适用（原图改过了），图没有按它改。'])
  // 只应用了部分组：整份方案的覆盖率不适用
  expect(checkLines(p, 'applied', true)).toEqual(['核对（已应用）：只应用了方案中的部分修改'])
  // 存着的是「已应用」，但有效状态（⌘Z 撤回过）是待确认：按调用方给的有效状态写
  expect(planReply({ plan: p, status: 'applied' }, 'ready')).toContain('方案还没有应用')
  expect(planReply({ plan: p, status: 'applied', unchecked: { g1: true } })).toContain('只应用了方案中的部分修改')
})

it('几百条改动：清单只列前几行、其余折成「还有 N 处」；卡片只多一句话', async () => {
  const lines = Array.from({ length: 300 }, (_, i) => ({ label: `文字 ${i}`, after: { text: '7' } }))
  const g = { key: 'g1', summary: '所有的字体都改为7pt大小', reviewers: [], commentNumbers: [], fromNote: false, boxes: Array.from({ length: 200 }, () => ({ after: [0, 0, 0.1, 0.1] as [number, number, number, number] })), lines } as unknown as GroupView
  await render(<ChangeList groups={[g]} unhandled={[]} unchecked={{}} onToggle={() => {}} activeId={null} onActive={() => {}} />)
  expect(document.body.querySelectorAll('[data-change-line]').length).toBe(4)
  expect(q('[data-change-more]')!.textContent).toContain('296')
})
