/**
 * 改图助手改画布矢量对象的方案卡（`kind: 'vector'`，ADR 0212 第 6 期）。
 *
 * 判据的主语：
 * * 「一次提交」量的是**文档历史栈**在「应用」前后恰好多一条（`past.length + 1`），不是 commit 被调用了几次；
 * * 「⌘Z 一步撤回」量的是撤销之后画布上的对象与出发时逐字相同（`JSON.stringify` 相等）、卡片又是待确认；
 * * 「基线变了」量的是方案点名的对象在应用前被用户改过，应用后文档**一个字没动**；
 * * 「快照不出本机的东西」量的是**真发出去的请求体**里没有子图的脚本 / 数据文件名 / 覆盖项。
 * 后端用桩（只给 `/api/vector-edit/plan` 的回包）：后端的补丁算法有 `tests/test_vector_edit_plan.py` 看护，这里不重测。
 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { VectorEditResult } from '@/lib/api'
import { EngineError } from '@/lib/api'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { unhandledViews } from './changePlanModel'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { type CanvasObject } from '@/types/document'

const createPlan = vi.fn()
const getPlan = vi.fn()
const previewPng = vi.fn()
const planOps = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createVectorEditPlan: (...a: unknown[]) => createPlan(...a),
  getVectorEditPlan: (...a: unknown[]) => getPlan(...a),
  fetchLayoutPreviewPng: (...a: unknown[]) => previewPng(...a),
  planVectorEditOps: (...a: unknown[]) => planOps(...a),
}))
// 导出管线对最小的测试对象不挑：这里只要一个确定的分段，不测它
vi.mock('@/lib/exportRequest', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/exportRequest')>()),
  canvasSegmentOf: (doc: { page: { w: number; h: number }; objects: unknown[] }) => ({ page_w_mm: doc.page.w, page_h_mm: doc.page.h, objects: doc.objects }),
}))
vi.mock('@/hooks/useVariantPng', () => ({ useVariantPng: () => ({ url: null, loading: false, approximate: false }), variantNeedsRender: () => false }))
vi.mock('@/hooks/useRuntimePreview', () => ({ useRuntimePreview: () => ({ url: null, exact: false }) }))
const connectAi = vi.fn()
vi.mock('@/store/connectAiStore', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/connectAiStore')>()),
  requestConnectAi: (...a: unknown[]) => connectAi(...a),
}))
// 助手探测到的能力：方案卡开关开着（默认）
import { useAiStore } from '@/store/aiStore'
import { runVectorEdit } from '@/store/vectorPlanActions'
import { VECTOR_TYPES, baselineHolds, diffOf, landedHolds, snapshotOf, vectorSelectionOf } from '@/lib/vectorEdit'
import { TooltipProvider } from '../ui/Tooltip'
import { ChangePlanCard } from './ChangePlanCard'
import { ChangePlanDialog } from './ChangePlanDialog'
import { oldProject } from '@/test/oldProject'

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
globalThis.URL.createObjectURL ??= () => 'blob:test'
globalThis.URL.revokeObjectURL ??= () => undefined

const obj = (o: Record<string, unknown>) => o as unknown as CanvasObject
const T1 = obj({ id: 't1', type: 'text', x: 10, y: 10, w: 20, h: 6, text: 'A', sizePt: 8, name: '标题' })
const A1 = obj({ id: 'a1', type: 'arrow', x: 30, y: 30, w: 20, h: 0, strokePt: 0.5, color: '#cc0000' })
const S1 = obj({ id: 's1', type: 'shape', x: 5, y: 40, w: 10, h: 10, strokePt: 1 })
const PANEL = obj({ id: 'p1', type: 'panel', x: 0, y: 0, w: 80, h: 60, fileId: 'secret_file.py', fileKind: 'pdf', nativeW: 80, nativeH: 60, script: '/Users/someone/fig.py', overrides: [{ gid: 'ax', prop: 'fontsize', value: 9 }] })
const PATHTEXT = obj({ id: 'pt1', type: 'pathtext', x: 0, y: 0, w: 5, h: 5, text: '不该发出去' })

/** 后端回的方案：改两个、删一个，三条复述 + 一条没能照做的 */
const RESULT: VectorEditResult = {
  ok: true,
  errors: [],
  objects: [obj({ ...T1, sizePt: 12 }), obj({ ...A1, strokePt: 0.75 })],
  deleted: ['s1'],
  order: ['p1', 't1', 'a1'],
  reordered: false,
  echo: ['标题文字：字号 8 → 12 pt', '红箭头：线宽 0.5 → 0.75 pt', '方框：删除'],
  changes: [
    { id: 't1', field: 'sizePt', before: 8, after: 12, op: 1 },
    { id: 'a1', field: 'strokePt', before: 0.5, after: 0.75, op: 0 },
    { id: 'a1', field: 'color', before: '#cc0000', after: '#00aa00', op: 0 },
    { id: 'a1', field: 'x', before: 30, after: 31, op: 0 },
    { id: 'a1', field: 'w', before: 20, after: 21, op: 0 },
    { id: 's1', deleted: true, op: 2 },
  ],
  checks: [],
  layout_groups: null,
  ops: [{ op: 'set', id: 'a1' }, { op: 'set', id: 't1' }, { op: 'delete', id: 's1' }],
  unhandled: [{ reason: '改图里曲线的颜色要改脚本' }],
}

let host: HTMLDivElement
let root: Root
/** 卡片跟着 store 里的条目走（真界面也是这样订阅的） */
function Live({ k }: { k: string }) {
  const e = useChangePlanStore((st) => st.entries[k])
  return e ? <ChangePlanCard entry={e} /> : null
}
const render = (el: React.ReactNode) => act(() => root.render(<TooltipProvider>{el}</TooltipProvider>))
const q = <T extends HTMLElement = HTMLElement>(sel: string) => document.body.querySelector<T>(sel)
const qa = (sel: string) => [...document.body.querySelectorAll<HTMLElement>(sel)]
const doc = () => useDocumentStore.getState()
const ids = () => doc().doc.objects.map((o) => o.id)
const entryOf = (key: string) => useChangePlanStore.getState().entries[key]

/** 发起一次并推进到方案出卡 */
async function runToReady(result: VectorEditResult = RESULT): Promise<string> {
  getPlan.mockResolvedValue({ plan_id: 'vp1', state: 'ready', plan: result })
  const key = runVectorEdit('把标题放大、箭头加粗、删掉方框', ['t1', 'a1'])!
  expect(key).toBeTruthy()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500)
  })
  return key
}

beforeEach(async () => {
  vi.useFakeTimers()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  createPlan.mockReset().mockResolvedValue({ plan_id: 'vp1', state: 'running' })
  getPlan.mockReset()
  planOps.mockReset()
  previewPng.mockReset().mockResolvedValue(new Blob(['x'], { type: 'image/png' }))
  connectAi.mockReset()
  useChangePlanStore.setState({ entries: {}, order: [], dialogKey: null })
  useAiStore.setState({ caps: null })
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_vector_plan')
  useDocumentStore.getState().commit(literal('放入'), (d) => {
    d.objects.push(structuredClone(PANEL), structuredClone(T1), structuredClone(A1), structuredClone(S1), structuredClone(PATHTEXT))
  })
  useSelectionStore.getState().set(['t1', 'a1'])
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
})

it('后端还在跑就一直等：画一张图要连问几次模型，十几分钟后回来的方案照样出卡', async () => {
  getPlan.mockResolvedValue({ plan_id: 'vp1', state: 'running', phase: 'model' })
  const key = runVectorEdit('画一幅示意图', ['t1'])!
  await act(async () => {
    await vi.advanceTimersByTimeAsync(13 * 60 * 1000)
  })
  expect(useChangePlanStore.getState().entries[key]?.status).toBe('generating')
  getPlan.mockResolvedValue({ plan_id: 'vp1', state: 'ready', plan: RESULT })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500)
  })
  expect(useChangePlanStore.getState().entries[key]?.status).toBe('ready')
})

it('选区判据：只认文字 / 箭头 / 形状 / 路径，子图与别的类型不算', () => {
  expect(vectorSelectionOf(doc().doc.objects, ['p1', 't1', 'pt1', 'zz', 's1'])).toEqual(['t1', 's1'])
  expect(vectorSelectionOf(doc().doc.objects, ['p1'])).toEqual([])
})

it('可编辑的类型与后端 `vectoredit.EDITABLE_TYPES` 同一份（严格同源对：改一侧要改另一侧）', () => {
  const py = readFileSync(path.resolve(__dirname, '../../../../src/tavotto/engine/vectoredit.py'), 'utf-8')
  const m = /^EDITABLE_TYPES = \(([^)]*)\)/m.exec(py)
  expect(m).not.toBeNull()
  const backend = [...m![1].matchAll(/"([a-z]+)"/g)].map((x) => x[1])
  expect([...VECTOR_TYPES]).toEqual(backend)
})

it('快照：矢量对象原样；子图只带位置与后端实测要的输入（fileId / fileKind / 覆盖项）；脚本、图的内容与别的类型都不发', () => {
  const snap = snapshotOf(doc().doc, 'c1')
  const text = JSON.stringify(snap.canvas)
  expect(snap.canvas.objects.map((o) => o.id)).toEqual(['p1', 't1', 'a1', 's1'])
  for (const secret of ['/Users/someone', '不该发出去', 'nativeW']) expect(text).not.toContain(secret)
  const panel = snap.canvas.objects[0] as unknown as Record<string, unknown>
  expect(Object.keys(panel).sort()).toEqual(['fileId', 'fileKind', 'h', 'id', 'overrides', 'type', 'w', 'x', 'y'])
  expect(panel.overrides).toEqual([{ gid: 'ax', prop: 'fontsize', value: 9 }])
})

it('快照：冻结 / 运行时的子图只带「有没有」的布尔，不带内容', () => {
  const frozen = obj({ ...PANEL, id: 'p2', figureSnapshot: { svg: '<svg>秘密图内容</svg>' }, figureOrigin: { script: '/x.py' }, source: { stem: 'secret' } })
  const snap = snapshotOf({ ...doc().doc, objects: [frozen] }, 'c1')
  const panel = snap.canvas.objects[0] as unknown as Record<string, unknown>
  expect(panel.figureSnapshot).toBe(true)
  expect(panel.figureOrigin).toBe(true)
  expect(panel.source).toBe(true)
  expect(JSON.stringify(snap.canvas)).not.toContain('秘密')
  expect(snap.panelLabels.get('p2')).toBe('第 1 张图')
})

it('差异：快照里没有的是新增、有的是改、删的取快照原样；排列组没变就不带', () => {
  const snap = snapshotOf(doc().doc, 'c1')
  const d = diffOf(snap, { ...RESULT, objects: [...RESULT.objects!, obj({ id: 'new1', type: 'path', x: 1, y: 1, w: 1, h: 1 })] })
  expect(d.added.map((o) => o.id)).toEqual(['new1'])
  expect(d.changed.map((c) => c.after.id)).toEqual(['t1', 'a1'])
  expect(d.deleted.map((o) => o.id)).toEqual(['s1'])
  expect(d.layout_groups).toBeUndefined()
})

it('基线：点名的对象和出发时不同才算变；没点名的对象变了不碍事', () => {
  const snap = snapshotOf(doc().doc, 'c1')
  expect(baselineHolds(snap, RESULT, doc().doc.objects)).toBe(true)
  const other = doc().doc.objects.map((o) => (o.id === 'p1' ? ({ ...o, x: 99 } as CanvasObject) : o))
  expect(baselineHolds(snap, RESULT, other)).toBe(true) // 子图没被点名
  const named = doc().doc.objects.map((o) => (o.id === 't1' ? ({ ...o, text: 'B' } as CanvasObject) : o))
  expect(baselineHolds(snap, RESULT, named)).toBe(false)
})

it('基线：锚在画布已有对象上的新增项，`depends_on` 点名了那个对象——它被挪 / 被删，方案作废（Codex #2434）', () => {
  const snap = snapshotOf(doc().doc, 'c1')
  // s1 是画布上已有的形状：方案里新增的标签锚在它上面，depends_on = ['s1']（s1 本身没被方案改）
  const result: VectorEditResult = { ok: true, objects: [obj({ id: 'n_label', type: 'text', x: 5, y: 5, w: 3, h: 2 })], changes: [{ id: 'n_label', added: true, depends_on: ['s1'], op: 0 }] } as unknown as VectorEditResult
  expect(baselineHolds(snap, result, doc().doc.objects)).toBe(true)
  const moved = doc().doc.objects.map((o) => (o.id === 's1' ? ({ ...o, x: (o as { x: number }).x + 7 } as CanvasObject) : o))
  expect(baselineHolds(snap, result, moved)).toBe(false) // 目标被挪了：标签会落到旧位置
  expect(baselineHolds(snap, result, doc().doc.objects.filter((o) => o.id !== 's1'))).toBe(false) // 目标被删了
})

it('发请求：带内存快照与选区；生成中卡片在对话里，没有可点的按钮', async () => {
  const key = runVectorEdit('把标题放大', ['t1'])!
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10)
  })
  const body = createPlan.mock.calls[0][0] as { canvas: { objects: { id: string }[] }; selection: string[]; instruction: string; client_request_id: string }
  expect(body.selection).toEqual(['t1'])
  expect(body.instruction).toBe('把标题放大')
  expect(body.client_request_id).toBe(key)
  expect(body.canvas.objects.map((o) => o.id)).toEqual(['p1', 't1', 'a1', 's1'])
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('generating')
  expect(q('[data-change-plan-generating]')!.textContent).toContain('正在改选中的对象')
  // 一次一份：这张画布上已有一份在生成，再发不出第二份
  expect(runVectorEdit('再来一份', ['t1'])).toBeNull()
})

it('出卡：一句话说清改了几个对象、另有几条没改；清单逐条是后端的复述，没能照做的一句灰字', async () => {
  const key = await runToReady()
  expect(entryOf(key).status).toBe('ready')
  render(
    <>
      <Live k={key} />
      <ChangePlanDialog />
    </>,
  )
  const card = q('[data-change-plan-card]')!
  expect(card.dataset.changePlanCard).toBe('ready')
  expect(card.textContent).toContain('改了 3 个对象，另有 1 条没改')
  act(() => useChangePlanStore.getState().openDialog(key))
  const rows = qa('[data-change-group]')
  // 按对象分组、翻成界面语言：对象叫法 = 类型 +「名字」，字段叫属性面板的名字，数值带单位，不出现 id 与内部键名，也不是后端的复述原文
  expect(rows.map((r) => r.querySelector('span.flex-col > span.text-sm')!.textContent)).toEqual(['箭头', '文字「标题」', '删除形状'])
  const lines = (i: number) => [...rows[i].querySelectorAll('[data-change-line]')].map((l) => l.textContent)
  expect(lines(1)).toEqual(['字号8 pt→12 pt'])
    expect(lines(0)).toContain('线宽0.5 pt→0.75 pt')
  expect(lines(0)).toContain('位置和大小')
  expect(rows[0].querySelectorAll('span[style*="background-color"]')).toHaveLength(2) // 颜色带色块
  const all = rows.map((r) => r.textContent).join('')
  for (const raw of ['strokePt', 'sizePt', 'a1', 't1', 's1']) expect(all).not.toContain(raw)
  // 一行一步，每行能勾选（第 6c 期）
  expect(qa('[data-change-plan-list] input[type="checkbox"]')).toHaveLength(3)
  const un = q('[data-change-plan-unhandled]')!
  expect(un.textContent).toContain('改图里曲线的颜色要改脚本')
})

it('老后端没有结构化改动：清单退回显示复述原文', async () => {
  const key = await runToReady({ ...RESULT, changes: [] })
  render(
    <>
      <Live k={key} />
      <ChangePlanDialog />
    </>,
  )
  act(() => useChangePlanStore.getState().openDialog(key))
  expect(qa('[data-change-group]').map((r) => r.textContent)).toEqual(RESULT.echo)
})

it('应用 = 一次提交，⌘Z 一步撤回；撤回后卡片又是待确认', async () => {
  const key = await runToReady()
  render(<Live k={key} />)
  const before = JSON.stringify(doc().doc.objects)
  const pastBefore = doc().past.length
  act(() => void useChangePlanStore.getState().apply(key))
  expect(doc().past.length).toBe(pastBefore + 1)
  expect(ids()).toEqual(['p1', 't1', 'a1', 'pt1']) // s1 删了，不在的类型原样留着
  expect((doc().doc.objects.find((o) => o.id === 't1') as unknown as { sizePt: number }).sizePt).toBe(12)
  expect((doc().doc.objects.find((o) => o.id === 'a1') as unknown as { strokePt: number }).strokePt).toBe(0.75)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('applied')
  expect(q('[data-change-plan-card]')!.textContent).toContain('已应用 · 改了 3 个对象')
  act(() => doc().undo())
  expect(JSON.stringify(doc().doc.objects)).toBe(before)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('ready')
})

it('应用之后别的写入把那条历史换成合并后的新条目（文字量好尺寸的回写）：卡片仍是「已应用」，撤销仍一步回到出发时', async () => {
  const key = await runToReady()
  render(<Live k={key} />)
  const before = JSON.stringify(doc().doc.objects)
  act(() => void useChangePlanStore.getState().apply(key))
  // 与 `measuredWriteback` 同一做法：`amendLast` 把改动并进栈顶那一条，条目换成新对象
  const top = doc().past.at(-1)!
  act(() => {
    doc().amendLast(top, (d) => {
      ;(d.objects.find((o) => o.id === 't1') as unknown as { w: number }).w = 25
    })
  })
  expect(doc().past.at(-1)).not.toBe(top)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('applied')
  act(() => doc().undo())
  expect(JSON.stringify(doc().doc.objects)).toBe(before)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('ready')
})

it('应用前点名的对象被改过：卡片是「图改过了」，应用不写任何东西', async () => {
  const key = await runToReady()
  act(() =>
    doc().commit(literal('改字'), (d) => {
      ;(d.objects.find((o) => o.id === 't1') as unknown as { text: string }).text = '别的'
    }),
  )
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('stale')
  const snapshot = JSON.stringify(doc().doc.objects)
  const past = doc().past.length
  let out = ''
  act(() => {
    out = useChangePlanStore.getState().apply(key)
  })
  expect(out).toBe('stale')
  expect(JSON.stringify(doc().doc.objects)).toBe(snapshot)
  expect(doc().past.length).toBe(past)
})

it('应用后被删掉的对象不再留在选区里', async () => {
  const key = await runToReady({ ...RESULT, deleted: ['s1'] })
  useSelectionStore.getState().set(['t1', 's1'])
  act(() => void useChangePlanStore.getState().apply(key))
  expect(useSelectionStore.getState().ids).toEqual(['t1'])
})

it('手势进行中不应用：commit 会并进那次手势的事务', async () => {
  const key = await runToReady()
  act(() => doc().beginTxn(literal('拖')))
  const before = JSON.stringify(doc().doc.objects)
  let out = ''
  act(() => {
    out = useChangePlanStore.getState().apply(key)
  })
  expect(out).toBe('failed')
  expect(JSON.stringify(doc().doc.objects)).toBe(before)
  act(() => doc().endTxn())
})

it('几何内核没装好：一条都做不了时卡上一句人话，图没有改动', async () => {
  const key = await runToReady({
    ok: true,
    errors: [],
    objects: [],
    deleted: [],
    echo: [],
    unhandled: [{ reason: '第 1 条（pathfinder）：这台机器上的几何内核没装上……', code: 'kernel_unavailable' }],
  })
  render(<Live k={key} />)
  const card = q('[data-change-plan-card]')!
  expect(card.dataset.changePlanCard).toBe('failed')
  expect(card.dataset.changePlanCode).toBe('vector_kernel_unavailable')
  expect(card.textContent).toContain('缺一个组件')
  expect(card.textContent).not.toContain('这台机器上的几何内核没装上') // 后端那句是写给模型的，不上界面
})

it('没能照做的一行点名了对象就带上对象叫法（与改动清单同一叫法），没点名的照旧只写原因（#2976）', async () => {
  const key = await runToReady({
    ...RESULT,
    unhandled: [
      { reason: '第 1 条（set）·dash_x：这一类对象没有这个字段', code: 'bad_field', field: 'dash_x', op: { op: 'set', id: 't1', set: { dash_x: 'dashed' } } },
      { reason: '第 2 条（set）：这一条的写法不对', code: 'bad_op', op: { op: 'set', set: {} } },
    ],
  })
  render(
    <>
      <Live k={key} />
      <ChangePlanDialog />
    </>,
  )
  act(() => useChangePlanStore.getState().openDialog(key))
  const rows = qa('[data-change-plan-unhandled]').map((r) => r.textContent ?? '')
  expect(rows).toHaveLength(2)
  expect(rows[0]).toContain('文字「标题」')
  expect(rows[0]).toContain('这类对象没有这项设置')
  expect(rows[1]).toContain('这条改动的写法有误')
  expect(rows[1]).not.toContain('：这一条') // 没点名对象：不带前缀
  // 「没改」由小标题说一次，行里只写原因
  expect(qa('[data-change-plan-untouched]').map((x) => x.textContent)).toEqual(['未改动'])
  expect(rows.join()).not.toContain('没动')
})

it('全部被跳过（空方案卡）时没能照做的一行也点名对象（#2976，Codex P2）', async () => {
  const key = await runToReady({
    ok: true,
    errors: [],
    objects: [],
    deleted: [],
    echo: [],
    unhandled: [{ reason: '第 1 条（set）·dash_x：这一类对象没有这个字段', code: 'bad_field', field: 'dash_x', op: { op: 'set', id: 't1', set: { dash_x: 'dashed' } } }],
  })
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCode).toBe('change_plan_empty')
  const rows = qa('[data-change-plan-unhandled]').map((r) => r.textContent ?? '')
  expect(rows).toHaveLength(1)
  expect(rows[0]).toContain('文字「标题」')
  expect(rows[0]).toContain('这类对象没有这项设置')
})

it('not_editable：普通改图方案显示通用句，矢量编辑（机理图）方案显示机理图那一句——两个键互不串', () => {
  const base = { comments: [], instruction: '加粗', from: 'assistant' }
  const ordinary = { ...base, kind: 'figure', plan: { unhandled: [{ reason: 'not_editable' }] } } as unknown as PlanEntry
  expect(unhandledViews(ordinary)[0].reason).toContain('不能直接改')
  expect(unhandledViews(ordinary)[0].reason).not.toContain('机理图')
  const vector = { ...base, kind: 'vector', vector: { result: { unhandled: [{ reason: 'x', code: 'not_editable' }] } } } as unknown as PlanEntry
  expect(unhandledViews(vector)[0].text).toContain('该机理图')
  expect(unhandledViews(vector)[0].text).not.toContain('不能直接改')
})

it('模型什么都改不了：空方案卡，没能照做的各一行，码翻成人话', async () => {
  const key = await runToReady({
    ok: true,
    errors: [],
    objects: [],
    deleted: [],
    echo: [],
    unhandled: [{ reason: '第 1 条（set）：点名的对象 / 组不在这张画布上', code: 'unknown_object' }, { reason: '这是曲线的颜色' }],
  })
  render(<Live k={key} />)
  const card = q('[data-change-plan-card]')!
  expect(card.dataset.changePlanCode).toBe('change_plan_empty')
  expect(qa('[data-change-plan-unhandled]').map((x) => x.textContent)).toEqual([expect.stringContaining('找不到对应的对象'), expect.stringContaining('这是曲线的颜色')])
  // 矢量编辑没有「改脚本」的后路
  expect(q('[data-change-plan-run-script]')).toBeNull()
})

it('模型一条能画的都没有、也没写原因：卡上一句话说清没有生成内容、画布不变', async () => {
  const key = await runToReady({ ok: true, errors: [], objects: [], deleted: [], echo: [], changes: [], ops: [], unhandled: [] })
  render(<Live k={key} />)
  const card = q('[data-change-plan-card]')!
  expect(card.dataset.changePlanCode).toBe('change_plan_empty')
  expect(card.textContent).toContain('未能生成可添加到画布的内容，画布保持不变，你可补充描述后重试。')
  expect(qa('[data-change-plan-unhandled]')).toHaveLength(0)
})

it('某一条没有原因文字：说此项暂无法完成，不说成「写法不对」', async () => {
  const key = await runToReady({ ok: true, errors: [], objects: [], deleted: [], echo: [], changes: [], ops: [], unhandled: [{ reason: '' }] })
  render(<Live k={key} />)
  const rows = qa('[data-change-plan-unhandled]').map((x) => x.textContent)
  expect(rows).toEqual([expect.stringContaining('此项暂无法完成，画布未作改动。')])
  expect(rows[0]).not.toContain('写法不对')
})

it('核对没过的方案仍可应用，卡上一句话告诉用户', async () => {
  const key = await runToReady({ ...RESULT, ok: false, errors: [{ code: 'checks_failed' }], checks: [{ check: 'page', status: 'fail', item: 't1' }] })
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.textContent).toContain('1 处核对没过')
  expect(q('[data-change-plan-apply]')).not.toBeNull()
})

it('请求被拒（没连 AI）：失败卡，给「连接 AI」，且重试会重新发一份', async () => {
  createPlan.mockRejectedValueOnce(new EngineError('x', '', 'change_plan_no_connection', ''))
  const key = runVectorEdit('放大', ['t1'])!
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10)
  })
  render(<Live k={key} />)
  const btn = q('[data-change-plan-failed-action]')!
  expect(btn.dataset.changePlanFailedAction).toBe('connect')
  expect(q('[data-change-plan-run-script]')).toBeNull()
  // 失败卡的重来：按此刻的快照再发一份（同一选区）
  act(() => void useChangePlanStore.getState().regenerate(key))
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10)
  })
  expect(createPlan).toHaveBeenCalledTimes(2)
  expect((createPlan.mock.calls[1][0] as { selection: string[] }).selection).toEqual(['t1'])
})

it('对比图出不来：失败卡 + 重试，不让用户没看过就应用', async () => {
  previewPng.mockRejectedValue(new EngineError('x', '', 'change_plan_render_failed', ''))
  const key = await runToReady()
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCode).toBe('change_plan_render_failed')
  expect(q('[data-change-plan-apply]')).toBeNull()
})

it('对比图取景：只画被改动的那一块（加留白），前后同一个框；改动占大半页就用整页', async () => {
  const { previewFrame, cropToFrame } = await import('@/lib/vectorEdit')
  const page = { w: 180, h: 100 }
  const before = doc().doc.objects
  const f = previewFrame(page, before, RESULT.objects!, RESULT)!
  expect(f).not.toBeNull()
  expect(f.x).toBeGreaterThanOrEqual(0)
  expect(f.w).toBeLessThan(page.w)
  const c = cropToFrame({ page, objects: before }, f)
  expect(c.page).toEqual({ w: f.w, h: f.h })
  expect(c.objects.find((o) => o.id === 't1')!.x).toBeCloseTo(10 - f.x)
  expect(previewFrame({ w: 30, h: 30 }, before, RESULT.objects!, RESULT)).toBeNull()
})


// ---------------------------------------------------------------- 第 6c 期：按步勾选，取消后用剩下的步重算
/** 子集方案：只含 t1 / a1 / s1 里留下的那几步的结果（桩：真后端的子集重算由 `tests/test_vector_edit_plan.py` 看护） */
const subset = (keep: { a?: boolean; t?: boolean; s?: boolean }): VectorEditResult => ({
  ...RESULT,
  objects: [...(keep.t ? [obj({ ...T1, sizePt: 12 })] : []), ...(keep.a ? [obj({ ...A1, strokePt: 0.75 })] : [])],
  deleted: keep.s ? ['s1'] : [],
  echo: [],
  changes: [],
})
const boxes = () => qa('[data-change-group] input[type="checkbox"]') as HTMLInputElement[]
const openDialog = async (key: string) => {
  render(
    <>
      <Live k={key} />
      <ChangePlanDialog />
    </>,
  )
  act(() => useChangePlanStore.getState().openDialog(key))
}
const settleRecompute = async () => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(50)
  })
}

it('清单一行一步，每行有勾选框；全勾着时「应用」可点', async () => {
  const key = await runToReady()
  await openDialog(key)
  expect(boxes()).toHaveLength(3)
  expect(boxes().every((b) => b.checked)).toBe(true)
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(false)
})

it('勾掉一步：用剩下的步重算，重算期间「应用」不可点；应用只写勾上的', async () => {
  const key = await runToReady()
  await openDialog(key)
  let done!: (r: VectorEditResult) => void
  planOps.mockReturnValueOnce(new Promise<VectorEditResult>((r) => (done = r)))
  act(() => boxes()[1].click()) // 取消「字号」那一步
  expect(planOps).toHaveBeenCalledTimes(1)
  expect((planOps.mock.calls[0][1] as { id: string }[]).map((o) => o.id)).toEqual(['a1', 's1'])
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(true) // 重算中
  await act(async () => done(subset({ a: true, s: true })))
  await settleRecompute()
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(false)
  expect(previewPng.mock.calls.length).toBeGreaterThanOrEqual(3) // 出发时两张 + 重算后「修改后」一张
  const pastBefore = doc().past.length
  act(() => void useChangePlanStore.getState().apply(key))
  expect(doc().past.length).toBe(pastBefore + 1) // 仍是一次提交
  const o = (id: string) => doc().doc.objects.find((x) => x.id === id) as unknown as Record<string, number> | undefined
  expect(o('t1')!.sizePt).toBe(8) // 没勾的那步没写
  expect(o('a1')!.strokePt).toBe(0.75)
  expect(o('s1')).toBeUndefined()
  act(() => doc().undo())
  expect(o('t1')!.sizePt).toBe(8)
  expect(o('s1')).toBeDefined() // ⌘Z 一步回到出发时
})

it('后面的步依赖被取消的那步而失败：映回原步号自动取消，清单里写一句原因，不会应用一份坏补丁', async () => {
  const key = await runToReady()
  await openDialog(key)
  // 取消第 0 步后，剩下 [1, 2]：后端说子集里第 1 条（= 原来的第 2 步）找不到对象；去掉它再算 [1]
  planOps
    .mockResolvedValueOnce({ ok: false, errors: [{ code: 'unknown_object', index: 1 }] })
    .mockResolvedValueOnce(subset({ t: true }))
  act(() => boxes()[0].click())
  await settleRecompute()
  expect(planOps).toHaveBeenCalledTimes(2)
  expect((planOps.mock.calls[0][1] as { id: string }[]).map((o) => o.id)).toEqual(['t1', 's1'])
  expect((planOps.mock.calls[1][1] as { id: string }[]).map((o) => o.id)).toEqual(['t1'])
  expect(boxes().map((b) => b.checked)).toEqual([false, true, false]) // 第 2 步自动取消
  expect(qa('[data-change-note]').map((n) => n.textContent)).toEqual(['依赖前一步，已一起取消'])
  act(() => void useChangePlanStore.getState().apply(key))
  const o = (id: string) => doc().doc.objects.find((x) => x.id === id) as unknown as Record<string, number> | undefined
  expect(o('t1')!.sizePt).toBe(12)
  expect(o('a1')!.strokePt).toBe(0.5)
  expect(o('s1')).toBeDefined()
})

it('全部取消：不再请求、「应用」不可点（弹窗与卡片）；勾回来又能应用', async () => {
  const key = await runToReady()
  await openDialog(key)
  planOps.mockResolvedValue(subset({}))
  for (let i = 0; i < 3; i++) {
    act(() => boxes()[i].click())
    await settleRecompute()
  }
  expect(boxes().every((b) => !b.checked)).toBe(true)
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(true)
  const before = JSON.stringify(doc().doc.objects)
  act(() => void useChangePlanStore.getState().apply(key))
  expect(JSON.stringify(doc().doc.objects)).toBe(before)
  planOps.mockResolvedValue(subset({ a: true }))
  act(() => boxes()[0].click())
  await settleRecompute()
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(false)
})

it('老后端的变更没有 op：清单不能勾选（整批要或不要）', async () => {
  const key = await runToReady({ ...RESULT, changes: RESULT.changes!.map((c) => ({ ...c, op: undefined })) })
  await openDialog(key)
  expect(boxes()).toHaveLength(0)
})

it('对比图渲染期间切走了画布：条目收掉，不留永远「生成中」的卡，也能再发指令', async () => {
  let release!: (b: Blob) => void
  previewPng.mockReset().mockReturnValue(new Promise<Blob>((r) => (release = r)))
  getPlan.mockResolvedValue({ plan_id: 'vp1', state: 'ready', plan: RESULT })
  const key = runVectorEdit('改', ['t1', 'a1'])!
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500) // 方案回来了，对比图还在画
  })
  expect(entryOf(key).status).toBe('generating')
  const canvas = doc().activeCanvasId
  act(() => useDocumentStore.setState({ activeCanvasId: 'other_canvas' }))
  await act(async () => {
    release(new Blob(['x'], { type: 'image/png' }))
    await vi.advanceTimersByTimeAsync(50)
  })
  expect(entryOf(key)).toBeUndefined()
  act(() => useDocumentStore.setState({ activeCanvasId: canvas }))
  previewPng.mockReset().mockResolvedValue(new Blob(['x'], { type: 'image/png' }))
  expect(runVectorEdit('再来', ['t1'])).not.toBeNull() // 一次一份的锁没挂着
})

const ORDER_ONLY: VectorEditResult = {
  ok: true,
  errors: [],
  objects: [],
  deleted: [],
  order: ['p1', 'a1', 's1', 't1'],
  reordered: true,
  echo: ['文字：移到最前'],
  changes: [{ id: 't1', field: 'z', before: 1, after: 3 }],
  checks: [],
  layout_groups: null,
  ops: [{ op: 'order', id: 't1', to: 'front' }],
  unhandled: [],
}

it('只改层级的方案：应用后是「已应用」，撤销回到待确认；基线带上顺序', async () => {
  const key = await runToReady(ORDER_ONLY)
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('ready')
  const before = ids()
  act(() => void useChangePlanStore.getState().apply(key))
  expect(ids().filter((i) => i !== 'pt1')).toEqual(['p1', 'a1', 's1', 't1'])
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('applied')
  act(() => doc().undo())
  expect(ids()).toEqual(before)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('ready')
})

it('只改层级的方案：出发后用户自己调过这些对象的上下顺序 = 图改过了，不应用', async () => {
  const key = await runToReady(ORDER_ONLY)
  act(() =>
    doc().commit(literal('调层级'), (d) => {
      const i = d.objects.findIndex((o) => o.id === 'a1')
      const [a] = d.objects.splice(i, 1)
      d.objects.unshift(a)
    }),
  )
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('stale')
})

it('重算失败：「应用」不可点（旧方案里有用户勾掉的步），给一句话和「重试」；重试成功后恢复且只写勾上的', async () => {
  const key = await runToReady()
  await openDialog(key)
  planOps.mockRejectedValueOnce(new Error('down'))
  act(() => boxes()[1].click())
  await settleRecompute()
  expect(q('[data-change-plan-vector-failed]')!.textContent).toContain('没能更新')
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(true)
  const before = JSON.stringify(doc().doc.objects)
  let out = ''
  act(() => {
    out = useChangePlanStore.getState().apply(key) // 即使绕过按钮也不写
  })
  expect(out).toBe('failed')
  expect(JSON.stringify(doc().doc.objects)).toBe(before)
  planOps.mockResolvedValueOnce(subset({ a: true, s: true }))
  act(() => q<HTMLButtonElement>('[data-change-plan-vector-retry]')!.click())
  await settleRecompute()
  expect(q('[data-change-plan-vector-failed]')).toBeNull()
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(false)
  act(() => void useChangePlanStore.getState().apply(key))
  const o = (id: string) => doc().doc.objects.find((x) => x.id === id) as unknown as Record<string, number> | undefined
  expect(o('t1')!.sizePt).toBe(8)
  expect(o('a1')!.strokePt).toBe(0.75)
})

it('重算失败后勾回上一次算成功的状态：不再请求，恢复可应用', async () => {
  const key = await runToReady()
  await openDialog(key)
  planOps.mockRejectedValueOnce(new Error('down'))
  act(() => boxes()[1].click())
  await settleRecompute()
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(true)
  const calls = planOps.mock.calls.length
  act(() => boxes()[1].click()) // 勾回原状
  await settleRecompute()
  expect(planOps.mock.calls.length).toBe(calls)
  expect(q('[data-change-plan-vector-failed]')).toBeNull()
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(false)
})

it('非样式字段各有准确的叫法：编组 / 取消编组、锁定、隐藏、名字，真没见过的键才落到「样式」', async () => {
  const { changeGroups } = await import('@/lib/vectorChanges')
  const snap = snapshotOf(doc().doc, 'c1')
  const lines = (changes: NonNullable<VectorEditResult['changes']>) => changeGroups(snap, { ...RESULT, changes }).map((g) => g.lines.map((l) => l.label))
  expect(lines([{ id: 't1', field: 'groupId', before: undefined, after: 'g1', op: 0 }, { id: 't1', field: 'groupPath', before: undefined, after: ['g1'], op: 0 }])).toEqual([['编组']])
  expect(lines([{ id: 't1', field: 'groupId', before: 'g1', after: undefined, op: 0 }, { id: 't1', field: 'groupPath', before: ['g1'], after: undefined, op: 0 }])).toEqual([['取消编组']])
  expect(lines([{ id: 't1', field: 'locked', before: false, after: true, op: 0 }, { id: 't1', field: 'hidden', before: false, after: true, op: 0 }, { id: 't1', field: 'name', before: 'a', after: 'b', op: 0 }])).toEqual([['锁定', '隐藏', '名字']])
  expect(lines([{ id: 'a1', field: 'headEnd', before: 'none', after: 'arrow', op: 0 }, { id: 'a1', field: 'someFutureKey', before: 1, after: 2, op: 0 }])).toEqual([['终点端型', '样式']])
})

it('勾掉一步、子集算完而对比图还在画时又勾回来：手里的方案恢复成整份（勾选、方案、对比图一起换），应用写的是全量', async () => {
  const key = await runToReady()
  await openDialog(key)
  planOps.mockResolvedValueOnce(subset({ a: true, s: true }))
  let release!: (b: Blob) => void
  previewPng.mockReset().mockReturnValueOnce(new Promise<Blob>((r) => (release = r)))
  act(() => boxes()[1].click()) // 勾掉「字号」
  await settleRecompute() // 子集算完了，对比图还没画好
  act(() => boxes()[1].click()) // 勾回来
  await settleRecompute()
  expect(boxes().every((b) => b.checked)).toBe(true)
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(false)
  await act(async () => {
    release(new Blob(['x'], { type: 'image/png' })) // 迟到的子集对比图不能再改任何东西
    await vi.advanceTimersByTimeAsync(50)
  })
  act(() => void useChangePlanStore.getState().apply(key))
  const o = (id: string) => doc().doc.objects.find((x) => x.id === id) as unknown as Record<string, number> | undefined
  expect(o('t1')!.sizePt).toBe(12) // 勾选和显示都是全量，应用也是全量
  expect(o('a1')!.strokePt).toBe(0.75)
  expect(o('s1')).toBeUndefined()
})

it('同一时序但迟到的子集对比图画失败：也不能把用户勾回的那步再取消，应用写的仍是全量', async () => {
  const key = await runToReady()
  await openDialog(key)
  planOps.mockResolvedValueOnce(subset({ a: true, s: true }))
  let fail!: (e: unknown) => void
  previewPng.mockReset().mockReturnValueOnce(new Promise<Blob>((_, r) => (fail = r)))
  act(() => boxes()[1].click()) // 勾掉「字号」
  await settleRecompute() // 子集算完了，对比图还没画好
  act(() => boxes()[1].click()) // 勾回来
  await settleRecompute()
  await act(async () => {
    fail(new Error('preview failed')) // 迟到的子集对比图失败了，也不能改任何东西
    await vi.advanceTimersByTimeAsync(50)
  })
  expect(boxes().every((b) => b.checked)).toBe(true)
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(false)
  act(() => void useChangePlanStore.getState().apply(key))
  const o = (id: string) => doc().doc.objects.find((x) => x.id === id) as unknown as Record<string, number> | undefined
  expect(o('t1')!.sizePt).toBe(12)
  expect(o('a1')!.strokePt).toBe(0.75)
  expect(o('s1')).toBeUndefined()
})

it('部分勾选只发有改动行的步：原方案里没产生改动的步（同值再设一次）不会在用户取消了前一次之后生效', async () => {
  const same: VectorEditResult = {
    ...RESULT,
    objects: [obj({ ...T1, sizePt: 12, color: '#ff0000' })],
    deleted: [],
    echo: [],
    changes: [
      { id: 't1', field: 'sizePt', before: 8, after: 12, op: 0 },
      { id: 't1', field: 'color', before: '#000000', after: '#ff0000', op: 2 },
    ],
    ops: [{ op: 'set', id: 't1', set: { sizePt: 12 } }, { op: 'set', id: 't1', set: { sizePt: 12 } }, { op: 'set', id: 't1', set: { color: '#ff0000' } }],
  }
  const key = await runToReady(same)
  await openDialog(key)
  expect(boxes()).toHaveLength(2) // 第 1 步没有改动行
  planOps.mockResolvedValueOnce({ ...same, objects: [obj({ ...T1, color: '#ff0000' })], changes: [] })
  act(() => boxes()[0].click()) // 取消「字号」
  await settleRecompute()
  expect((planOps.mock.calls[0][1] as { set: object }[]).map((o) => o.set)).toEqual([{ color: '#ff0000' }]) // 没把第二次 sizePt 带进去
  act(() => void useChangePlanStore.getState().apply(key))
  const t = doc().doc.objects.find((x) => x.id === 't1') as unknown as Record<string, unknown>
  expect(t.sizePt).toBe(8)
  expect(t.color).toBe('#ff0000')
  // 全勾时发的是原始全量
  act(() => doc().undo())
  planOps.mockClear()
})

// ---------------------------------------------------------------- 3a：新增标注的依据与重算上下文
const STAR = obj({ id: 'n_star', type: 'text', x: 5, y: 5, w: 4, h: 4, text: '**', sizePt: 8 })
const ADD_RESULT: VectorEditResult = {
  ...RESULT,
  objects: [STAR, obj({ ...A1, strokePt: 0.75 })],
  deleted: [],
  order: ['p1', 't1', 'a1', 's1', 'n_star'],
  echo: [],
  changes: [
    { id: 'n_star', added: true, depends_on: ['p1'], op: 0 },
    { id: 'a1', field: 'strokePt', before: 0.5, after: 0.75, op: 1 },
  ],
  ops: [{ op: 'add', items: [] }, { op: 'set', id: 'a1' }],
  unhandled: [],
}

it('新增标注依赖的子图被挪过：卡片是「图改过了」，应用不动文档；没挪就正常应用', async () => {
  const key = await runToReady(ADD_RESULT)
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('ready')
  act(() =>
    doc().commit(literal('挪子图'), (d) => {
      ;(d.objects.find((o) => o.id === 'p1') as unknown as { x: number }).x = 7
    }),
  )
  expect(q('[data-change-plan-card]')!.dataset.changePlanCard).toBe('stale')
  const before = JSON.stringify(doc().doc.objects)
  let out = ''
  act(() => {
    out = useChangePlanStore.getState().apply(key)
  })
  expect(out).toBe('stale')
  expect(JSON.stringify(doc().doc.objects)).toBe(before)
})

it('新增标注依赖的子图没动：正常应用，新对象落进画布，⌘Z 一步撤回', async () => {
  const key = await runToReady(ADD_RESULT)
  render(<Live k={key} />)
  const before = ids()
  act(() => void useChangePlanStore.getState().apply(key))
  expect(ids()).toContain('n_star')
  act(() => doc().undo())
  expect(ids()).toEqual(before)
})

it('勾掉另一步重算：请求带上出发时的原话与 confirmed，已按原话收下的新增标注仍在、可应用', async () => {
  const key = await runToReady(ADD_RESULT)
  await openDialog(key)
  planOps.mockResolvedValueOnce({ ...ADD_RESULT, objects: [STAR], changes: [], order: ['p1', 't1', 'a1', 's1', 'n_star'] })
  act(() => boxes()[1].click()) // 勾掉「线宽」
  await settleRecompute()
  const ctx = planOps.mock.calls[0][2] as { instruction_text: string; confirmed: string[] }
  expect(ctx.instruction_text).toBe('把标题放大、箭头加粗、删掉方框')
  expect(ctx.confirmed).toEqual([])
  expect(q<HTMLButtonElement>('[data-change-plan-confirm]')!.disabled).toBe(false)
  act(() => void useChangePlanStore.getState().apply(key))
  expect(ids()).toContain('n_star')
  expect((doc().doc.objects.find((o) => o.id === 'a1') as unknown as { strokePt: number }).strokePt).toBe(0.5)
})


// ---------------------------------------------------------------- 3c：新增项、需要确认、没量到、量图阶段
const ARROW_NEW = obj({
  id: 'n_arrow',
  type: 'arrow',
  name: 'peak',
  x: 20,
  y: 20,
  w: 10,
  h: 5,
  anchor: { v: 1, by: 'agent', anchors: [{ role: 'to', data: { panel: 'p1', axes: 'axes_0', x: 10, y: 0.8 } }, { role: 'from', panel: { id: 'p1', point: 'ne' } }] },
})
const ADD_OPS = [{ op: 'add', items: [{ kind: 'arrow', name: 'peak' }] }]
const addResult = (extra: Partial<VectorEditResult> = {}): VectorEditResult => ({
  ...RESULT,
  objects: [ARROW_NEW],
  deleted: [],
  order: ['p1', 't1', 'a1', 's1', 'n_arrow'],
  echo: [],
  changes: [{ id: 'n_arrow', added: true, depends_on: ['p1'], op: 0 }],
  ops: ADD_OPS,
  unhandled: [],
  ...extra,
})
const STAR_OP = { op: 'add', items: [{ kind: 'text', name: 'sig', text: '**' }] }
const STAR_UNHANDLED = { reason: 'x', code: 'needs_confirmation', field: 'sig', op: STAR_OP }

it('新增项写清是什么、锚在哪：对象叫法 + 子图叫法（第 N 张图）+ 方位，不出现 id 与短号', async () => {
  const key = await runToReady(addResult())
  await openDialog(key)
  const row = qa('[data-change-group]')[0]
  const text = row.textContent!
  expect(text).toContain('新增箭头「peak」')
  expect(text).toContain('放在')
  expect(text).toContain('第 1 张图的数据点（10，0.8）')
  expect(text).toContain('第 1 张图右上角')
  for (const raw of ['n_arrow', 'p1', 'P1', 'axes_0']) expect(text).not.toContain(raw)
})

it('需要你确认：统计标注没核到原话 = 一句话加「按我说的加」；点了带 confirmed 重算、补进被丢掉的那步，之后可应用', async () => {
  const key = await runToReady(addResult({ unhandled: [STAR_UNHANDLED] }))
  await openDialog(key)
  const row = q('[data-change-plan-unhandled]')!
  expect(row.textContent).toContain('你没提「**」，这次先没加')
  const btn = q<HTMLButtonElement>('[data-change-plan-confirm-item]')!
  expect(btn.textContent).toBe('还是加上')
  const star = obj({ id: 'n_star', type: 'text', x: 5, y: 5, w: 4, h: 4, text: '**', sizePt: 8 })
  planOps.mockResolvedValueOnce(
    addResult({ objects: [ARROW_NEW, star], order: ['p1', 't1', 'a1', 's1', 'n_arrow', 'n_star'], changes: [{ id: 'n_arrow', added: true, op: 0 }, { id: 'n_star', added: true, op: 1 }] }),
  )
  await act(async () => {
    btn.click()
    await vi.advanceTimersByTimeAsync(50)
  })
  const [canvasArg, opsArg, ctxArg] = planOps.mock.calls[0] as [unknown, unknown[], { confirmed: string[]; instruction_text: string }]
  void canvasArg
  expect(opsArg).toEqual([...ADD_OPS, STAR_OP])
  expect(ctxArg.confirmed).toEqual(['sig'])
  expect(ctxArg.instruction_text).toBe('把标题放大、箭头加粗、删掉方框')
  expect(entryOf(key).status).toBe('ready')
  expect(q('[data-change-plan-confirm-item]')).toBeNull() // 这一行没了
  act(() => useChangePlanStore.getState().openDialog(key))
  act(() => void useChangePlanStore.getState().apply(key))
  expect(ids()).toContain('n_star')
})

it('只有统计标注需要确认（别的都做不了）：失败卡里也有「按我说的加」，点了出方案', async () => {
  const key = await runToReady({ ok: true, errors: [], objects: [], deleted: [], echo: [], changes: [], ops: [], unhandled: [STAR_UNHANDLED] })
  render(<Live k={key} />)
  expect(q('[data-change-plan-card]')!.dataset.changePlanCode).toBe('change_plan_empty')
  const star = obj({ id: 'n_star', type: 'text', x: 5, y: 5, w: 4, h: 4, text: '**', sizePt: 8 })
  planOps.mockResolvedValueOnce({ ...RESULT, objects: [star], deleted: [], order: ['p1', 't1', 'a1', 's1', 'n_star'], echo: [], changes: [{ id: 'n_star', added: true, op: 0 }], unhandled: [] })
  await act(async () => {
    q<HTMLButtonElement>('[data-change-plan-confirm-item]')!.click()
    await vi.advanceTimersByTimeAsync(50)
  })
  expect(entryOf(key).status).toBe('ready')
  expect((planOps.mock.calls[0][1] as unknown[]).length).toBe(1)
})

it('统计标注来源写成「数据」：一句话说明本期不收，没有按钮', async () => {
  const key = await runToReady(addResult({ unhandled: [{ reason: 'x', code: 'provenance_data', field: 'sig', op: STAR_OP }] }))
  await openDialog(key)
  expect(q('[data-change-plan-unhandled]')!.textContent).toContain('缺少可核对的数据')
  expect(q('[data-change-plan-confirm-item]')).toBeNull()
})

it('没量到：卡上一行灰字，子图用界面叫法；冻结的说「量不了」', async () => {
  const key = await runToReady(addResult({ unmeasured: { P1: 'export_failed' } }))
  render(<Live k={key} />)
  expect(q('[data-change-plan-unmeasured]')!.textContent).toBe('第 1 张图测量失败，标注暂按图框放置')
  const { vectorUnmeasuredLine } = await import('./changePlanModel')
  const line = (unmeasured: Record<string, string>) => vectorUnmeasuredLine({ vector: { result: { ...RESULT, unmeasured } } as never })
  expect(line({ P2: 'composed_from_snapshot', P3: 'no_script' })).toBe('第 2 张图和第 3 张图无法测量（冻结或没有脚本），标注先按图框放')
  expect(line({ P2: 'composed_from_snapshot', P3: 'export_failed' })).toBe('第 2 张图和第 3 张图测量失败，标注暂按图框放置')
  expect(line({})).toBeNull()
})

it('截图发给了 AI：卡上一行灰字（用户批准的一句），只出现一次；没真发 / 之后别的卡都不出现', async () => {
  const { resetScreenshotNote, vectorScreenshotLine } = await import('./changePlanModel')
  resetScreenshotNote()
  const noShot = await runToReady(addResult({}))
  render(<Live k={noShot} />)
  expect(q('[data-change-plan-screenshot]')).toBeNull() // 没真把截图发出去：不出现，也不占掉「一次」
  const key = await runToReady(addResult({ screenshots_sent: true }))
  render(<Live k={key} />)
  const said = '截图会发给你连接的 AI，Tavotto 不保存。'
  expect(q('[data-change-plan-screenshot]')!.textContent).toBe(said)
  expect(q('[data-change-plan-screenshot]')!.getAttribute('title')).toBe('画图时，每一轮画好后这一块画布的截图会发给你连接的 AI，它才能看图修改；截图只在这次会话里使用，Tavotto 不会另外保存或上传。')
  // 同一张卡重绘仍在；换一张卡就不再出现
  const entry = (k: string) => ({ key: k, vector: { result: { ...RESULT, screenshots_sent: true } } as never })
  expect(vectorScreenshotLine(entry(key))).toBe(said)
  expect(vectorScreenshotLine(entry('another-card'))).toBeNull()
  // 存储取不到（隐私窗口等）：不抛，本页面内仍只一次
  resetScreenshotNote()
  const get = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw new Error('blocked')
  })
  const set = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('blocked')
  })
  expect(vectorScreenshotLine(entry('c1'))).toBe(said)
  expect(vectorScreenshotLine(entry('c2'))).toBeNull()
  get.mockRestore()
  set.mockRestore()
  resetScreenshotNote()
})

it('带参考图复刻：灰字换成带「参考图」的那句（用户批准原文），悬停给复刻完整说明；它与普通那句各出现一次、不互相占掉', async () => {
  const { resetScreenshotNote, vectorScreenshotLine, vectorScreenshotTitle } = await import('./changePlanModel')
  resetScreenshotNote()
  const entry = (k: string, extra: object) => ({ key: k, vector: { result: { ...RESULT, screenshots_sent: true, ...extra } } as never })
  // 只有 reference_sent 没有 screenshots_sent（截图没画成、参考图确实发出去了）：照样出现带「参考图」的那句——图发出去了就要说
  expect(vectorScreenshotLine({ key: 'x', vector: { result: { ...RESULT, reference_sent: true } } as never })).toBe('参考图和截图会发给你连接的 AI，Tavotto 不保存。')
  resetScreenshotNote()
  const key = await runToReady(addResult({ screenshots_sent: true, reference_sent: true }))
  render(<Live k={key} />)
  expect(q('[data-change-plan-screenshot]')!.textContent).toBe('参考图和截图会发给你连接的 AI，Tavotto 不保存。')
  expect(q('[data-change-plan-screenshot]')!.getAttribute('title')).toBe('「参考图复刻」会把你选的参考图、你写的要求，以及每一轮画好后这一块画布的截图发给你连接的 AI，它才能看图对照着画；这些图只在这次会话里使用，Tavotto 不会另外保存或上传。')
  expect(vectorScreenshotTitle(entry(key, { reference_sent: true }))).toContain('参考图复刻')
  expect(vectorScreenshotLine(entry('other', { reference_sent: true }))).toBeNull() // 复刻那句只一次
  // 普通那句不受影响：还没出现过，第一次照常出现原句
  expect(vectorScreenshotLine(entry('plain', {}))).toBe('截图会发给你连接的 AI，Tavotto 不保存。')
  expect(vectorScreenshotTitle(entry('plain', {}))).toContain('画图时')
  resetScreenshotNote()
})

it('附了参考图却没能给到模型：一句灰字（用户批准的原文），每次都出现；rejected 与 unreadable 同一句；没有该字段就没有这一行', async () => {
  const { vectorReferenceUnseenLine } = await import('./changePlanModel')
  const line = (why?: string) => vectorReferenceUnseenLine({ vector: { result: { ...RESULT, ...(why ? { reference_unseen: why } : {}) } } as never })
  expect(line()).toBeNull()
  expect(line('unsupported')).toBe('当前连接的模型无法查看图片，本次未参照所附图片绘制。')
  expect(line('too_large')).toBe('所附图片超过 10 MB，本次未参照该图绘制；请缩小后重试。')
  expect(line('unreadable')).toBe('无法读取所附图片，本次未参照该图绘制。')
  expect(line('rejected')).toBe('当前连接的模型无法查看图片，本次未参照所附图片绘制。') // 服务端拒收 = 模型看不了图，同一句
  expect(line('rejected')).toBe(line('unsupported'))
  expect(line('rejected')).not.toBe(line('unreadable'))
  expect(line('unsupported')).toBe(line('unsupported')) // 不是「只出现一次」的外发说明：每次都说
  const key = await runToReady(addResult({ reference_unseen: 'unsupported' }))
  render(<Live k={key} />)
  const row = q('[data-change-plan-reference-unseen]')!
  expect(row.textContent).toBe('当前连接的模型无法查看图片，本次未参照所附图片绘制。')
  expect(row.dataset.changePlanReferenceUnseen).toBe('unsupported')
  expect(q('[data-change-plan-screenshot]')).toBeNull() // 没发图：外发说明不出现
})

it('量图阶段：生成中的清单多一步「量图」，按后端阶段勾；没有可量的子图就没有这一步', async () => {
  const steps = () => qa('[data-task-step]').map((x) => `${x.dataset.taskStep}:${x.dataset.stepState}`)
  createPlan.mockResolvedValue({ plan_id: 'vp1', state: 'running', phase: 'measure' })
  getPlan.mockResolvedValue({ plan_id: 'vp1', state: 'running', phase: 'measure' })
  const key = runVectorEdit('改', ['t1'])!
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10)
  })
  render(<Live k={key} />)
  expect(steps()).toEqual(['measure:active', 'model:pending', 'plan:pending'])
  getPlan.mockResolvedValue({ plan_id: 'vp1', state: 'running', phase: 'model' })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500)
  })
  expect(steps()).toEqual(['measure:done', 'model:active', 'plan:pending'])
  expect(q('[data-change-plan-generating]')).not.toBeNull()
})

it('没有可量的子图：生成中只有两步', async () => {
  createPlan.mockResolvedValue({ plan_id: 'vp1', state: 'running', phase: 'model' })
  getPlan.mockResolvedValue({ plan_id: 'vp1', state: 'running', phase: 'model' })
  const key = runVectorEdit('改', ['t1'])!
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10)
  })
  render(<Live k={key} />)
  expect(qa('[data-task-step]').map((x) => `${x.dataset.taskStep}:${x.dataset.stepState}`)).toEqual(['model:active', 'plan:pending'])
})

it('确认之后再勾掉别的步重算：请求仍带着 confirmed，已确认的统计标注不会又被拒', async () => {
  const key = await runToReady(addResult({ unhandled: [STAR_UNHANDLED] }))
  await openDialog(key)
  const star = obj({ id: 'n_star', type: 'text', x: 5, y: 5, w: 4, h: 4, text: '**', sizePt: 8 })
  const both = addResult({ objects: [ARROW_NEW, star], order: ['p1', 't1', 'a1', 's1', 'n_arrow', 'n_star'], changes: [{ id: 'n_arrow', added: true, op: 0 }, { id: 'n_star', added: true, op: 1 }] })
  planOps.mockResolvedValueOnce(both)
  await act(async () => {
    q<HTMLButtonElement>('[data-change-plan-confirm-item]')!.click()
    await vi.advanceTimersByTimeAsync(50)
  })
  act(() => useChangePlanStore.getState().openDialog(key))
  planOps.mockResolvedValueOnce({ ...both, objects: [star], changes: [] })
  act(() => boxes()[0].click()) // 勾掉箭头那一步
  await settleRecompute()
  const ctx = planOps.mock.calls[1][2] as { confirmed: string[] }
  expect(ctx.confirmed).toEqual(['sig'])
  expect((planOps.mock.calls[1][1] as unknown[])).toEqual([STAR_OP])
})


const STAR_NEW = () => obj({ id: 'n_star', type: 'text', x: 5, y: 5, w: 4, h: 4, text: '**', sizePt: 8 })
const clickConfirmItem = async () => {
  await act(async () => {
    q<HTMLButtonElement>('[data-change-plan-confirm-item]')!.click()
    await vi.advanceTimersByTimeAsync(50)
  })
}

it('先取消一步、再「还是加上」：确认重算基于完整补丁，勾选按原编号带过去（保留的步仍可勾、取消的步仍在清单里）', async () => {
  const key = await runToReady({ ...RESULT, unhandled: [STAR_UNHANDLED] })
  await openDialog(key)
  // 取消第 0 步（红箭头线宽）：子集重算只剩 op1、op2
  planOps.mockResolvedValueOnce({ ...RESULT, objects: [obj({ ...T1, sizePt: 12 })], changes: RESULT.changes!.filter((c) => c.op !== 0), ops: [RESULT.ops![1], RESULT.ops![2]] })
  act(() => boxes()[0].click())
  await settleRecompute()
  expect(boxes()[0].checked).toBe(false)
  // 确认：完整的三步 + 补进的那一步（不是发布出来的子集）
  const full = { ...RESULT, objects: [...(RESULT.objects ?? []), STAR_NEW()], order: ['p1', 't1', 'a1', 'n_star'], changes: [...RESULT.changes!, { id: 'n_star', added: true, op: 3 }], ops: [...RESULT.ops!, STAR_OP], unhandled: [] }
  planOps.mockResolvedValueOnce(full) // 确认那次（全勾）
  planOps.mockResolvedValue({ ...full, objects: [obj({ ...T1, sizePt: 12 }), STAR_NEW()], changes: full.changes.filter((c) => c.op !== 0) }) // 保持取消 op0 的重算
  await clickConfirmItem()
  expect(planOps.mock.calls[1][1]).toEqual([...RESULT.ops!, STAR_OP])
  act(() => useChangePlanStore.getState().openDialog(key))
  await settleRecompute()
  expect(boxes()).toHaveLength(4)
  expect(boxes().map((b) => [b.checked, b.disabled])).toEqual([[false, false], [true, false], [true, false], [true, false]])
  // 取消状态是 op0 的，不是被挪了位置的另一步；最后发出去的子集不含 op0
  expect((planOps.mock.calls.at(-1)![1] as unknown[]).length).toBe(3)
  expect(planOps.mock.calls.at(-1)![1]).not.toContain(RESULT.ops![0])
})

it('一条里两个统计文字都要确认：依次确认两次，都加上、可应用（不在第二个上原地打转）', async () => {
  const OP2 = { op: 'add', items: [{ kind: 'text', name: 'sig', text: '**' }, { kind: 'text', name: 'sig2', text: 'n.s.' }] }
  const key = await runToReady(addResult({ unhandled: [{ reason: 'x', code: 'needs_confirmation', field: 'sig', op: OP2 }] }))
  await openDialog(key)
  // 第一次确认：带 sig，后端对 sig2 回 needs_confirmation（拒收这一条）；然后用完整补丁重算（不含这一条）
  planOps.mockResolvedValueOnce({ ok: false, errors: [{ code: 'needs_confirmation', index: 1, field: 'sig2' }] })
  planOps.mockResolvedValueOnce(addResult())
  await clickConfirmItem()
  expect(planOps.mock.calls[0][2]).toMatchObject({ confirmed: ['sig'] })
  expect(planOps.mock.calls[1][1]).toEqual(ADD_OPS)
  expect(planOps.mock.calls[1][2]).toMatchObject({ confirmed: ['sig'] })
  expect(entryOf(key).status).toBe('ready')
  act(() => useChangePlanStore.getState().openDialog(key))
  expect(q('[data-change-plan-unhandled]')!.textContent).toContain('这次先没加') // 第二个作为新的一行
  // 第二次确认：confirmed 累积成 [sig, sig2]，两个都加上
  const two = [obj({ id: 'n_a', type: 'text', x: 1, y: 1, w: 3, h: 3, text: '**' }), obj({ id: 'n_b', type: 'text', x: 9, y: 1, w: 3, h: 3, text: 'n.s.' })]
  planOps.mockResolvedValueOnce(addResult({ objects: [ARROW_NEW, ...two], order: ['p1', 't1', 'a1', 's1', 'n_arrow', 'n_a', 'n_b'], changes: [{ id: 'n_arrow', added: true, op: 0 }, { id: 'n_a', added: true, op: 1 }, { id: 'n_b', added: true, op: 1 }], ops: [...ADD_OPS, OP2] }))
  await clickConfirmItem()
  expect(planOps.mock.calls[2][2]).toMatchObject({ confirmed: ['sig', 'sig2'] })
  expect(entryOf(key).status).toBe('ready')
  expect(q('[data-change-plan-confirm-item]')).toBeNull()
  act(() => void useChangePlanStore.getState().apply(key))
  expect(ids()).toEqual(expect.arrayContaining(['n_a', 'n_b']))
})

it('点了「还是加上」后、回包前切走画布：条目收掉，回来不卡死、能再发指令', async () => {
  const key = await runToReady(addResult({ unhandled: [STAR_UNHANDLED] }))
  await openDialog(key)
  let release!: (r: VectorEditResult) => void
  planOps.mockReturnValueOnce(new Promise<VectorEditResult>((r) => (release = r)))
  act(() => q<HTMLButtonElement>('[data-change-plan-confirm-item]')!.click())
  expect(entryOf(key).status).toBe('generating')
  const canvas = doc().activeCanvasId
  act(() => useDocumentStore.setState({ activeCanvasId: 'other_canvas' }))
  await act(async () => {
    release(addResult())
    await vi.advanceTimersByTimeAsync(50)
  })
  expect(entryOf(key)).toBeUndefined()
  act(() => useDocumentStore.setState({ activeCanvasId: canvas }))
  expect(runVectorEdit('再来', ['t1'])).not.toBeNull()
})


it('摘要与弹窗标题的数 = 实际改动的对象数：新增项依赖的子图（depends_on）只进基线核对，不进计数', async () => {
  const { touchedCount } = await import('@/lib/vectorEdit')
  const r = addResult() // 新增 1 个箭头，依赖 p1
  expect(touchedCount(r)).toBe(1)
  const key = await runToReady(r)
  render(
    <>
      <Live k={key} />
      <ChangePlanDialog />
    </>,
  )
  expect(q('[data-change-plan-card]')!.textContent).toContain('改了 1 个对象')
  act(() => useChangePlanStore.getState().openDialog(key))
  expect(q('[data-change-plan-list] > p')!.textContent).toContain('改动 · 1 个对象')
  expect(qa('[data-change-group]')).toHaveLength(1)
  // 加上一个被改的对象和一个删掉的：2 + 1，依赖的子图仍不算
  expect(touchedCount(addResult({ objects: [ARROW_NEW, obj({ ...T1, sizePt: 12 })], deleted: ['s1'], changes: [...(r.changes ?? []), { id: 't1', field: 'sizePt', before: 8, after: 12, op: 1 }, { id: 's1', deleted: true, op: 2 }] }))).toBe(3)
})

it('没量到的子图上放的标注，说「放在第 N 张图外框…」', async () => {
  const key = await runToReady(addResult({ unmeasured: { P1: 'export_failed' } }))
  await openDialog(key)
  expect(qa('[data-change-group]')[0].textContent).toContain('放在第 1 张图外框')
})

it('一步改了很多个对象：只点名第一个，相同的改动合成一行', async () => {
  const { changeGroups } = await import('@/lib/vectorChanges')
  const many = Array.from({ length: 269 }, (_, i) => obj({ id: `m${i}`, type: 'shape', x: i, y: 0, w: 1, h: 1, strokePt: 1, name: `珠子${i + 1}` }))
  const snap = snapshotOf({ ...useDocumentStore.getState().doc, objects: many } as never, 'c')
  const changes = many.map((o, i) => ({ id: o.id, field: 'fill', before: i < 200 ? '#ffffff' : '#000000', after: '#ff0000', op: 0 }))
  const [g, ...rest] = changeGroups(snap, { ...RESULT, objects: many, changes, unhandled: [] })
  expect(rest).toEqual([])
  expect(g.subject).toContain('珠子1')
  expect(g.subject).not.toContain('珠子2')
  expect(g.subject).toContain('269')
  // 改之前颜色不一：只写结果一行；全部改到了，不再重复数量
  expect(g.lines.map((l) => [l.before?.text, l.after?.text, l.extra])).toEqual([[undefined, '#FF0000', undefined]])
  // 改之前都一样：前后都写；只有一部分改了某一项：写几处
  const same = changes.map((c) => ({ ...c, before: '#ffffff' }))
  const [h] = changeGroups(snap, { ...RESULT, objects: many, changes: [...same, { id: 'm0', field: 'strokePt', before: 1, after: 2, op: 0 }], unhandled: [] })
  expect(h.lines.map((l) => [l.before?.text, l.after?.text, l.extra])).toEqual([['#FFFFFF', '#FF0000', undefined], ['1 pt', '2 pt', '1 处']])
})

it('选中的太多、有几个没处理：卡上按码说一句，带数量', () => {
  const [u] = unhandledViews({ kind: 'vector', vector: { result: { ...RESULT, unhandled: [{ code: 'selection_too_large', reason: 'x', count: 931 }] } } } as never)
  expect(u.text).toContain('931')
  expect(u.text).toContain('分批选中')
})

it('只新增、不改旧对象的方案：写进去之后不再算「待确认」（否则能再应用一次、画出两份）；删掉其中一个仍算已应用，全撤回才回到待确认', () => {
  const snap = snapshotOf(doc().doc, 'c1')
  const base = doc().doc.objects
  const fresh = ['n1', 'n2'].map((id) => ({ ...base.find((o) => o.type !== 'panel')!, id }))
  const added = { ...RESULT, objects: fresh, deleted: [], changes: [], reordered: false, order: undefined } as unknown as typeof RESULT
  expect(baselineHolds(snap, added, base)).toBe(true)
  expect(landedHolds(snap, added, base)).toBe(false)
  for (const now of [[...base, ...fresh], [...base, fresh[0]]]) {
    expect(baselineHolds(snap, added, now)).toBe(false)
    expect(landedHolds(snap, added, now)).toBe(true)
  }
})

it('一句话改整张机理图：预览画整页，提醒不算「没改」且整句显示，这次的关系可以核对', async () => {
  const link = { n: 1, from: '泵', to: '储罐', what: '', issue: null, boxes: [[10, 10, 5, 1]] }
  const note = '已按要求放在这里，但与常见结构不同，建议确认位置'
  const key = await runToReady({ ...RESULT, ops: [{ op: 'edit_drawing', passes: [[]] }], unhandled: [{ reason: note, done: true }], links: [link] } as unknown as VectorEditResult)
  const page = doc().doc.page
  expect(previewPng).toHaveBeenCalledTimes(2)
  for (const [seg] of previewPng.mock.calls) expect(seg).toMatchObject({ page_w_mm: page.w, page_h_mm: page.h })
  render(
    <>
      <Live k={key} />
      <ChangePlanDialog />
    </>,
  )
  const card = q('[data-change-plan-card]')!
  expect(card.textContent).toContain('改了 3 个对象')
  expect(card.textContent).not.toContain('没改')
  expect(q('[data-drawing-links-open]')).not.toBeNull()
  act(() => useChangePlanStore.getState().openDialog(key))
  const row = q('[data-change-plan-unhandled]')!
  expect(row.textContent).toContain(note)
  expect(row.querySelector('.truncate')).toBeNull()
})

it('补画没回来：清单里一行说缺几处和名字，悬停能看到整句', async () => {
  const names = ['孔道剖面', '电极界面放大']
  const key = await runToReady({ ...RESULT, unhandled: [{ reason: '', code: 'detail_missing', count: 2, names }] })
  render(
    <>
      <Live k={key} />
      <ChangePlanDialog />
    </>,
  )
  act(() => useChangePlanStore.getState().openDialog(key))
  const [row] = qa('[data-change-plan-unhandled]')
  expect(row.textContent).toContain('以下 2 处细节未能画出：孔道剖面、电极界面放大')
  for (const name of names) expect(row.getAttribute('title')).toContain(name)
})

it('补画没回来的那一行换行显示（最多三行），悬停里名字一个不少；别的行照旧一行', async () => {
  const names = Array.from({ length: 12 }, (_, i) => `第${i + 1}层电极与电解质接触界面放大`)
  const key = await runToReady({ ...RESULT, unhandled: [{ reason: '', code: 'detail_missing', count: 12, names }, { reason: '另一件没改的事' }] })
  render(
    <>
      <Live k={key} />
      <ChangePlanDialog />
    </>,
  )
  act(() => useChangePlanStore.getState().openDialog(key))
  const [row, other] = qa('[data-change-plan-unhandled]')
  expect(row.querySelector('.line-clamp-3')).not.toBeNull()
  expect(row.querySelector('.truncate')).toBeNull()
  for (const name of names) expect(row.getAttribute('title')).toContain(name)
  expect(other.querySelector('.truncate')).not.toBeNull()
})
