/**
 * 方案卡失败 / 为空时点「收起」：只去掉那一张卡，对话里别的内容（更早的消息、别的方案卡）必须原样留着。
 * 判据的主语：量的是点击之后转录里还剩哪些回合（data-ai-user / data-change-plan-turn），不是空态有没有出现。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { createDraftBackend } from '@/test/aiDraftBackend'
import { setCurrentProjectId } from '@/lib/session'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { useAiStore, type AiSession } from '@/store/aiStore'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useLayoutArrangeStore } from '@/store/layoutArrangeStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchAiHistory: vi.fn(async () => ({ sessions: [], total: 0 })),
  discardChangePlan: vi.fn(async () => ({ discarded: true })),
}))

Element.prototype.scrollIntoView ??= function scrollIntoView() {}
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const be = createDraftBackend()
globalThis.fetch = (async (url: unknown, init?: RequestInit) => be.handle(String(url), init) ?? new Response('{}', { status: 200 })) as typeof fetch

const panel = (): PanelObject =>
  ({ id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75, fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 100, nativeH: 75, name: 'Fig1', script: '/tmp/figs/fig1.py', overrides: [] }) as unknown as PanelObject

const session = (): AiSession => ({
  id: 's1', project: null, agent: 'codex', agentLabel: 'Codex', prompt: '更早的一句话', script: '/tmp/figs/fig1.py',
  panelId: 'p1', fileId: 'Fig1.pdf', gid: null, scope: 'figure', target: '整张图', entries: [], status: 'done',
  changed: false, diff: '', startedAt: 1_000, finishedAt: 2_000,
})

let root: Root
let host: HTMLDivElement
/** 单例目标：恰好一个才返回（0 个或多个都直接红），不「取第一个匹配」 */
const one = (sel: string, within: ParentNode = host): HTMLElement => {
  const all = within.querySelectorAll<HTMLElement>(sel)
  expect(all, sel).toHaveLength(1)
  return all[0]
}
const none = (sel: string) => expect(host.querySelectorAll(sel), sel).toHaveLength(0)
const qa = (sel: string) => Array.from(host.querySelectorAll<HTMLElement>(sel))

function entry(key: string, over: Partial<PlanEntry>): PlanEntry {
  const s = useDocumentStore.getState()
  return {
    key, from: 'assistant', instruction: `指令 ${key}`, pj: null, panelId: 'p1', fileId: 'Fig1.pdf',
    source: { fileId: 'Fig1.pdf', script: 'fig.py' }, documentId: s.documentId, loadSeq: s.loadSeq, canvasId: s.activeCanvasId,
    createdAt: 5_000, status: 'failed', unchecked: {}, drafts: {}, request: { instruction: `指令 ${key}` }, comments: [], commentCount: 0,
    ...over,
  } as PlanEntry
}

beforeEach(async () => {
  localStorage.clear()
  setCurrentProjectId('pa')
  document.body.innerHTML = ''
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_dismiss_keep')
  useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [panel()] } }) as never)
  useSelectionStore.setState({ ids: ['p1'] } as never)
  useUiStore.setState({ elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({ sessions: [session()], scope: 'figure', caps: capsOf([agentCaps()], { change_plan_enabled: true }), agent: 'codex', models: {}, efforts: {} } as never)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
})

async function mount() {
  await act(async () => {
    root.render(
      <TooltipProvider>
        <AssistantPanel />
      </TooltipProvider>,
    )
  })
  for (let i = 0; i < 20; i++) await act(async () => Promise.resolve())
}

describe('没选图的排版回合里，批里的卡点「收起」', () => {
  it('5 轮排版回合 + 两批单图卡：收起一张失败卡，其余每一轮的用户原话都还在', async () => {
    const s = useDocumentStore.getState()
    const mkPanel = (id: string) => ({ ...panel(), id, fileId: `${id}.pdf`, script: `${id}.py` }) as PanelObject
    useDocumentStore.setState((st) => ({ doc: { ...st.doc, objects: [mkPanel('p1'), mkPanel('p2'), mkPanel('p3')] } }) as never)
    useSelectionStore.setState({ ids: [] } as never)
    const ctx = { documentId: s.documentId, loadSeq: s.loadSeq, canvasId: s.activeCanvasId }
    const texts = ['排一下版 A', '排一下版 B', '排一下版 C', '排一下版 D', '排一下版 E']
    const turns = Object.fromEntries(
      texts.map((t, i) => [`t${i}`, { key: `t${i}`, instruction: t, createdAt: 10_000 + i * 10_000, ...ctx, status: i < 2 ? 'ready' : 'failed', failure: { code: 'change_plan_failed' }, fanned: i === 1 || i === 3, unchecked: {}, scope: ['p1', 'p2', 'p3'], plan: i < 2 ? { reply: `回答 ${i}`, todos: [], intent: 'advise', refs: {}, edits: [], over_limit: 0 } : undefined }]),
    )
    useLayoutArrangeStore.setState({ turns: turns as never, order: Object.keys(turns) })
    const card = (key: string, panelId: string, batch: string, canvasInstruction: string, at: number, status: 'failed' | 'applied') =>
      entry(key, { panelId, fileId: `${panelId}.pdf`, createdAt: at, status, failure: { code: 'change_plan_empty' }, request: { instruction: `改 ${key}`, canvasInstruction, batch } as never })
    const cards = [
      card('c1', 'p1', 'b1', texts[1], 20_001, 'failed'),
      card('c2', 'p2', 'b1', texts[1], 20_002, 'applied'),
      card('c3', 'p1', 'b2', texts[3], 40_001, 'failed'),
      card('c4', 'p3', 'b2', texts[3], 40_002, 'applied'),
    ]
    useChangePlanStore.setState({ entries: Object.fromEntries(cards.map((c) => [c.key, c])), order: cards.map((c) => c.key), dialogKey: null })
    await mount()
    const users = () => qa('[data-change-plan-user]').map((n) => n.textContent)
    const btn = one('[data-change-plan-dismiss], [data-change-plan-failed-action="dismiss"]', one('[data-change-plan-batch-card="c1"]'))
    await act(async () => btn.click())
    for (const t of texts) expect(users()).toContain(t)
    expect(useLayoutArrangeStore.getState().order).toHaveLength(5)
  })
})

describe('文档从磁盘重新载入（按规范修图后会这样）之后，没选图的转录不丢', () => {
  it('载入代（loadSeq）变了：排版回合、成批的单图卡、画布级矢量卡的用户原话都还在', async () => {
    const s0 = useDocumentStore.getState()
    const mkPanel = (id: string) => ({ ...panel(), id, fileId: `${id}.pdf`, script: `${id}.py` }) as PanelObject
    useDocumentStore.setState((st) => ({ doc: { ...st.doc, objects: [mkPanel('p1'), mkPanel('p2')] } }) as never)
    useSelectionStore.setState({ ids: [] } as never)
    const ctx = { documentId: s0.documentId, loadSeq: s0.loadSeq, canvasId: s0.activeCanvasId }
    const turns = {
      t0: { key: 't0', instruction: '排版甲', createdAt: 10_000, ...ctx, status: 'ready', fanned: true, unchecked: {}, scope: ['p1', 'p2'], plan: { reply: '回答甲', todos: [], intent: 'advise', refs: {}, edits: [], over_limit: 0 } },
    }
    useLayoutArrangeStore.setState({ turns: turns as never, order: ['t0'] })
    const batch = (k: string, panelId: string) => entry(k, { panelId, fileId: `${panelId}.pdf`, createdAt: 10_001, status: 'applied', request: { instruction: `改 ${k}`, canvasInstruction: '排版甲', batch: 'b1' } as never })
    const vec = entry('v', { createdAt: 20_000, kind: 'vector', panelId: '', fileId: '', status: 'applied', instruction: '画布乙', request: { instruction: '画布乙' }, vector: { count: 0, apply: () => 'failed', regenerate: () => null } as never })
    useChangePlanStore.setState({ entries: { c1: batch('c1', 'p1'), c2: batch('c2', 'p2'), v: vec }, order: ['c1', 'c2', 'v'], dialogKey: null })
    await mount()
    const users = () => qa('[data-change-plan-user]').map((n) => n.textContent)
    expect(users()).toEqual(expect.arrayContaining(['排版甲', '画布乙']))
    // 同一份文档从磁盘重新载入：documentId 不变、loadSeq +1（`reloadFromDisk` / `reloadEditedProjectLayout`）
    await act(async () => useDocumentStore.setState((st) => ({ loadSeq: st.loadSeq + 1 })))
    expect(users()).toEqual(expect.arrayContaining(['排版甲', '画布乙']))
    expect(qa('[data-ai-empty], [data-ai-no-panel]')).toHaveLength(0)
  })
})

describe('方案卡「收起」只去掉那一张卡', () => {
  it('转交画布标注后得到空结果的矢量卡：收起之后更早的消息和别的方案卡都还在', async () => {
    const earlier = entry('e1', { createdAt: 3_000, status: 'applied' })
    const plan = {
      id: 'p1', version: 1, source: 'assistant', base: { target: 'f_p1', fingerprint: 'fp' }, base_patches: [], candidate_patches: [], groups: [],
      unhandled: [{ comment_id: 'a1', reason: 'needs_canvas_annotation' }], preview: { before: '/b.png', after: '/a.png' },
    } as never
    const handoff = entry('a', { createdAt: 4_000, status: 'handoff', canvasStarted: true, plan, planId: 'pl-a', beforeSrc: '/b.png', afterSrc: '/a.png' })
    const vec = entry('v', { createdAt: 4_100, kind: 'vector', panelId: '', fileId: '', followsKey: 'a', failure: { code: 'change_plan_empty' }, vector: { count: 0, apply: () => 'failed', regenerate: () => null } as never })
    useChangePlanStore.setState({ entries: { e1: earlier, a: handoff, v: vec }, order: ['e1', 'a', 'v'], dialogKey: null })
    await mount()
    const before = qa('[data-change-plan-turn]').length
    expect(one('[data-ai-user]').textContent).toContain('更早的一句话')
    // 转交中：这一轮的用户原话只由矢量卡画（原卡不画）
    expect(qa('[data-change-plan-user]').map((n) => n.textContent)).not.toContain('指令 a')
    const btn = one('[data-change-plan-dismiss], [data-change-plan-failed-action="dismiss"]', one('[data-change-plan-card="failed"]', one('[data-change-plan-turn="v"]')))
    await act(async () => btn.click())
    expect(useChangePlanStore.getState().entries.v).toBeUndefined()
    none('[data-ai-empty]')
    expect(one('[data-ai-user]').textContent).toContain('更早的一句话')
    // 转交那一轮的用户原话：收起矢量卡之后由原卡画回来，且只画一次
    const bubbles = qa('[data-change-plan-user]').map((n) => n.textContent)
    expect(bubbles.filter((t) => t === '指令 a')).toHaveLength(1)
    expect(bubbles).toContain('指令 e1')
    expect(bubbles).not.toContain('指令 v')
    expect(useChangePlanStore.getState().entries.e1).toBeDefined()
    expect(qa('[data-change-plan-turn]').length).toBeGreaterThan(0)
    expect(before).toBeGreaterThan(0)
  })
})
