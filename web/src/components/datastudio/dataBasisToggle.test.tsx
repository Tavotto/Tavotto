/** 「依据」一行默认收起：说明句末尾有一枚「依据」，点开才看到原来那一行（内容不变）。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { AiDataFacts } from '@/lib/api'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { CandidateStage } from './CandidateStage'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}

let root: Root
let host: HTMLDivElement
const q = (sel: string) => document.querySelector<HTMLElement>(sel)
const item = (facts: AiDataFacts | null, code = 'ranking_points') => ({
  id: 'a', title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: '/t/a', thumbnail_status: 'pending' as const, ...(facts ? { facts } : {}),
})
const show = async (facts: AiDataFacts | null, extra: { replicates?: 'merged' | 'split' | null; yDefaultShown?: boolean; roleNotes?: string[] } = {}, code?: string) => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  const items = candidatesFromResponse([item(facts, code)], 'pa')
  await act(async () => root.render(<TooltipProvider><CandidateStage items={items} thumbs={{ a: 'ready' }} drawingId={null} previewKey={null} onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} {...extra} /></TooltipProvider>))
}
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

describe('依据默认收起', () => {
  it('有依据：说明句保持可见，依据行默认隐藏，点「依据」展开、再点收起；文字与之前一致', async () => {
    await show({ rows: 6, drawn: 6, groups: null, n_min: null, n_max: null, x_values: null })
    const toggle = q('[data-candidate-basis-toggle]')!
    expect(toggle.textContent).toBe('依据')
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(q('[data-candidate-why]')!.textContent).toBe('每个类别一个值，从高到低排好，看谁高谁低。')
    expect(q('[data-candidate-basis]')!.hidden).toBe(true)
    await act(async () => toggle.click())
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(q('[data-candidate-basis]')!.hidden).toBe(false)
    expect(q('[data-candidate-basis]')!.textContent).toBe('依据：按 6 行绘制，每行一个点。')
    await act(async () => toggle.click())
    expect(q('[data-candidate-basis]')!.hidden).toBe(true)
  })

  it('依据行里有行内操作（如「分别绘制」）：照常展开、不出「依据」按钮——要点的东西不能藏', async () => {
    await show({ rows: 6, drawn: 6, groups: null, n_min: null, n_max: null, x_values: null }, { replicates: 'merged' })
    expect(q('[data-candidate-basis-toggle]')).toBeNull()
    expect(q('[data-candidate-basis]')!.hidden).toBe(false)
    expect(q('[data-candidate-replicates]')).not.toBeNull()
  })

  it('有数据没画上（跳过了缺失行）：依据照常展开、不出「依据」按钮（Codex #3025 P1）', async () => {
    await show({ rows: 6, drawn: 4, groups: null, n_min: null, n_max: null, x_values: null, skipped_missing: 2 } as AiDataFacts)
    expect(q('[data-candidate-basis-toggle]')).toBeNull()
    expect(q('[data-candidate-basis]')!.hidden).toBe(false)
    expect(q('[data-candidate-basis]')!.textContent).toContain('2')
  })

  it('宽表只画了前几列：依据照常展开', async () => {
    await show({ rows: 6, drawn: 6, groups: null, n_min: null, n_max: null, x_values: null }, { yDefaultShown: true, roleNotes: ['共 5 列数值，先画了前 3 列。'] })
    expect(q('[data-candidate-basis-toggle]')).toBeNull()
    expect(q('[data-candidate-basis]')!.hidden).toBe(false)
  })

  it('重复测量的汇总图：测量值个数后面写明均值与误差按几个个体算（文案维护者 2026-12-26 批准，逐字）', async () => {
    await show({ rows: 29, drawn: 29, groups: null, n_min: null, n_max: null, x_values: 3, skipped_missing: 0, skipped_other: 0, units: 3, unit_column: 'Sample_ID' }, {}, 'line_band')
    expect(q('[data-candidate-basis]')!.textContent).toBe('依据：按 29 个数值绘制，横轴有 3 个不同取值；均值与误差按「Sample_ID」的 3 个个体计算，每个个体权重相同。')
  })

  it('没有依据（没有 facts）：不出「依据」按钮', async () => {
    await show(null)
    expect(q('[data-candidate-basis-toggle]')).toBeNull()
    expect(q('[data-candidate-basis]')).toBeNull()
  })
})
