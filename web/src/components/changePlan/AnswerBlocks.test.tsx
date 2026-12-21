/**
 * 提问回答的结构块（ADR 0245）：每种主体都把后端给的每一段文字画出来；可点的东西只把一句话交给 `onSay`；
 * 不是最新一轮（`interactive` 为假）照样显示、点了不发；整段至多一颗实心主按钮。
 */
import { t } from '@/i18n'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ChangePlanAnswer } from '@/lib/api'
import { requireOne } from '@/test/requireOne'
import { AnswerBlocks } from './AnswerBlocks'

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

const render = (answer: ChangePlanAnswer, onSay = vi.fn(), interactive = true) => {
  act(() => root.render(<AnswerBlocks answer={answer} onSay={onSay} interactive={interactive} />))
  return onSay
}
const click = (el: Element) => act(() => (el as HTMLElement).click())
const primaries = () => host.querySelectorAll('button[data-variant="primary"]').length

const CHECKS: ChangePlanAnswer = {
  lead: '还不能直接投：2 处要改。',
  main: {
    kind: 'checks',
    items: [
      { label: '图宽', value: '120 mm', status: 'fail', hint: '单栏 89 mm' },
      { label: '字号', value: '6 pt', status: 'warn' },
      { label: '分辨率', value: '矢量' },
    ],
  },
  next: [
    { label: '按单栏改', say: '把图宽改成 89 mm 单栏' },
    { label: '放大字号', say: '把最小字号提到 7 pt' },
  ],
  note: '依据 Nature 作者指南',
}

it('checks: every text shows, status without a known value has no icon, next buttons say their sentence', () => {
  const onSay = render(CHECKS)
  expect(primaries()).toBe(1)
  const text = host.textContent ?? ''
  for (const s of ['还不能直接投：2 处要改。', '图宽', '120 mm', '单栏 89 mm', '字号', '6 pt', '分辨率', '矢量', '按单栏改', '放大字号', '依据 Nature 作者指南']) expect(text).toContain(s)
  expect([...host.querySelectorAll('[data-answer-check]')].map((e) => e.getAttribute('data-answer-check'))).toEqual(['fail', 'warn', 'none'])
  const buttons = host.querySelectorAll('[data-answer-next] button')
  click(buttons[1])
  expect(onSay).toHaveBeenCalledWith('把最小字号提到 7 pt')
})

it('options and palettes: a row click says its sentence; palette colors come from the answer', () => {
  const onSay = render({
    lead: '推荐 Okabe–Ito。',
    main: { kind: 'palettes', series: 2, items: [{ id: 'okabe-ito', name: 'Okabe–Ito', colors: ['#E69F00', '#56B4E9'], why: '色盲安全', recommended: true }] },
  })
  expect(host.textContent).toContain('Okabe–Ito')
  expect(host.textContent).toContain('色盲安全')
  click(requireOne(host, '[data-answer-option]'))
  expect(onSay.mock.calls[0][0]).toContain('Okabe–Ito')
  expect(onSay.mock.calls[0][0]).toContain('#E69F00、#56B4E9')

  const onSay2 = render({
    lead: '把图例移到左上角就不挡了。',
    main: { kind: 'options', items: [{ title: '移到左上角', detail: '那里没有数据', say: '把图例移到左上角', recommended: true }, { title: '移到图外', detail: '曲线全部露出', say: '把图例移到图外右侧' }] },
  })
  click(host.querySelectorAll('[data-answer-option]')[1])
  expect(onSay2).toHaveBeenCalledWith('把图例移到图外右侧')
})

it('colormaps (phase 2): each row draws the gradient from the shipped cmap table and says the colormap name', () => {
  const onSay = render({
    lead: '数据以 0 为中心，用发散色带。',
    main: { kind: 'colormaps', items: [{ id: 'RdBu_r', family: 'diverging', why: '正负对称', recommended: true }, { id: 'viridis', family: 'sequential', why: '连续数值' }] },
  })
  const rows = host.querySelectorAll<HTMLElement>('[data-answer-option]')
  expect(rows).toHaveLength(2)
  expect(host.textContent).toContain('正负对称')
  expect(rows[0].querySelector<HTMLElement>('[style*="linear-gradient"]')).not.toBeNull()
  click(rows[1])
  expect(onSay).toHaveBeenCalledWith(t('changePlan.answer.useColormap', { ns: 'ai', name: 'viridis' }))
})

it('ask: confirm sends the sentence with the picked values; the only primary is the confirm', () => {
  const onSay = render({
    lead: '先定两件事。',
    main: { kind: 'ask', say: '按 Nature 规格改', fields: [{ label: '栏宽', options: ['单栏', '双栏'], initial: '单栏' }, { label: '字体', options: ['Arial'], initial: 'Arial' }] },
    next: [{ label: '不该出现', say: 'x' }],
  })
  click(requireOne(host, '[data-answer-submit]'))
  expect(onSay).toHaveBeenCalledWith('按 Nature 规格改（栏宽：单栏；字体：Arial）')
  // 模型多写了按钮也照样显示（不丢字），但不再是实心主按钮
  expect(host.textContent).toContain('不该出现')
  expect(primaries()).toBe(1)
})

it('not the latest turn: content still shown, no clickable control at all (no greyed-out buttons)', () => {
  const onSay = render(CHECKS, vi.fn(), false)
  expect(host.textContent).toContain('120 mm')
  expect(host.textContent).toContain('依据 Nature 作者指南')
  expect(host.querySelectorAll('button')).toHaveLength(0)
  render({ lead: '先定一件事。', main: { kind: 'ask', say: '改', fields: [{ label: '栏宽', options: ['单栏', '双栏'], initial: '双栏' }] } }, onSay, false)
  expect(host.querySelectorAll('button')).toHaveLength(0)
  expect(host.textContent).toContain('双栏')
  render({ lead: '两种改法。', main: { kind: 'options', items: [{ title: '移到左上角', detail: '空白', say: 'x' }, { title: '移到图外', detail: '', say: 'y' }] } }, onSay, false)
  expect(host.querySelectorAll('button')).toHaveLength(0)
  expect(host.textContent).toContain('移到图外')
  expect(onSay).not.toHaveBeenCalled()
})

it('text: the explanation renders as Markdown', () => {
  render({ lead: '比较均值用 SD。', main: { kind: 'text', text: '**SD** 说明个体有多分散。' } })
  expect(requireOne(host, 'strong').textContent).toBe('SD')
  expect(primaries()).toBeLessThanOrEqual(1)
})

it('recommended is a badge reading exactly the approved word (Desk c-81edcab41b)', () => {
  render({ lead: '两种改法。', main: { kind: 'options', items: [{ title: '移到左上角', detail: '', say: 'x', recommended: true }, { title: '移到图外', detail: '', say: 'y' }] } })
  expect(requireOne(host, '[data-answer-recommended]').textContent).toBe('推荐')
  expect(host.textContent).not.toContain('·')
})
