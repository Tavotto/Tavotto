/**
 * 可调数值的画布预览（ADR 0245，Desk c-675aae202d）：调数 → 画布照新数值重画；文档与撤销记录不动；
 * 离开回答 / 图被改 / 画失败 → 恢复原样；「确定」只带数、不带元素；有一项对不上元素就整张照旧。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { ChangePlanAnswer, ChangePlanAnswerTune } from '@/lib/api'
import { useDocumentStore } from '@/store/documentStore'
import { useTunePreviewStore } from '@/store/tunePreviewStore'
import { oldProject } from '@/test/oldProject'
import { requireOne } from '@/test/requireOne'
import type { PanelObject, PanelOverride } from '@/types/document'

const { snapshot } = vi.hoisted(() => ({ snapshot: vi.fn() }))
vi.mock('@/lib/api', async (importOriginal) => ({ ...(await importOriginal<typeof import('@/lib/api')>()), enginePreviewPngSnapshot: snapshot }))

import { useTunePreviewImage } from '@/canvas/useTunePreviewImage'
import { useDocumentPreviewOwner } from '@/hooks/useDocumentPreviewOwner'
import { TooltipProvider } from '../ui/Tooltip'
import { AnswerBlocks } from './AnswerBlocks'

const TITLE: PanelOverride = { gid: 'ax.title', prop: 'fontsize', value: 9 }
const TICKS = [{ gid: 'ax.x', prop: 'ticks.fontsize' }, { gid: 'ax.y', prop: 'ticks.fontsize' }]
const row = (over: Partial<ChangePlanAnswerTune> = {}): ChangePlanAnswerTune => ({ label: '刻度字号', unit: 'pt', from: 6, to: 7, max: 8, targets: TICKS, ...over })
const answer = (...items: ChangePlanAnswerTune[]): ChangePlanAnswer => ({ lead: '偏小。', main: { kind: 'tune', items, say: '按这些数值改' } })

let host: HTMLDivElement
let root: Root
let pending: { patches: unknown[]; done: (url: string) => void; fail: () => void }[]
const onSay = vi.fn()
const panel = () => useDocumentStore.getState().doc.objects.find((o) => o.id === 'p1') as PanelObject

function Stage() {
  const obj = useDocumentStore((s) => s.doc.objects.find((o) => o.id === 'p1')) as PanelObject
  const url = useTunePreviewImage(obj, 800, useDocumentPreviewOwner(obj))
  return <output>{url ?? 'original'}</output>
}
const draw = (a: ChangePlanAnswer, live = true) =>
  act(() => root.render(<TooltipProvider><Stage /><AnswerBlocks answer={a} interactive={live} onSay={live ? onSay : undefined} panelId="p1" planId="plan" /></TooltipProvider>))
const shown = () => requireOne(host, 'output').textContent
const click = (sel: string) => act(() => (requireOne(host, sel) as HTMLElement).click())
const finish = (i: number, url: string) => act(async () => { pending[i].done(url); await Promise.resolve() })

beforeEach(async () => {
  vi.stubGlobal('Image', class { src = ''; decode = () => Promise.resolve() })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  onSay.mockReset()
  pending = []
  snapshot.mockReset().mockImplementation((_id: string, patches: unknown[]) => new Promise((ok, no) => pending.push({ patches, done: (url) => ok({ url }), fail: () => no(new Error('x')) })))
  useTunePreviewStore.setState({ active: null })
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_tune')
  useDocumentStore.getState().commit(literal('放入'), (d) => {
    d.objects.push({ id: 'p1', type: 'panel', x: 0, y: 0, w: 80, h: 60, fileId: 'f1', fileKind: 'pdf', nativeW: 80, nativeH: 60, overrides: [TITLE] } as unknown as PanelObject)
  })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('调数就按新数值重画，连着调只画最新的；文档与撤销记录不动', async () => {
  draw(answer(row()))
  expect(snapshot).not.toHaveBeenCalled()
  const before = useDocumentStore.getState()
  click('[data-answer-tune-up]')
  click('[data-answer-tune-up]')
  click('[data-answer-tune-up]') // 到上限 8 为止
  expect(pending).toHaveLength(1)
  await finish(0, 'a')
  await vi.waitFor(() => expect(pending).toHaveLength(2))
  expect(shown()).toBe('a')
  await finish(1, 'b')
  await vi.waitFor(() => expect(shown()).toBe('b'))
  expect(pending).toHaveLength(2)
  expect(pending.map((p) => p.patches)).toEqual([7.5, 8].map((value) => [TITLE, ...TICKS.map((t) => ({ ...t, value }))]))
  const after = useDocumentStore.getState()
  expect(after.doc).toBe(before.doc)
  expect(after.past).toBe(before.past)
  click('[data-answer-submit]')
  expect(onSay).toHaveBeenCalledWith('按这些数值改（刻度字号：8 pt）', { plan_id: 'plan', values: [8] })
})

it('取消预览、离开这条回答、图在别处改过、画失败：都恢复原样', async () => {
  const start = async () => {
    const n = pending.length
    click('[data-answer-tune-down]')
    await vi.waitFor(() => expect(pending).toHaveLength(n + 1))
    await finish(n, 'a')
    await vi.waitFor(() => expect(shown()).toBe('a'))
  }
  draw(answer(row()))
  await start()
  click('[data-answer-tune-stop]')
  expect(shown()).toBe('original')
  expect(host.querySelector('[data-answer-tune-stop]')).toBeNull()

  await start()
  draw(answer(row()), false)
  expect(shown()).toBe('original')
  expect(useTunePreviewStore.getState().active).toBeNull()

  draw(answer(row()))
  await start()
  act(() => useDocumentStore.getState().commit(literal('改'), (d) => { (d.objects.find((o) => o.id === 'p1') as PanelObject).overrides = [] }))
  expect(shown()).toBe('original')
  expect(useTunePreviewStore.getState().active).toBeNull()

  await start()
  const n = pending.length
  click('[data-answer-tune-down]')
  await act(async () => { pending[n].fail(); await Promise.resolve() })
  await vi.waitFor(() => expect(shown()).toBe('original'))
  expect(host.querySelector('[data-answer-tune-stop]')).toBeNull()
  expect(panel().overrides).toEqual([])
})

it('有一项对不上图里的元素：不预览，「确定」照旧只发那句话', () => {
  draw(answer(row(), row({ label: '点大小', targets: undefined })))
  act(() => (host.querySelector('[data-answer-tune-up]') as HTMLElement).click())
  expect(snapshot).not.toHaveBeenCalled()
  click('[data-answer-submit]')
  expect(onSay.mock.calls[0][1]).toBeUndefined()
})

const palettes = (changes: boolean): ChangePlanAnswer => ({
  lead: '换一套。',
  main: {
    kind: 'palettes',
    series: 1,
    items: ['#e69f00', '#4477aa'].map((c, i) => ({ id: `p${i}`, name: `P${i}`, colors: [c], why: '', ...(changes ? { changes: [{ gid: 'ax.l', prop: 'color', value: c }] } : {}) })),
  },
})
const rowAt = (i: number) => host.querySelectorAll<HTMLElement>('[data-answer-option]')[i]
const mouse = (i: number, type: 'mouseover' | 'mouseout') => act(() => void rowAt(i).dispatchEvent(new MouseEvent(type, { bubbles: true })))
const wait = (ms: number) => act(async () => void (await new Promise((r) => setTimeout(r, ms))))

it('配色：停在一套上画布就换成它，移到下一套不闪回原图，移开还原；点一套带引用、不必等模型', async () => {
  draw(palettes(true))
  const before = useDocumentStore.getState().doc
  mouse(0, 'mouseover')
  expect(useTunePreviewStore.getState().active).toBeNull() // 扫过去不画
  await wait(150)
  expect(pending[0].patches).toEqual([TITLE, { gid: 'ax.l', prop: 'color', value: '#e69f00' }])
  await finish(0, 'orange')
  await vi.waitFor(() => expect(shown()).toBe('orange'))
  mouse(0, 'mouseout')
  mouse(1, 'mouseover')
  expect(shown()).toBe('orange')
  await wait(150)
  await finish(1, 'blue')
  await vi.waitFor(() => expect(shown()).toBe('blue'))
  mouse(1, 'mouseout')
  await wait(200)
  expect(shown()).toBe('original')
  expect(useDocumentStore.getState().doc).toBe(before)
  act(() => rowAt(1).click())
  expect(onSay).toHaveBeenLastCalledWith(expect.stringContaining('P1'), { plan_id: 'plan', index: 1 })
})

it('配色没带改动：停上去不预览，点了只把那句话交给模型', async () => {
  draw(palettes(false))
  mouse(0, 'mouseover')
  await wait(150)
  expect(pending).toHaveLength(0)
  act(() => rowAt(0).click())
  expect(onSay.mock.lastCall).toHaveLength(1)
})
