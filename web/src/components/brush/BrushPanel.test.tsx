/** 「整张画布 / 整份排版」两个去处何时出现（ADR 0250 §七）：多于一张图才给，两档指同一批图时只给一个 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it } from 'vitest'
import type { LicenseStatus, ProfileRecord } from '@/lib/api'
import { useBrushStore } from '@/store/brushStore'
import { useDocumentStore } from '@/store/documentStore'
import { useLicenseStore } from '@/store/licenseStore'
import { useProfileStore } from '@/store/profileStore'
import type { PanelObject } from '@/types/document'
import { TooltipProvider } from '../ui/Tooltip'
import { BrushPanel } from './BrushPanel'

const fig = (id: string) =>
  ({ id, type: 'panel', x: 0, y: 0, w: 40, h: 30, fileId: `${id}.pdf`, fileKind: 'pdf', nativeW: 40, nativeH: 30, script: 'f.py', overrides: [] }) as unknown as PanelObject
let root: Root | null = null
let host: HTMLElement
const scopes = () => [...document.querySelectorAll<HTMLElement>('[data-brush-scope]')].map((x) => [x.dataset.brushScope, x.textContent])
/** 第一块画布 `here` 张图，第二块 `there` 张 */
function setup(here: number, there: number) {
  const d = useDocumentStore.getState()
  const first = d.canvases[0]
  const put = (tag: string, n: number) => Array.from({ length: n }, (_, i) => fig(tag + i))
  useDocumentStore.setState({ canvases: [first, { ...first, id: 'c2', objects: put('y', there) }], activeCanvasId: first.id, doc: { ...d.doc, objects: put('x', here) } })
  act(() => root!.render(<TooltipProvider><BrushPanel /></TooltipProvider>))
}

beforeEach(() => {
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  useLicenseStore.setState({ status: { enabled: true, licensed: true, state: 'active', features: ['style-brush'] } as unknown as LicenseStatus })
  useProfileStore.setState({ brushes: [{ id: 'b1', kind: 'brush', revision: 1, display_name: '投稿', data: { items: [] } } as unknown as ProfileRecord], loaded: true })
  useBrushStore.setState({ armed: { id: 'b1', keep: false }, waiting: [], batch: null, outcome: null, editing: null, saveError: null })
})
afterEach(() => {
  act(() => root!.unmount())
  host.remove()
})

it.each([
  [2, 3, [['canvas', '整张画布2 张图'], ['layout', '整份排版5 张图']]],
  [2, 0, [['canvas', '整张画布2 张图']]],
  [1, 2, [['layout', '整份排版3 张图']]],
  [1, 0, []],
])('当前画布 %i 张、别处 %i 张', (here, there, want) => {
  setup(here, there)
  expect(scopes()).toEqual(want)
})

it('没拿起、连续套用、已经在进行时都不出现', () => {
  setup(2, 3)
  act(() => useBrushStore.setState({ armed: null }))
  expect(scopes()).toEqual([])
  act(() => useBrushStore.setState({ armed: { id: 'b1', keep: true } }))
  expect(scopes()).toEqual([])
  act(() => useBrushStore.setState({ armed: { id: 'b1', keep: false }, batch: { phase: 'read', done: 0, total: 5, marks: [], documentId: null, brush: 'b1' } }))
  expect(scopes()).toEqual([])
})

it('批量的进度与结果画在缩略版面上：看得见的地方没有句子，细节在图的名称里，换了文档就不画', () => {
  setup(2, 3)
  const { activeCanvasId, documentId } = useDocumentStore.getState()
  const marks = [
    { canvas: activeCanvasId, id: 'x0', state: 'look' as const, result: { kind: 'failed' as const, name: 'x0' } },
    { canvas: activeCanvasId, id: 'x1', state: 'done' as const },
    { canvas: 'c2', id: 'y0', state: 'same' as const },
    { canvas: 'c2', id: '已删除', state: 'done' as const },
  ]
  act(() => useBrushStore.setState({ armed: null, batch: { phase: 'read', done: 1, total: 4, marks, documentId, brush: 'b1' } }))
  // 平时是一条分段的细线，点开才有能点的图
  expect(document.querySelector('[data-brush-mark]')).toBeNull()
  act(() => document.querySelector<HTMLElement>('[data-brush-map=small]')!.click())
  expect([...document.querySelectorAll<HTMLElement>('[data-brush-mark]')].map((x) => [x.dataset.brushMark, x.getAttribute('aria-label')])).toEqual([
    ['look', '未能读取「x0」，未作修改'], ['done', 'x1'], ['same', 'y0'],
  ])
  expect(document.querySelector('[data-brush-note]')!.className).toBe('sr-only')
  act(() => document.querySelector<HTMLElement>('[data-brush-stop]')!.click())
  expect(useBrushStore.getState().batch).toBeNull()
  act(() => useBrushStore.setState({ batch: { phase: 'read', done: 1, total: 4, marks, documentId: 'other', brush: 'b1' } }))
  expect(document.querySelector('[data-brush-map]')).toBeNull()
})
