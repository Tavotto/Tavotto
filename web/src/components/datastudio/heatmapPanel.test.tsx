/**
 * 热图（ADR 0178 修订 2026-12-15）：右栏的横轴 / 纵轴两行只说常规那几张图怎么取列；预览热图时收起，切回别的备选又出现。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))

let root: Root
let host: HTMLDivElement
const qa = (s: string) => [...document.querySelectorAll<HTMLElement>(s)]
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
})
beforeEach(() => {
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
})

const item = (id: string, code: string) => ({
  id, title_code: code, why_code: code, recommended: id === 'c0', unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const,
})
const roles = { x: 's1', y: 's6', yAll: ['s6'], group: null, stack: false, yExtra: 0, options: { x: ['s1', 's2'], y: ['s2', 's6'], group: [] } }

describe('右栏横轴 / 纵轴（热图）', () => {
  it('森林图把数值画在横轴上：数值列那一行写「数值」，切回别的备选仍是「纵轴」', async () => {
    useDataFigureStore.setState({
      selected: { path: 'or.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: roles as never,
      candidates: candidatesFromResponse([item('c0', 'forest'), item('c1', 'scatter_fit')], 'pa'),
      thumbs: { c0: 'ready', c1: 'ready' }, previewKey: null, answers: {}, bindingCaptured: true,
    })
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
    expect(qa('[data-data-role="y"]')[0].textContent).toContain('数值')
    await act(async () => useDataFigureStore.getState().selectPreview('c1'))
    expect(qa('[data-data-role="y"]')[0].textContent).toContain('纵轴')
  })

  it('预览热图时两行收起；切回散点图又出现', async () => {
    useDataFigureStore.setState({
      selected: { path: 'genes.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: roles as never,
      candidates: candidatesFromResponse([item('c0', 'scatter_fit'), item('c1', 'heatmap')], 'pa'),
      thumbs: { c0: 'ready', c1: 'ready' }, previewKey: null, answers: {}, bindingCaptured: true,
    })
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
    expect(qa('[data-data-role="x"]')).toHaveLength(1)
    expect(qa('[data-data-role="y"]')).toHaveLength(1)
    await act(async () => useDataFigureStore.getState().selectPreview('c1'))
    expect(qa('[data-data-role="x"]')).toHaveLength(0)
    expect(qa('[data-data-role="y"]')).toHaveLength(0)
    await act(async () => useDataFigureStore.getState().selectPreview('c0'))
    expect(qa('[data-data-role="x"]')).toHaveLength(1)
    expect(qa('[data-data-role="y"]')).toHaveLength(1)
  })

  it('方阵热图（相关矩阵 / 其他方阵）是唯一的一张：两行也收起', async () => {
    for (const code of ['heatmap_corr', 'heatmap_square']) {
      useDataFigureStore.setState({
        selected: { path: 'm.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: roles as never,
        candidates: candidatesFromResponse([item('c0', code)], 'pa'),
        thumbs: { c0: 'ready' }, previewKey: null, answers: {}, bindingCaptured: true,
      })
      host = document.createElement('div')
      document.body.appendChild(host)
      root = createRoot(host)
      await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
      expect(qa('[data-data-role="x"]')).toHaveLength(0)
      expect(qa('[data-data-role="y"]')).toHaveLength(0)
      await act(async () => root.unmount())
      host.remove()
    }
    host = document.createElement('div')
    root = createRoot(host)
  })
})
