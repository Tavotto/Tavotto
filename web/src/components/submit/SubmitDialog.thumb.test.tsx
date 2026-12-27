/**
 * 投稿核对对话框里各块画布的缩略图（#2865）：重开后的脚本图只挂着存档预览、从没真渲染过，
 * 缩略图要和导出对话框一样按存档取图；拿 runtime 的「最近一次渲染」缓存地址去取只会 404，显示成破图「?」。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { openSubmitDialog, useSubmitStore } from '@/store/submissionCheckActions'
import { useSubmitSaveStore } from '@/store/submissionSaveActions'
import { emptyProject, type PanelObject } from '@/types/document'
import { SubmitDialog } from './SubmitDialog'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let container: HTMLDivElement | undefined
let root: Root | undefined

const snapshot = { version: 1, sourceId: 'runtime:r1', snapshotId: 'saved', receiptId: 'receipt', patchHash: 'patch' } as const

beforeEach(async () => {
  document.body.innerHTML = ''
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_submit_thumb')
  useDocumentStore.getState().commit(literal('放入'), (d) => {
    d.page.w = 81.3
    d.page.h = 60
    d.objects.push({
      id: 'p1', type: 'panel', x: 0, y: 0, w: 81.3, h: 61, nativeW: 81.3, nativeH: 61,
      fileId: 'runtime:r1', fileKind: 'runtime', script: 'a.py', overrides: [], figureSnapshot: snapshot,
    } as PanelObject)
  })
})

afterEach(async () => {
  if (root) await act(async () => root!.unmount())
  container?.remove()
  vi.restoreAllMocks()
})

it('存档预览的图：缩略图取存档（figure-preview），不拿 runtime 缓存地址冒充', async () => {
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:saved-thumb')
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) =>
    String(url).includes('/api/figure-preview')
      ? Response.json({ preview_source: 'figure_snapshot', figure_snapshot: snapshot, size_mm: [40, 30], svg: '<svg viewBox="0 0 40 30"></svg>' })
      : Response.json({}),
  )
  openSubmitDialog()
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root!.render(<TooltipProvider><SubmitDialog /></TooltipProvider>)
  })
  await act(async () => {
    await Promise.resolve()
  })
  const href = document.querySelector('[data-submit-figure] [data-thumb-panel]')?.getAttribute('href') ?? ''
  expect(href).toBe('blob:saved-thumb')
  expect(href).not.toContain('/api/')
})

it('最大高度真超过时写明「超过上限」；含图注、判不了的同样待确认，但不写这一行', async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({}))
  const cap = (id: string, value: number, over: boolean) => ({
    id, aliases: [], check: 'height_max', relation: 'lte', value, unit: 'mm', strength: 'required', stage: 'any',
    source_state: 'preflight', conditions: {}, state: 'confirm',
    origin: { catalog: 'v2', path: 'x', quote: 'q', link: 'https://example.invalid', retrieved: '2026-12-25' },
    per_canvas: [{ canvas: 'c1', state: 'confirm', ...(over ? { over: true } : {}) }],
  })
  openSubmitDialog()
  useSubmitStore.setState({
    phase: 'result',
    journal: { id: 'j', label: 'J' },
    requirements: [cap('over', 50, true), cap('caption', 225, false)],
  } as never)
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root!.render(<TooltipProvider><SubmitDialog /></TooltipProvider>)
  })
  expect(document.querySelector('[data-submit-req="over"]')?.textContent).toContain('超过上限')
  // 两条都在「需要你确认」里、各占一行，不单独拎出来
  expect(document.querySelector('[data-submit-req="over"]')?.textContent).toBe('最大高度不大于 50 mm必须 · 超过上限')
  expect(document.querySelector('[data-submit-dialog], [role="dialog"]')?.textContent).toContain('需要你确认（2）')
})

it('期刊要 CMYK：原有那一行行尾写明要另行转换，不另起一行', async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({}))
  openSubmitDialog()
  useSubmitStore.setState({
    phase: 'result',
    journal: { id: 'j', label: 'J' },
    requirements: [{
      id: 'cmyk', aliases: [], check: null, relation: 'in', value: ['CMYK'], unit: null, strength: 'required', stage: 'any',
      source_state: 'confirm', conditions: {}, state: 'confirm', color_mode: 'print_cmyk', needs_conversion: true,
      origin: { catalog: 'v2', subject: 'color_mode', quote: 'q', link: 'https://example.invalid', retrieved: '2026-12-25' },
      per_canvas: [],
    }],
  } as never)
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root!.render(<TooltipProvider><SubmitDialog /></TooltipProvider>)
  })
  expect(document.querySelector('[data-submit-req="cmyk"]')?.textContent).toBe('色彩模式印刷版 CMYK必须 · 需另行转为 CMYK')
})

it('图宽小于下限时写明「小于下限」，不说超过上限；判过通过的不在待确认里', async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({}))
  const floor = (id: string, under: boolean) => ({
    id, aliases: [], check: 'width_min', relation: 'gte', value: 80, unit: 'mm', strength: 'required', stage: 'any',
    source_state: 'preflight', conditions: {}, state: under ? 'confirm' : 'pass',
    origin: { catalog: 'v2', path: 'x', quote: 'q', link: 'https://example.invalid', retrieved: '2026-12-25' },
    per_canvas: [{ canvas: useDocumentStore.getState().activeCanvasId, state: under ? 'confirm' : 'pass', ...(under ? { under: true } : {}) }],
  })
  const doc = useDocumentStore.getState()
  const fig = { id: doc.activeCanvasId, name: 'F', fromW: doc.doc!.page.w }
  openSubmitDialog()
  useSubmitStore.setState({
    phase: 'result',
    journal: { id: 'j', label: 'J' },
    canvases: [fig],
    requirements: [floor('under', true), floor('ok', false)],
  } as never)
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root!.render(<TooltipProvider><SubmitDialog /></TooltipProvider>)
  })
  expect(document.querySelector('[data-submit-req="under"]')?.textContent).toBe('最小宽度不小于 80 mm必须 · 小于下限')
  expect(document.querySelector('[data-submit-dialog], [role="dialog"]')?.textContent).toContain('需要你确认（1）')
  // 左边那张图不再说「不用改」，也不打勾
  const left = () => document.querySelector('[data-submit-result-figure]')!
  expect(left().textContent).toContain('宽 81.3 mm')
  expect(left().textContent).not.toContain('不用改')
  expect(left().querySelector('[aria-label]')).toBeNull()
  await act(async () => useSubmitStore.setState({ requirements: [floor('ok', false)] } as never))
  expect(left().textContent).toContain('宽 81.3 mm，不用改')
})

it('已保存页：单个文件超过大小上限只写一行，按图点名；没超过不写', async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({}))
  openSubmitDialog()
  const size = (per: object[]) => ({
    id: 's', aliases: [], check: 'file_size_max', relation: 'lte', value: 10, unit: 'MB', strength: 'required', stage: 'any',
    source_state: 'confirm', conditions: {}, state: 'confirm', file_size: { pass_max: 10_000_000, over_above: 10_485_760 },
    origin: { catalog: 'v2', subject: 'figure_file_size', quote: 'q', link: 'https://example.invalid', retrieved: '2026-12-25' },
    per_canvas: per,
  })
  const canvases = [{ id: 'c1', name: 'A', fromW: 89 }, { id: 'c2', name: 'B', fromW: 89 }]
  useSubmitStore.setState({
    phase: 'result',
    journal: { id: 'j', label: 'J' },
    canvases,
    requirements: [size([{ canvas: 'c1', state: 'pass' }, { canvas: 'c2', state: 'confirm', over: true }])],
  } as never)
  useSubmitSaveStore.setState({ view: 'saved', files: [], reportName: 'r.pdf', folder: '/out' })
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root!.render(<TooltipProvider><SubmitDialog /></TooltipProvider>)
  })
  const lines = () => [...document.querySelectorAll('[data-submit-not-met]')].map((e) => e.textContent)
  expect(lines()).toEqual(['单个文件大小 · 图 2 超过上限'])
  await act(async () => {
    useSubmitStore.setState({ requirements: [size([{ canvas: 'c1', state: 'pass' }])] } as never)
  })
  expect(lines()).toEqual([])
  // 字体嵌入走同一处：一行短句，不重复名字
  await act(async () => {
    useSubmitStore.setState({
      requirements: [{
        ...size([{ canvas: 'c2', state: 'confirm', unembedded: true }]),
        check: 'font_embedding', relation: 'in', value: ['embedded'], unit: null, file_size: null,
        origin: { catalog: 'v2', subject: 'font_embedding', quote: 'q', link: 'https://example.invalid', retrieved: '2026-12-25' },
      }],
    } as never)
  })
  expect(lines()).toEqual(['图 2 字体未嵌入'])
})

it('子图编号写法不一致：整句原文截断，提示写全、不被挤掉', async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({}))
  const quote = 'Identify figure panels with capital letters (A, B, etc) in 9 pt at the final figure size.'
  openSubmitDialog()
  useSubmitStore.setState({
    phase: 'result',
    journal: { id: 'j', label: 'J' },
    requirements: [{
      id: 'label', aliases: [], check: null, relation: 'text', value: quote, unit: null, strength: 'required', stage: 'any',
      source_state: 'confirm', conditions: {}, state: 'confirm',
      origin: { catalog: 'v2', subject: 'figure_guidance_text', quote, link: 'https://example.invalid', retrieved: '2026-12-25' },
      per_canvas: [{ canvas: useDocumentStore.getState().activeCanvasId, state: 'confirm', mismatch: true }],
    }],
  } as never)
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root!.render(<TooltipProvider><SubmitDialog /></TooltipProvider>)
  })
  const spans = [...document.querySelectorAll<HTMLElement>('[data-submit-req="label"] span')]
  const want = spans.find((e) => e.textContent === quote)!
  const note = spans.find((e) => e.textContent === '必须 · 子图编号写法不一致')!
  expect(want.className).toContain('truncate')
  expect(note.className).toContain('shrink-0')
})
