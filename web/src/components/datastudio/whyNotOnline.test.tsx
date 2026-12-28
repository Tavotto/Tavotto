/** 「为什么不是这张」的线上文字（ADR 0257）：有就用、缺哪条用应用里的译文、取不到不变、同一种语言只取一轮。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { CandidateStage } from './CandidateStage'
import { resetWhyNotTextsForTest } from './useWhyNotTexts'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let bodies: { locale: string; refresh: boolean }[]
let reply: (refresh: boolean) => Record<string, string>

beforeEach(() => {
  resetWhyNotTextsForTest()
  document.body.innerHTML = ''
  bodies = []
  vi.stubGlobal('fetch', vi.fn(async (u: string, init: RequestInit) => {
    expect(u).toContain('/api/online-content/recommend')
    const b = JSON.parse(String(init.body))
    bodies.push(b)
    const why_not = reply(b.refresh)
    return { ok: true, status: 200, json: async () => ({ why_not }), headers: new Headers() }
  }))
})
afterEach(() => { act(() => root.unmount()); vi.unstubAllGlobals() })

async function show(code: string) {
  const it = { id: 'a', title_code: 'line_band', why_code: 'line_band', recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: '/t/a', thumbnail_status: 'pending' as const, why_not: { code, guidance: [], tier: 'perceptual' } }
  root = createRoot(document.body.appendChild(document.createElement('div')))
  await act(async () => root.render(<TooltipProvider><CandidateStage items={candidatesFromResponse([it as never], 'pa')} thumbs={{ a: 'ready' }} drawingId={null} previewKey={null} purposeCode="compare_groups" onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} /></TooltipProvider>))
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  return document.querySelector(`[data-candidate-whynot="${code}"]`)!.textContent
}

it('先读本机、再联网一次；新取的文字替换旧的，占位换成所选目的', async () => {
  reply = (refresh) => ({ answers_other_purpose: refresh ? '新：{{purpose}}' : '旧：{{purpose}}' })
  expect(await show('answers_other_purpose')).toBe('新：比较各组')
  expect(bodies.map((b) => b.refresh)).toEqual([false, true])
  act(() => root.unmount())
  expect(await show('answers_other_purpose')).toBe('新：比较各组')
  expect(bodies).toHaveLength(2)
})

it('线上没有这一条：用应用里的译文', async () => {
  reply = () => ({ line_needs_order: 'x' })
  expect(await show('order_prefers_line')).toBe('横轴有顺序，连线更能看出走势。')
})

it('取不到：用应用里的译文', async () => {
  reply = () => { throw new Error('offline') }
  expect(await show('line_needs_order')).toBe('连线通常代表连续变化的量。')
})
