/**
 * 每个类别恰好一行、只有一个数值：两张新候选卡（`ranking_points` / `ranking_bar`）。
 * 标题与说明是维护者 2026-11-28 批准的原文；依据句复用 `*_err` 的主句（「每行一个点 / 一根柱」），不带「误差线取自…」那半句。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { basisOf } from '@/lib/dataBasis'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { CandidateStage } from './CandidateStage'
import zh from '@/i18n/locales/zh-CN/ai.json'
import en from '@/i18n/locales/en-US/ai.json'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}

let root: Root
let host: HTMLDivElement
const q = (sel: string) => document.querySelector<HTMLElement>(sel)
const item = (id: string, code: string, extra: Record<string, unknown> = {}) => ({
  id, title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra,
})
const facts = { rows: 6, drawn: 6, groups: null, n_min: null, n_max: null, x_values: null }
const show = async (code: string) => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  const items = candidatesFromResponse([item('a', code, { facts })], 'pa')
  await act(async () => root.render(<TooltipProvider><CandidateStage items={items} thumbs={{ a: 'ready' }} drawingId={null} previewKey={null} onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} /></TooltipProvider>))
}
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

describe('排序点图 / 排序条形', () => {
  it('ranking_points：维护者批准的标题与说明，依据句是「每行一个点」且没有误差线半句', async () => {
    await show('ranking_points')
    expect(q('[data-candidate-title]')!.textContent).toBe('排序点图')
    expect(q('[data-candidate-why]')!.textContent).toBe('每个类别一个值，从高到低排好，看谁高谁低。')
    expect(q('[data-candidate-basis]')!.textContent).toBe('依据：按 6 行绘制，每行一个点。')
  })

  it('ranking_bar：标题与说明，依据句是「每行一根柱」', async () => {
    await show('ranking_bar')
    expect(q('[data-candidate-title]')!.textContent).toBe('排序条形')
    expect(q('[data-candidate-why]')!.textContent).toBe('每个类别一个值，用条的长短比较；从 0 起画。')
    expect(q('[data-candidate-basis]')!.textContent).toBe('依据：按 6 行绘制，每行一根柱。')
  })

  it('basisOf：两码只出主句，errColumn 恒为空（即使响应误带了 error_column）', () => {
    for (const [code, key] of [['ranking_points', 'rowsErr'], ['ranking_bar', 'rowsBar']] as const) {
      const b = basisOf({ title_code: code, facts, error_column: 'e' })!
      expect(b.main).toEqual([{ key, values: { drawn: 6 } }])
      expect(b.errColumn).toBeNull()
    }
  })

  it('英文文案两码都有、非空', () => {
    for (const code of ['ranking_points', 'ranking_bar'] as const) {
      expect(en.dataFigureV2.candidate[code].title).toMatch(/\S/)
      expect(en.dataFigureV2.candidate[code].why).toMatch(/\S/)
      expect(zh.dataFigureV2.candidate[code].title).toMatch(/\S/)
    }
  })
})
