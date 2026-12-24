/**
 * 结构块形状的同源对（ADR 0245）：后端 `answerblocks.clean` ↔ 前端 `ChangePlanAnswer` 与 `AnswerBlocks`。
 * 两侧各读 `tests/golden/answer_blocks.json`，后端那一侧是 `tests/test_answer_blocks_golden.py`（也由它重写文件）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChangePlanAnswer, ChangePlanAnswerLook } from '@/lib/api'
import { TooltipProvider } from '@/components/ui/Tooltip'
import golden from '../../../../tests/golden/answer_blocks.json'
import { AnswerBlocks } from './AnswerBlocks'
import { AnswerLook, AnswerSketch } from './answerSketches'

type Kind = NonNullable<ChangePlanAnswer['main']>['kind']
type Sketch = NonNullable<ChangePlanAnswer['sketch']>
// `Record` 让类型里多一个 / 少一个时 `pnpm build` 当场报错；下面再与后端的闭集对拍
const KINDS: Record<Kind, true> = { checks: true, options: true, palettes: true, colormaps: true, ask: true, tune: true, text: true, vision: true, fit: true, journals: true, relations: true, steps: true }
const LOOKS: Record<ChangePlanAnswerLook, true> = {
  'sig-bracket': true, 'sig-stars': true, 'sig-p': true, 'legend-inside': true, 'legend-inside-tl': true, 'legend-inside-tr': true, 'legend-inside-bl': true,
  'legend-inside-br': true, 'legend-outside': true, 'legend-top': true, 'err-bar': true, 'err-band': true, 'err-points': true,
}
const SKETCHES: Record<Sketch, true> = { 'sd-sem': true, 'linear-log': true, 'err-styles': true, 'sig-styles': true }

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})
/** 屏幕上的字，连同下拉 / 输入框里此刻的值 */
const seen = () => [host.textContent ?? '', ...[...host.querySelectorAll('input, select')].map((e) => (e as HTMLInputElement).value)].join('\n')

describe('结构块（同源对）', () => {
  it('种类与示意图的闭集两侧一致', () => {
    expect(Object.keys(KINDS).sort()).toEqual(golden.enums.kinds)
    expect(Object.keys(LOOKS).sort()).toEqual(golden.enums.looks)
    expect(Object.keys(SKETCHES).sort()).toEqual(golden.enums.sketches)
  })

  it.each(golden.cases.map((c) => [c.name, c] as const))('%s：后端给的每段字都画出来，可点与不可点都不抛错', (_name, c) => {
    const answer = c.answer as unknown as ChangePlanAnswer
    for (const interactive of [true, false]) {
      act(() => root.render(<TooltipProvider><AnswerBlocks key={String(interactive)} answer={answer} onSay={vi.fn()} interactive={interactive} /></TooltipProvider>))
      // 下一步按钮只在最新一轮出现
      const next = new Set((answer.next ?? []).map((n) => n.label))
      for (const s of c.texts) if (interactive || !next.has(s)) expect(seen(), s).toContain(s)
      expect(seen()).not.toMatch(/undefined|NaN|\{\{/)
    }
  })

  it('后端认的每张示意图前端都画得出', () => {
    for (const id of golden.enums.looks) {
      act(() => root.render(<AnswerLook id={id as ChangePlanAnswerLook} />))
      expect(host.querySelector(`[data-answer-look="${id}"]`)?.childElementCount, id).toBeGreaterThan(0)
    }
    for (const id of golden.enums.sketches) {
      act(() => root.render(<AnswerSketch id={id as Sketch} />))
      expect(host.querySelector(`[data-answer-sketch="${id}"]`)?.childElementCount, id).toBeGreaterThan(0)
    }
  })
})
