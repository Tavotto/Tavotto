/**
 * 用户在原文里点了某一行当表头、按它仍读不成表：备选区那句换成「以第 N 行作为表头时无法确认这张表格。」（只认用户自己点的行，AI 建议写入的不算）；
 * 「让 AI 整理数据」此刻可用时再多一行引导到右侧。没点过行时仍是已上线的原句。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataPrepareAvailable, type AiDataUnderstandingChoice } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareStore } from '@/store/dataPrepareStore'
import { DataDraft } from './DataDraft'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataPrepareAvailable: vi.fn(),
}))
const avail = vi.mocked(aiDataPrepareAvailable)
const PATH = 'data/film_traj.txt'
const key = (): AiDataUnderstandingChoice => ({ state: 'on', mode: 'auto', connection: 'k1', options: [{ id: 'k1', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] })

let root: Root
let host: HTMLDivElement
const q = (s: string) => document.querySelector<HTMLElement>(s)
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataDraft /></TooltipProvider>))
  await act(async () => {})
}
const seed = (o: Record<string, unknown> = {}) =>
  useDataFigureStore.setState({ selected: { path: PATH, sheet: null }, draftOpen: true, draftActive: true, phase: 'pickrow', understandingChoice: key(), ...o })

beforeEach(() => {
  avail.mockReset()
  avail.mockResolvedValue(true)
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
})

describe('点了表头行仍读不成', () => {
  it('没点过行：仍是原句，没有引导', async () => {
    seed()
    await mount()
    expect(q('[data-studio-pickrow]')!.textContent).toBe('点一下每列名字所在的那一行。')
    expect(q('[data-studio-pickrow-prepare]')).toBeNull()
  })
  it('用户点了第 5 行：换成指明行号的那句；整理可用时多一行引导', async () => {
    seed({ headerRows: { [PATH]: 5 }, autoHeaderRows: {} })
    await mount()
    expect(q('[data-studio-pickrow]')!.textContent).toBe('以第5行作为表头时无法确认这张表格。')
    expect(q('[data-studio-pickrow-prepare]')!.textContent).toBe('可在右侧输入要求，由 AI 整理该文件。')
  })
  it('再点另一行：数字跟着变', async () => {
    seed({ headerRows: { [PATH]: 5 }, autoHeaderRows: {} })
    await mount()
    await act(async () => useDataFigureStore.setState({ headerRows: { [PATH]: 7 } }))
    expect(q('[data-studio-pickrow]')!.textContent).toBe('以第7行作为表头时无法确认这张表格。')
  })
  it('整理不可用（没连 AI 或开关没开）：只有那一句，不出引导', async () => {
    seed({ headerRows: { [PATH]: 5 }, autoHeaderRows: {}, understandingChoice: { state: 'none', mode: 'auto', connection: null, options: [] } })
    await mount()
    expect(q('[data-studio-pickrow]')!.textContent).toBe('以第5行作为表头时无法确认这张表格。')
    expect(q('[data-studio-pickrow-prepare]')).toBeNull()
  })
  it('表头行是 AI 建议写入的（不是用户点的）：仍是原句', async () => {
    seed({ headerRows: { [PATH]: 5 }, autoHeaderRows: { [PATH]: 5 } })
    await mount()
    expect(q('[data-studio-pickrow]')!.textContent).toBe('点一下每列名字所在的那一行。')
  })
})
