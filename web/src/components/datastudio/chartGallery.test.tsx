/** 图库：点开一张 → 使用我的数据 → 下一张表的备选里有这种画法就选中；没有才说一句；已经开着的旧表画不了不提示；换项目作废 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { Candidate } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useChartGalleryStore } from '@/store/chartGalleryStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useUiStore } from '@/store/uiStore'
import { requireOne } from '@/test/requireOne'
import { ChartGallery } from './ChartGallery'
import gallery from './chartGallery/gallery.json'
import { useWantedChart } from './useWantedChart'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement
const onUse = vi.fn()
function Harness() {
  useWantedChart()
  return <ChartGallery onUse={onUse} />
}
const one = (s: string) => requireOne<HTMLElement>(document, s)
const click = (s: string) => act(async () => one(s).click())
/** 一次出图的结果：会话号 + 备选的画法码，缩略图都到了 */
const answer = (session: string, codes: string[]) =>
  act(async () => {
    const candidates = codes.map((c, i) => ({ id: `${session}-${i}`, title_code: c, variant: null, reading: null }) as unknown as Candidate)
    useDataFigureStore.setState({ session, phase: 'ready', group: null, candidates, thumbs: Object.fromEntries(candidates.map((c) => [c.id, 'ready' as const])), previewKey: null })
  })
const chosen = () => useDataFigureStore.getState().previewKey
const said = () => JSON.stringify(useUiStore.getState().status ?? null)
const wish = async (id: string) => {
  await act(async () => useChartGalleryStore.getState().setOpen(true))
  await click(`[data-gallery-item="${id}"]`)
  await click('[data-gallery-use]')
}

beforeEach(async () => {
  setCurrentProjectId('p1')
  onUse.mockClear()
  useChartGalleryStore.setState({ open: false, wanted: null })
  useUiStore.getState().setStatus(null)
  useDataFigureStore.setState({ session: null, phase: 'idle', candidates: [], thumbs: {}, previewKey: null, group: null })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><Harness /></TooltipProvider>))
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('图库', () => {
  it('每条都摆出来；点开看到示例表的列名，返回后焦点回到那一张', async () => {
    await act(async () => useChartGalleryStore.getState().setOpen(true))
    expect(document.querySelectorAll('[data-gallery-item]')).toHaveLength(gallery.length)
    await click('[data-gallery-item="forest"]')
    expect(one('[data-gallery-detail="forest"]').textContent).toContain('Hazard ratio')
    await click('[data-gallery-back]')
    expect(document.activeElement?.getAttribute('data-gallery-item')).toBe('forest')
  })

  it('每条都有自己的样张：没有空白缩略图', async () => {
    await act(async () => useChartGalleryStore.getState().setOpen(true))
    const blank = gallery.filter(({ id }) => !one(`[data-gallery-item="${id}"] img`).getAttribute('src')?.includes(id))
    expect(blank.map(({ id }) => id)).toEqual([])
  })

  it('下一张表里有这种画法：选中它，不提示，只用一次', async () => {
    await wish('box_points')
    expect(onUse).toHaveBeenCalledOnce()
    expect(useChartGalleryStore.getState().open).toBe(false)
    await answer('s1', ['points_mean', 'box_points'])
    expect(chosen()).toContain('box_points')
    expect(said()).toBe('null')
    await answer('s2', ['points_mean', 'box_points'])
    expect(chosen()).toBeNull()
  })

  it('没有这种画法：说一句，停在推荐的画法上', async () => {
    await wish('forest')
    await answer('s1', ['points_mean'])
    expect(chosen()).toBeNull()
    expect(said()).toContain('gallery.notFit')
  })

  it('已经开着的表画不了不算数：不提示，继续等下一张', async () => {
    await answer('old', ['points_mean'])
    await wish('peak_fit')
    expect(said()).toBe('null')
    await answer('new', ['line_points', 'peak_fit'])
    expect(chosen()).toContain('peak_fit')
  })

  it('只有另一种理解里有：走 takeReading 重新出图后再选中，不只换预览', async () => {
    const real = useDataFigureStore.getState().takeReading
    const take = vi.fn(() => useDataFigureStore.setState({ phase: 'loading', session: null, candidates: [], thumbs: {} }))
    useDataFigureStore.setState({ takeReading: take })
    const reading = { code: 'groups', answers: { wide: 'groups' } }
    const withReading = (session: string) =>
      act(async () => {
        const candidates = [{ id: `${session}-0`, title_code: 'box_points', variant: null, reading }] as unknown as Candidate[]
        useDataFigureStore.setState({ session, phase: 'ready', group: null, candidates, thumbs: { [`${session}-0`]: 'ready' as const }, previewKey: null })
      })
    try {
      await wish('box_points')
      await withReading('s1')
      expect(take).toHaveBeenCalledExactlyOnceWith(reading)
      expect(chosen()).toBeNull()
      expect(said()).toBe('null')
      await answer('s2', ['box_points'])
      expect(chosen()).toContain('box_points')
      expect(useChartGalleryStore.getState().wanted).toBeNull()

      // 换过一次理解还是只有另一种理解里有：不来回换，说一句
      take.mockClear()
      await act(async () => useDataFigureStore.setState({ session: null, phase: 'idle', candidates: [], thumbs: {}, previewKey: null }))
      await wish('box_points')
      await withReading('s3')
      await withReading('s4')
      expect(take).toHaveBeenCalledOnce()
      expect(said()).toContain('gallery.notFit')
    } finally {
      useDataFigureStore.setState({ takeReading: real })
    }
  })

  it('换了项目：作废，不选也不提示', async () => {
    await wish('forest')
    await act(async () => setCurrentProjectId('p2'))
    await answer('s1', ['points_mean'])
    expect(useChartGalleryStore.getState().wanted).toBeNull()
    expect(said()).toBe('null')
  })

  it('Bland-Altman 图的画法码就是散点：不拿它去选别的散点图', async () => {
    await wish('bland_altman')
    expect(useChartGalleryStore.getState().wanted).toBeNull()
  })
})
