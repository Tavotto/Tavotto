/**
 * 回答卡跟着图走（ADR 0245「回答跟着图走」）：图改过 → 注明；色觉 / 印刷尺寸按此刻那一版自己的元素表重算；撤回原样 = 没改过；
 * 更早的回答（不是对话最后一项）与说的不是这张图的主体不动。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal, t } from '@/i18n'
import type { ChangePlan, ChangePlanAnswer } from '@/lib/api'
import { currentStandard, standardKeyOf } from '@/lib/changePlanStandard'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { renderKeyOf, renderRequestIdentity, useRenderStore } from '@/store/renderStore'
import { oldProject } from '@/test/oldProject'
import type { PanelObject, PanelOverride } from '@/types/document'

const { refreshAnswerFacts } = vi.hoisted(() => ({ refreshAnswerFacts: vi.fn() }))
vi.mock('@/lib/api', async (importOriginal) => ({ ...(await importOriginal<typeof import('@/lib/api')>()), refreshAnswerFacts }))

import { TooltipProvider } from '../ui/Tooltip'
import { ChangePlanTurn } from './ChangePlanTranscript'
import { liveChecklistKeys } from './useLiveAnswer'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const BASE: PanelOverride[] = [{ gid: 'ax.title', prop: 'fontsize', value: 9 }]
const EDITED: PanelOverride[] = [{ gid: 'ax.title', prop: 'fontsize', value: 12 }]
const FIT: ChangePlanAnswer = {
  lead: '放进单栏后字只有 4.5 pt。',
  main: { kind: 'fit', target: 'single', width_mm: 178, columns: [{ id: 'single', mm: 89, scale: 0.5, font_pt: 4.5 }], font_pt: 9, limit_pt: 5 },
}
const FRESH = { width_mm: 178, columns: [{ id: 'single', mm: 89, scale: 0.5, font_pt: 6 }], font_pt: 12 }
const CHECKS: ChangePlanAnswer = { lead: '字号偏小。', main: { kind: 'checks', items: [{ label: '字号', value: '9 pt', status: 'warn' }] } }

const entry = (answer: ChangePlanAnswer, over: Partial<PlanEntry> = {}): PlanEntry => {
  const s = useDocumentStore.getState()
  return {
    key: 'a', from: 'assistant', instruction: '放进单栏字够大吗', pj: null, panelId: 'p1', fileId: 'f_p1', source: { fileId: 'f_p1', script: 'fig.py' },
    documentId: s.documentId, loadSeq: s.loadSeq, canvasId: s.activeCanvasId, createdAt: 1, status: 'answered', planId: 'p',
    plan: { id: 'p', version: 1, source: 'assistant', reply: answer.lead, answer, base: { target: 'f_p1', fingerprint: 'fp' }, base_patches: BASE, candidate_patches: BASE, groups: [], unhandled: [], preview: { before: '', after: '' } } as ChangePlan,
    unchecked: {}, drafts: {}, request: { instruction: '放进单栏字够大吗' }, standardKey: standardKeyOf(currentStandard('p1')), comments: [], commentCount: 0, ...over,
  }
}

let host: HTMLDivElement
let root: Root
const onSay = vi.fn()
const show = (e: PlanEntry, live = true) => {
  act(() => useChangePlanStore.setState({ entries: { a: e }, order: ['a'] }))
  act(() => root.render(<TooltipProvider><ChangePlanTurn entry={e} latest={false} live={live} panelId="p1" onSay={onSay} /></TooltipProvider>))
}
const panel = () => useDocumentStore.getState().doc.objects.find((o) => o.id === 'p1') as PanelObject
const edit = (overrides: PanelOverride[]) => act(() => useDocumentStore.getState().commit(literal('改'), (d) => { (d.objects.find((o) => o.id === 'p1') as PanelObject).overrides = overrides }))
/** 这一版自己画好了（`exactPanelRender` 认的那一格） */
const drawn = () => {
  const p = panel()
  const manifest = { stem: 'f', size_mm: [178, 90], elements: [{ gid: `v${p.overrides[0].value}` }] }
  act(() => useRenderStore.setState((s) => ({ byKey: { ...s.byKey, [renderKeyOf(p)]: { status: 'ready', rev: 1, manifest, svg: '<svg/>', stale: false, lastPatches: renderRequestIdentity(p.overrides) } } }) as never))
  return manifest
}
const settle = () => act(async () => { await vi.advanceTimersByTimeAsync(400) })
const changed = () => host.querySelector('[data-answer-changed]')?.getAttribute('data-answer-changed') ?? null

beforeEach(async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  onSay.mockReset()
  refreshAnswerFacts.mockReset().mockResolvedValue(FRESH)
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_live_answer')
  useRenderStore.setState({ byKey: {}, latest: {} } as never)
  useDocumentStore.getState().commit(literal('放入'), (d) => {
    d.objects.push({ id: 'p1', type: 'panel', x: 0, y: 0, w: 80, h: 60, fileId: 'f_p1', fileKind: 'pdf', nativeW: 80, nativeH: 60, script: 'fig.py', overrides: BASE } as PanelObject)
  })
  vi.useFakeTimers()
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
})

it('没改过：不注明、不重算', async () => {
  show(entry(FIT))
  drawn()
  await settle()
  expect(changed()).toBeNull()
  expect(refreshAnswerFacts).not.toHaveBeenCalled()
})

it('印刷尺寸：改过先注明，这一版画好才按它的元素表重算；数据整份换掉；撤回原样就恢复', async () => {
  show(entry(FIT))
  edit(EDITED)
  await settle()
  expect(changed()).toBe('figure')
  expect(refreshAnswerFacts).not.toHaveBeenCalled()
  const man = drawn()
  await settle()
  expect(refreshAnswerFacts).toHaveBeenCalledTimes(1)
  expect(refreshAnswerFacts.mock.calls[0][0]).toMatchObject({ kind: 'fit', elements: man.elements })
  expect(changed()).toBe('figureData')
  expect(host.textContent).toContain('12 pt')
  // 这次没有规范最小字号：旧的那个不留下
  expect(host.textContent).not.toContain(t('changePlan.answer.fit.limit', { ns: 'ai', pt: 5 }))
  // 结论仍是模型原话，一个字不改
  expect(host.textContent).toContain(FIT.lead)
  edit(BASE)
  expect(changed()).toBeNull()
  expect(host.textContent).toContain('9 pt')
})

it('连着改：新一版还在算时留着上一次算的，但不说「已更新」', async () => {
  show(entry(FIT))
  edit(EDITED)
  drawn()
  await settle()
  edit([{ gid: 'ax.title', prop: 'fontsize', value: 14 }])
  expect(changed()).toBe('figure')
  expect(host.textContent).toContain('12 pt')
})

it('重算失败：留着原来的数据，只注明', async () => {
  refreshAnswerFacts.mockRejectedValue(new Error('x'))
  show(entry(FIT))
  edit(EDITED)
  drawn()
  await settle()
  expect(changed()).toBe('figure')
  expect(host.textContent).toContain('9 pt')
})

it('换了出版规范：印刷尺寸重算并注明是规范变了', async () => {
  show(entry(FIT, { standardKey: 'old' }))
  drawn()
  await settle()
  expect(changed()).toBe('standardData')
})

it('换了出版规范但算不出来：照样注明', async () => {
  refreshAnswerFacts.mockResolvedValue(null)
  show(entry(FIT, { standardKey: 'old' }))
  drawn()
  await settle()
  expect(refreshAnswerFacts).toHaveBeenCalledTimes(1)
  expect(changed()).toBe('standard')
  expect(host.textContent).toContain('9 pt')
})

it('又换了一次规范且算不出来：上一套规范算的数不留下', async () => {
  show(entry(FIT, { standardKey: 'old' }))
  drawn()
  await settle()
  expect(host.textContent).toContain('12 pt')
  refreshAnswerFacts.mockResolvedValue(null)
  act(() => useDocumentStore.getState().commit(literal('换规范'), (d) => { d.profile = { id: 'x', journalRef: { id: 'x', catalogRev: 1, retrieved: '2026-12-22', label: 'X' } } }))
  await settle()
  expect(changed()).toBe('standard')
  expect(host.textContent).not.toContain('12 pt')
})

it('清单：只注明；「重新回答」把原来那句问题再发一次', () => {
  show(entry(CHECKS))
  edit(EDITED)
  expect(changed()).toBe('figure')
  act(() => host.querySelector<HTMLElement>('[data-answer-again]')?.click())
  expect(onSay).toHaveBeenCalledWith('放进单栏字够大吗')
})

it('更早的回答是当时的记录；与这张图无关的主体也不注明', () => {
  show(entry(CHECKS), false)
  edit(EDITED)
  expect(changed()).toBeNull()
  show(entry({ lead: '用对数轴。', main: { kind: 'text', text: '跨度大时用。' } }))
  expect(changed()).toBeNull()
})

const LIVE = { measure: 'font', roles: ['legend_text'], goal: { min: 8 } }
const LIST = (over: object[] = []): ChangePlanAnswer => ({
  lead: '三处要改。',
  main: { kind: 'checks', items: [{ label: '图例字号', value: '6 pt', status: 'warn', hint: '提到 8 pt', live: LIVE }, { label: '刻度字号', value: '10 pt', status: 'ok', live: { measure: 'font', roles: ['ticks'] } }, ...(over as { label: string; value: string }[])] },
})
const rows = () => [...host.querySelectorAll('[data-answer-check]')].map((r) => ({ st: r.getAttribute('data-answer-check'), stale: r.hasAttribute('data-answer-check-stale'), text: r.textContent }))

it('检查清单：改好的那行打勾、换成新数值并去掉旧提示；没认领的行变淡；撤回原样全部恢复', async () => {
  refreshAnswerFacts.mockResolvedValue({ rows: [{ value: '8 pt', ok: true }, {}, null] })
  show(entry(LIST([{ label: '图例位置', value: '右上', status: 'warn' }])))
  edit(EDITED)
  const man = drawn()
  await settle()
  expect(refreshAnswerFacts.mock.calls[0][0]).toMatchObject({ kind: 'checks', elements: man.elements, standard: currentStandard('p1'), rows: [{ live: LIVE, value: '6 pt', status: 'warn' }, { value: '10 pt' }, { value: '右上' }] })
  expect(changed()).toBe('figureChecks')
  expect(rows()).toEqual([
    { st: 'ok', stale: false, text: '图例字号8 pt' },
    { st: 'ok', stale: false, text: '刻度字号10 pt' },
    { st: 'warn', stale: true, text: '图例位置右上' },
  ])
  edit(BASE)
  expect(changed()).toBeNull()
  expect(rows()[0]).toEqual({ st: 'warn', stale: false, text: '图例字号6 pt提到 8 pt' })
})

it('检查清单：全部核过就说数据已更新；没有判据的只换数值、不下判定；还没改到位的提示留着；改坏了标成不符合', async () => {
  refreshAnswerFacts.mockResolvedValue({ rows: [{ value: '7 pt', ok: false }, { value: '5 pt', ok: false }, { value: '100 × 80 mm' }] })
  show(entry(LIST([{ label: '图宽', value: '120 mm', status: 'warn', hint: '按目标期刊核对', live: { measure: 'width' } }])))
  edit(EDITED)
  drawn()
  await settle()
  expect(changed()).toBe('figureData')
  expect(rows().map((r) => [r.st, r.text])).toEqual([['warn', '图例字号7 pt提到 8 pt'], ['fail', '刻度字号5 pt'], ['none', '图宽100 × 80 mm']])
})

it('检查清单：后面接了别的卡也继续跟；每张图只跟最近的一份，没有可核对行的不算', () => {
  const a = entry(LIST(), { key: 'a' })
  const plan = { ...entry(LIST(), { key: 'b' }), status: 'applied' } as PlanEntry
  const broken = entry({ lead: '坏', main: { kind: 'checks', items: null } } as never, { key: 'c' })
  expect([...liveChecklistKeys([a, plan, entry(CHECKS, { key: 'd' }), broken])]).toEqual(['a'])
  expect([...liveChecklistKeys([a, entry(LIST(), { key: 'e' }), entry(LIST(), { key: 'f', panelId: 'p2' })])]).toEqual(['e', 'f'])
})

it('检查清单：只换规范——全部能核才换数据，有核不了的行就整份照旧、注明按原规范', async () => {
  const judged = { label: '图例字号', value: '6 pt', status: 'fail', live: { measure: 'font', goal: { standard: true } } }
  const list = (extra: object[]) => ({ lead: '低于要求。', main: { kind: 'checks', items: [judged, ...extra] } }) as ChangePlanAnswer
  for (const [extra, rowsOut, want, st] of [
    [[], [{ value: '6 pt', ok: true }], 'standardData', 'ok'],
    [[{ label: '图例位置', value: '右上' }], [{ value: '6 pt', ok: true }, null], 'standard', 'fail'],
  ] as const) {
    refreshAnswerFacts.mockResolvedValue({ rows: rowsOut })
    show(entry(list([...extra]), { standardKey: '别的规范' }))
    drawn()
    await settle()
    expect(changed()).toBe(want)
    expect(rows()[0]).toMatchObject({ st, stale: false })
  }
})
