/**
 * 画布回合（ADR 0235 第 1 期）：一句话 → 画布级方案（后端桩）→ 逐图修改扇出成单图方案请求（同一批次号、一张图一张）。
 * 后端不在这里（`tests/test_layout_arrange.py`），只桩 api。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { LayoutArrangeResult } from '@/lib/api'
import { emptyProject, type PanelObject } from '@/types/document'

const createLayoutArrangePlan = vi.fn()
const getLayoutArrangePlan = vi.fn()
const createChangePlan = vi.fn()
const getChangePlan = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createLayoutArrangePlan: (...a: unknown[]) => createLayoutArrangePlan(...a),
  getLayoutArrangePlan: (...a: unknown[]) => getLayoutArrangePlan(...a),
  createChangePlan: (...a: unknown[]) => createChangePlan(...a),
  getChangePlan: (...a: unknown[]) => getChangePlan(...a),
  discardChangePlan: vi.fn(async () => ({ discarded: true })),
}))
const runQuickLayoutArrange = vi.fn()
vi.mock('@/store/quickLayoutActions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/quickLayoutActions')>()),
  runQuickLayoutArrange: (...a: unknown[]) => runQuickLayoutArrange(...a),
}))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: vi.fn(),
}))

import { setCurrentProjectId } from '@/lib/session'
import { useDocumentStore } from './documentStore'
import { useChangePlanStore } from './changePlanStore'
import { intentForLayout, useLayoutArrangeStore } from './layoutArrangeStore'

const ds = () => useDocumentStore.getState()
const las = () => useLayoutArrangeStore.getState()
const cps = () => useChangePlanStore.getState()
const tick = (ms = 1300) => vi.advanceTimersByTimeAsync(ms)

const fig = (id: string): PanelObject =>
  ({ id, type: 'panel', x: 0, y: 0, w: 50, h: 40, fileId: `${id}.pdf`, fileKind: 'pdf', nativeW: 50, nativeH: 40, script: `${id}.py`, overrides: [] }) as unknown as PanelObject
const result = (over: Partial<LayoutArrangeResult> = {}): LayoutArrangeResult => ({
  intent: 'edit', reply: '', todos: [], edits: [], over_limit: 0, unhandled: [], refs: { P1: 'a', P2: 'b', P3: 'c' }, ...over,
})
const ready = (plan: LayoutArrangeResult) => ({ plan_id: 'L1', state: 'ready', plan })
const scope = () => ds().doc.objects.filter((o): o is PanelObject => o.type === 'panel')
const batches = () => [...new Set(Object.values(cps().entries).map((e) => e.request.batch))]

beforeEach(async () => {
  vi.useFakeTimers()
  createLayoutArrangePlan.mockReset().mockResolvedValue({ plan_id: 'L1', state: 'running' })
  getLayoutArrangePlan.mockReset()
  runQuickLayoutArrange.mockReset().mockResolvedValue('applied')
  createChangePlan.mockReset().mockResolvedValue({ plan_id: 'p1', state: 'running' })
  getChangePlan.mockReset().mockResolvedValue({ plan_id: 'p1', state: 'running' })
  setCurrentProjectId('pj_a')
  cps().clear()
  las().clear()
  await ds().switchDocument(emptyProject(), 'd_arrange')
  ds().commit(literal('放入'), (d) => {
    d.objects.push(fig('a'), fig('b'), fig('c'))
  })
})
afterEach(() => vi.useRealTimers())

describe('请求', () => {
  it('载荷：只有子图外框 + 范围；同一时刻只允许一个在生成', async () => {
    getLayoutArrangePlan.mockResolvedValue({ plan_id: 'L1', state: 'running' })
    const key = las().run('把结果图放第一个', scope())
    expect(key).toBeTruthy()
    expect(las().run('再来一句', scope())).toBeNull()
    await tick(10)
    const body = createLayoutArrangePlan.mock.calls[0][0]
    expect(body.scope).toEqual(['a', 'b', 'c'])
    expect(body.instruction).toBe('把结果图放第一个')
    expect(body.canvas.objects.map((o: { id: string }) => o.id)).toEqual(['a', 'b', 'c'])
    expect(body.client_request_id).toBe(key)
  })

  it('少于 2 张图 / 空话不发', () => {
    expect(las().run('排一下', [fig('a')])).toBeNull()
    expect(las().run('   ', scope())).toBeNull()
  })
})

describe('扇出', () => {
  it('每条逐图修改一份单图方案请求，共用同一个批次号；over_limit 带进回合', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready(result({ edits: [
      { ref: 'P1', panel_id: 'a', instruction: '把图例挪到右上角' },
      { ref: 'P2', panel_id: 'b', instruction: '把字号统一成 8' },
    ], over_limit: 3 })))
    const key = las().run('统一这几张图', scope()) as string
    await tick()
    await tick(10)
    expect(createChangePlan).toHaveBeenCalledTimes(2)
    const sent = createChangePlan.mock.calls.map(([b]) => b as { id: string; instruction: string; source: string })
    expect(sent.map((b) => b.id).sort()).toEqual(['a.pdf', 'b.pdf'])
    expect(sent.every((b) => b.source === 'assistant')).toBe(true)
    expect(sent.find((b) => b.id === 'a.pdf')?.instruction).toBe('把图例挪到右上角')
    const entries = Object.values(cps().entries)
    expect(entries).toHaveLength(2)
    expect(batches()).toHaveLength(1)
    expect(typeof batches()[0]).toBe('string')
    expect(entries.every((e) => e.request.canvasInstruction === '统一这几张图')).toBe(true)
    expect(las().turns[key]).toMatchObject({ status: 'ready', fanned: true })
    expect(las().turns[key].plan?.over_limit).toBe(3)
  })

  it('扇出时面板已被删掉：跳过那一张，其余照发', async () => {
    getLayoutArrangePlan.mockImplementation(async () => {
      ds().commit(literal('删'), (d) => {
        d.objects = d.objects.filter((o) => o.id !== 'a')
      })
      return ready(result({ edits: [{ ref: 'P1', panel_id: 'a', instruction: 'x' }, { ref: 'P2', panel_id: 'b', instruction: 'y' }] }))
    })
    las().run('统一', scope())
    await tick()
    await tick(10)
    expect(createChangePlan).toHaveBeenCalledTimes(1)
    expect(createChangePlan.mock.calls[0][0].id).toBe('b.pdf')
  })

  it('只有回答与建议（没有逐图修改）：不发任何单图请求', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready(result({ intent: 'question', reply: '建议把 B 放最前', edits: [] })))
    const key = las().run('怎么排比较好', scope()) as string
    await tick()
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(las().turns[key]).toMatchObject({ status: 'ready', fanned: false })
  })
})

describe('待办', () => {
  const withTodos = () =>
    result({
      intent: 'question',
      reply: '有两处可改',
      todos: [
        { label: '统一 A 的字号', kind: 'figure', panel_id: 'a', instruction: '字号改 8' },
        { label: 'B 放到第一行', kind: 'layout' },
        { label: '统一 C 的线宽', kind: 'figure', panel_id: 'c', instruction: '线宽改 1' },
      ],
    })

  it('「按勾选的修改」：只扇出勾着的 figure 待办；版面类待办不发；只做一次', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready(withTodos()))
    const key = las().run('哪里不一致', scope()) as string
    await tick()
    las().toggleTodo(key, 2) // 取消 C
    expect(await las().applyTodos(key)).toBe(1)
    await tick(10)
    expect(createChangePlan.mock.calls.map(([b]) => b.id)).toEqual(['a.pdf'])
    expect(await las().applyTodos(key)).toBe(0)
    expect(createChangePlan).toHaveBeenCalledTimes(1)
  })
})

describe('选择题', () => {
  it('点一个选项：原话 + 选项再发一次，范围不变，点过的不再给选', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready(result({ intent: 'arrange', choices: [{ question: '这几张图谁是主结果？', options: ['第一张', '按位置顺序排就好'] }] })))
    const key = las().run('排一下', scope()) as string
    await tick()
    expect(las().choose(key, '按位置顺序排就好')).toBeTruthy()
    await tick(10)
    expect(createLayoutArrangePlan.mock.calls[1][0].instruction).toBe('排一下；按位置顺序排就好')
    expect(createLayoutArrangePlan.mock.calls[1][0].scope).toEqual(['a', 'b', 'c'])
    expect(las().turns[key].chosen).toBe('按位置顺序排就好')
  })
})

describe('扇出的上下文与合并', () => {
  it('第一张的请求挂起时切文档：后面的请求一个都不发，回合标记中止', async () => {
    let release: (v: unknown) => void = () => {}
    createChangePlan.mockReset().mockImplementation(() => new Promise((r) => (release = r)))
    getLayoutArrangePlan.mockResolvedValue(ready(result({ edits: [
      { ref: 'P1', panel_id: 'a', instruction: 'x' },
      { ref: 'P2', panel_id: 'b', instruction: 'y' },
      { ref: 'P3', panel_id: 'c', instruction: 'z' },
    ] })))
    const key = las().run('统一', scope()) as string
    await tick()
    await tick(10)
    expect(createChangePlan).toHaveBeenCalledTimes(1)
    await ds().switchDocument(emptyProject(), 'd_other')
    release({ plan_id: 'p1', state: 'running' })
    await tick(10)
    expect(createChangePlan).toHaveBeenCalledTimes(1)
    expect(las().turns[key]?.aborted).toBe(true)
  })

  it('第一张的请求挂起时切项目：后面的请求不发', async () => {
    let release: (v: unknown) => void = () => {}
    createChangePlan.mockReset().mockImplementation(() => new Promise((r) => (release = r)))
    getLayoutArrangePlan.mockResolvedValue(ready(result({ edits: [
      { ref: 'P1', panel_id: 'a', instruction: 'x' },
      { ref: 'P2', panel_id: 'b', instruction: 'y' },
    ] })))
    las().run('统一', scope())
    await tick()
    await tick(10)
    setCurrentProjectId('pj_b')
    release({ plan_id: 'p1', state: 'running' })
    await tick(10)
    expect(createChangePlan).toHaveBeenCalledTimes(1)
  })

  it('同一张图勾了两条待办：只发一个请求，两句都在', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready(result({
      intent: 'question',
      todos: [
        { label: '1', kind: 'figure', panel_id: 'a', instruction: '字号改 8' },
        { label: '2', kind: 'figure', panel_id: 'a', instruction: '线宽改 1' },
        { label: '3', kind: 'figure', panel_id: 'c', instruction: '图例右上' },
      ],
    })))
    const key = las().run('哪里不一致', scope()) as string
    await tick()
    expect(await las().applyTodos(key)).toBe(2)
    await tick(10)
    expect(createChangePlan).toHaveBeenCalledTimes(2)
    const a = createChangePlan.mock.calls.map(([b]) => b).find((b) => b.id === 'a.pdf')
    expect(a.instruction).toContain('字号改 8')
    expect(a.instruction).toContain('线宽改 1')
  })
})

describe('失败与项目代际', () => {
  it('失败：回合落成失败态带稳定码', async () => {
    getLayoutArrangePlan.mockResolvedValue({ plan_id: 'L1', state: 'failed', code: 'change_plan_no_connection' })
    const key = las().run('排一下', scope()) as string
    await tick()
    expect(las().turns[key]).toMatchObject({ status: 'failed', failure: { code: 'change_plan_no_connection' } })
  })

  it('切项目：回合清空，旧项目的响应回来也不落进新项目', async () => {
    let release: (v: unknown) => void = () => {}
    getLayoutArrangePlan.mockImplementation(() => new Promise((r) => (release = r)))
    las().run('统一', scope())
    await tick()
    setCurrentProjectId('pj_b')
    expect(las().order).toEqual([])
    release(ready(result({ edits: [{ ref: 'P1', panel_id: 'a', instruction: 'x' }] })))
    await tick()
    expect(las().order).toEqual([])
    expect(createChangePlan).not.toHaveBeenCalled()
  })
})

describe('直接排（第 3 期）', () => {
  const arrangeResult = () =>
    result({
      intent: 'arrange',
      reply: '把结果图放最前',
      layout_intent: { order: ['P2', 'P1', 'P3'], compare: [['P1', 'P3']], emphasis: 'P2', rationale: '先说结果' },
    })

  it('意图里的短号换成画布对象 id 再交给一键排版；结局记进回合', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready(arrangeResult()))
    const key = las().run('把结果图放前面', scope()) as string
    await tick()
    await tick(10)
    expect(runQuickLayoutArrange).toHaveBeenCalledTimes(1)
    const [ids, intent] = runQuickLayoutArrange.mock.calls[0]
    expect(ids).toEqual(['a', 'b', 'c'])
    expect(intent).toEqual({ order: ['b', 'a', 'c'], compare: [['a', 'c']], emphasis: 'b', rationale: '先说结果' })
    expect(las().turns[key]).toMatchObject({ status: 'ready', arranged: 'applied' })
  })

  it('用户说了主图大小与方位：原样带给一键排版；落地后的版面记进回合（模型的话不算数）', async () => {
    runQuickLayoutArrange.mockImplementation(async (_ids: unknown, _intent: unknown, onLanded?: (l: unknown) => void) => {
      onLanded?.({ rows: 2, cols: 4, main: { label: 'a', span: [2, 2], side: 'left' } })
      return 'applied'
    })
    getLayoutArrangePlan.mockResolvedValue(
      ready(
        result({
          intent: 'arrange',
          reply: '把 P2 当主图',
          layout_intent: { order: ['P2', 'P1', 'P3'], compare: [], emphasis: 'P2', span: [2, 2], placement: 'left', rationale: '用户指定' },
        }),
      ),
    )
    const key = las().run('P2 当主图，占两行两列，其余放右边', scope()) as string
    await tick()
    await tick(10)
    const [, intent] = runQuickLayoutArrange.mock.calls[0]
    expect(intent).toMatchObject({ emphasis: 'b', span: [2, 2], placement: 'left' })
    expect(las().turns[key].layout).toEqual({ rows: 2, cols: 4, main: { label: 'a', span: [2, 2], side: 'left' } })
  })

  it('只说「一键排版」：模型给按位置排的意图，就直接排（不设主图）；位置没变记 unchanged', async () => {
    const byPosition = result({ intent: 'arrange', reply: '按现在的顺序排。', layout_intent: { order: [], compare: [], emphasis: null, rationale: '按现在的位置顺序排，未设主图' } })
    getLayoutArrangePlan.mockResolvedValue(ready(byPosition))
    const key = las().run('一键排版', scope()) as string
    await tick()
    await tick(10)
    const [ids, intent] = runQuickLayoutArrange.mock.calls[0]
    expect(ids).toEqual(['a', 'b', 'c'])
    expect(intent).toEqual({ order: [], compare: [], emphasis: null, rationale: '按现在的位置顺序排，未设主图' })
    expect(las().turns[key]).toMatchObject({ status: 'ready', arranged: 'applied', unchanged: true })
  })

  it('排完各图位置变了：不记 unchanged', async () => {
    runQuickLayoutArrange.mockImplementation(async () => {
      ds().commit(literal('排版'), (d) => {
        ;(d.objects.find((o) => o.id === 'b') as PanelObject).x = 60
      })
      return 'applied'
    })
    getLayoutArrangePlan.mockResolvedValue(ready(arrangeResult()))
    const key = las().run('把结果图放前面', scope()) as string
    await tick()
    await tick(10)
    expect(las().turns[key].arranged).toBe('applied')
    expect(las().turns[key].unchanged).toBeUndefined()
  })

  it('没说大小与方位：意图里不出这两个键', () => {
    const it0 = intentForLayout(result({ intent: 'arrange', layout_intent: { order: ['P1', 'P2', 'P3'], compare: [], emphasis: 'P1', rationale: 'x' } }))
    expect(it0).not.toHaveProperty('span')
    expect(it0).not.toHaveProperty('placement')
  })

  it('提问 / 纯逐图修改：不排', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready(result({ intent: 'question', reply: '建议如下' })))
    las().run('怎么排', scope())
    await tick()
    await tick(10)
    expect(runQuickLayoutArrange).not.toHaveBeenCalled()
  })

  it('判成排版但意图被丢弃 / 没给意图 / 短号不认识：不带意图、按当前位置排', async () => {
    for (const over of [
      { intent_dropped: 'intent_no_rationale' },
      {},
      { layout_intent: { order: ['P1', 'P9'], compare: [], emphasis: null, rationale: 'x' } },
    ]) {
      runQuickLayoutArrange.mockClear()
      getLayoutArrangePlan.mockResolvedValue(ready(result({ intent: 'arrange', reply: '按位置排', ...over })))
      const key = las().run('一键排版', scope()) as string
      await tick()
      await tick(10)
      expect(runQuickLayoutArrange).toHaveBeenCalledTimes(1)
      expect(runQuickLayoutArrange.mock.calls[0][0]).toEqual(['a', 'b', 'c'])
      expect(runQuickLayoutArrange.mock.calls[0][1]).toBeUndefined()
      expect(las().turns[key]).toMatchObject({ status: 'ready', arranged: 'applied' })
      las().clear()
    }
  })

  it('手动换过位置后只说「排一下」：不带意图（与点按钮同），落地的版面照记；位置没变记 unchanged', async () => {
    ds().commit(literal('手动换位'), (d) => {
      const a = d.objects.find((o) => o.id === 'a') as PanelObject
      const c = d.objects.find((o) => o.id === 'c') as PanelObject
      a.x = 100
      c.x = 0
    })
    runQuickLayoutArrange.mockImplementation(async (_ids: unknown, _intent: unknown, onLanded?: (l: unknown) => void) => {
      onLanded?.({ rows: 1, cols: 3 })
      return 'applied'
    })
    getLayoutArrangePlan.mockResolvedValue(ready(result({ intent: 'arrange', reply: '按位置排' })))
    const key = las().run('排一下', scope()) as string
    await tick()
    await tick(10)
    expect(runQuickLayoutArrange.mock.calls[0][1]).toBeUndefined()
    expect(las().turns[key]).toMatchObject({ arranged: 'applied', layout: { rows: 1, cols: 3 }, unchanged: true })
  })

  it('有选择题在等：不排', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready(result({ intent: 'arrange', choices: [{ question: '谁是主图？', options: ['P1', 'P2'] }] })))
    las().run('排一下，把重点图突出', scope())
    await tick()
    await tick(10)
    expect(runQuickLayoutArrange).not.toHaveBeenCalled()
  })

  it('意图里有不认识的短号：intentForLayout 给 null（上层改按位置排）', () => {
    const bad = result({ intent: 'arrange', layout_intent: { order: ['P1', 'P9'], compare: [], emphasis: null, rationale: 'x' } })
    expect(intentForLayout(bad)).toBeNull()
  })

  it('没有授权：一键排版回 not_licensed，回合只留建议（不报错）', async () => {
    runQuickLayoutArrange.mockResolvedValue('not_licensed')
    getLayoutArrangePlan.mockResolvedValue(ready(arrangeResult()))
    const key = las().run('排一下', scope()) as string
    await tick()
    await tick(10)
    expect(las().turns[key]).toMatchObject({ status: 'ready', arranged: 'not_licensed' })
  })

  it('生成期间用户挪了一张图：结果过期，不排，用户的位置原样；回合记「排版已变」', async () => {
    getLayoutArrangePlan.mockImplementation(async () => {
      ds().commit(literal('手挪'), (d) => {
        const p = d.objects.find((o) => o.id === 'b') as PanelObject
        p.x = 77
      })
      return ready(arrangeResult())
    })
    const key = las().run('把结果图放前面', scope()) as string
    await tick()
    await tick(10)
    expect(runQuickLayoutArrange).not.toHaveBeenCalled()
    expect((ds().doc.objects.find((o) => o.id === 'b') as PanelObject).x).toBe(77)
    expect(las().turns[key]).toMatchObject({ status: 'ready', arranged: 'stale' })
  })

  it('回复同时带逐图修改和排版意图：卡照出，直接排也照做', async () => {
    getLayoutArrangePlan.mockResolvedValue(ready({ ...arrangeResult(), edits: [{ ref: 'P1', panel_id: 'a', instruction: '字号改 8' }] }))
    const key = las().run('统一字号并把结果图放前面', scope()) as string
    await tick()
    await tick(10)
    expect(createChangePlan).toHaveBeenCalledTimes(1)
    expect(runQuickLayoutArrange).toHaveBeenCalledTimes(1)
    expect(las().turns[key]).toMatchObject({ fanned: true, arranged: 'applied' })
  })
})
