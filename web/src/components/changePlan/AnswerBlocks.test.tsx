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
import { useInteractionStore } from '@/store/interactionStore'
import { useUiStore } from '@/store/uiStore'
import { TooltipProvider } from '@/components/ui/Tooltip'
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

const render = (answer: ChangePlanAnswer, onSay = vi.fn(), interactive = true, panelId?: string) => {
  act(() => root.render(<TooltipProvider><AnswerBlocks answer={answer} onSay={onSay} interactive={interactive} panelId={panelId} /></TooltipProvider>))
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

it('point (phase 2): hovering a row with a gid draws the canvas hover box only while that panel is in element edit', () => {
  useUiStore.setState({ elementPanelId: 'p1' })
  useInteractionStore.setState({ hoverGid: null })
  render(
    {
      lead: '两处要改。',
      main: { kind: 'checks', items: [{ label: '图例', value: '压住数据', status: 'warn', gid: 'legend0' }, { label: '刻度', value: '6 pt', status: 'warn' }] },
    },
    vi.fn(),
    true,
    'p1',
  )
  const rows = host.querySelectorAll<HTMLElement>('[data-answer-check]')
  act(() => rows[0].dispatchEvent(new MouseEvent('mouseover', { bubbles: true })))
  expect(useInteractionStore.getState().hoverGid).toBe('legend0')
  act(() => rows[0].dispatchEvent(new MouseEvent('mouseout', { bubbles: true })))
  expect(useInteractionStore.getState().hoverGid).toBeNull()
  expect(rows[1].hasAttribute('data-answer-point')).toBe(false)
  // 键盘用户也能指：有 gid 的行可 Tab 聚焦，没有的不占 Tab 位
  expect(rows[0].tabIndex).toBe(0)
  expect(rows[1].hasAttribute('tabindex')).toBe(false)
  // 回答所属的图不在图内编辑：不指（别的图里同名的 gid 不该被框出来）
  useUiStore.setState({ elementPanelId: 'p2' })
  act(() => rows[0].dispatchEvent(new MouseEvent('mouseover', { bubbles: true })))
  expect(useInteractionStore.getState().hoverGid).toBeNull()
})

it('tune (phase 2): the suggested value is editable and confirm sends the tuned values; true-size sample follows the value', () => {
  const onSay = render({
    lead: '刻度字号偏小。',
    main: { kind: 'tune', items: [{ label: '刻度字号', unit: 'pt', from: 6, to: 7, sample: 'text' }], say: '按这些数值改' },
  })
  const sample = requireOne(host, '[data-answer-tune-row] [aria-hidden] span') as HTMLElement
  expect(sample.style.fontSize).toBe('7pt')
  click(requireOne(host, '[data-answer-submit]'))
  expect(onSay).toHaveBeenCalledWith('按这些数值改（刻度字号：7 pt）', undefined)
  expect(primaries()).toBe(1)
})

it('sketch (phase 2): a concept answer can carry a predrawn sketch; never with other main kinds', () => {
  render({ lead: 'SD 看个体，SEM 看均值。', main: { kind: 'text', text: 'SEM = SD/√n。' }, sketch: 'sd-sem' })
  expect(requireOne(host, '[data-answer-sketch]').getAttribute('data-answer-sketch')).toBe('sd-sem')
  render({ lead: '对数轴把倍数变化拉直。', main: { kind: 'text', text: '……' }, sketch: 'linear-log' })
  expect(requireOne(host, '[data-answer-sketch="linear-log"]').getAttribute('aria-label')).toContain(t('changePlan.answer.sketch.log', { ns: 'ai' }))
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

// ---------------------------------------------------------------- 第三期（ADR 0245 第七节）：数据都来自后端 `answerfacts`
it('vision (phase 3): one row per color vision mode with the simulated swatches; rows with close pairs warn and name the pair', () => {
  render({
    lead: '红绿两组在色弱读者眼里几乎一样。',
    main: {
      kind: 'vision',
      series: [
        { name: '对照', color: '#d62728' },
        { name: '低剂量', color: '#2ca02c' },
      ],
      rows: [
        { mode: 'normal', colors: ['#d62728', '#2ca02c'], pairs: [] },
        { mode: 'deutan', colors: ['#8f7f2c', '#a39434'], pairs: [[0, 1]] },
        { mode: 'protan', colors: ['#6b6230', '#b7a73a'], pairs: [] },
        { mode: 'gray', colors: ['#6f6f6f', '#888888'], pairs: [] },
      ],
    },
  })
  expect([...host.querySelectorAll('[data-answer-vision-row]')].map((r) => r.getAttribute('data-answer-vision-row'))).toEqual(['normal', 'deutan', 'protan', 'gray'])
  const deutan = requireOne(host, '[data-answer-vision-row="deutan"]')
  expect(deutan.textContent).toContain(t('ai:changePlan.answer.vision.deutan'))
  expect(deutan.textContent).toContain(t('ai:changePlan.answer.vision.hint', { pairs: t('ai:changePlan.answer.vision.pair', { a: '对照', b: '低剂量' }) }))
  expect(requireOne(host, '[data-answer-vision-row="normal"]').querySelector('.text-warn')).toBeNull()
  expect(deutan.querySelector('.text-warn')).not.toBeNull()
  // 色块就是后端给的模拟色值
  const swatches = [...deutan.querySelectorAll<HTMLElement>('span[style]')].map((s) => s.style.background)
  expect(swatches).toEqual(['rgb(143, 127, 44)', 'rgb(163, 148, 52)'])
})

it('fit (phase 3): bars for now and each column; the target sample shows the scaled size and warns below the limit', () => {
  render({
    lead: '放进单栏要缩到 68%。',
    main: {
      kind: 'fit',
      target: 'single',
      width_mm: 131,
      font_pt: 8,
      limit_pt: 7,
      journal: 'Nature',
      columns: [
        { id: 'single', mm: 89, scale: 0.68, font_pt: 5.4 },
        { id: 'double', mm: 183, scale: 1.4, font_pt: 11.2 },
      ],
    },
  })
  const fit = requireOne(host, '[data-answer-fit]')
  expect(fit.textContent).toContain('131 mm')
  expect(fit.textContent).toContain('89 mm')
  expect(fit.textContent).toContain('183 mm')
  const sample = requireOne(host, '[data-answer-fit-sample]')
  const scaled = t('ai:changePlan.answer.fit.shrunk', { col: t('ai:changePlan.answer.fit.single'), pt: '5.4' })
  expect(sample.textContent).toContain(scaled)
  expect([...sample.querySelectorAll('.text-warn')].map((e) => e.textContent)).toEqual([scaled])
  expect([...sample.querySelectorAll<HTMLElement>('span[style]')].map((s) => s.style.fontSize)).toEqual(['8pt', '5.4pt'])
  expect(fit.textContent).toContain(t('ai:changePlan.answer.fit.sourceJournal', { name: 'Nature' }))
})

it('journals (phase 3): a table of catalog values; unset values read as not specified; differing rows are emphasized', () => {
  render({
    lead: '主要差在单栏宽。',
    main: {
      kind: 'journals',
      rev: 1,
      journals: [
        { id: 'nature', label: 'Nature' },
        { id: 'science', label: 'Science' },
      ],
      rows: [
        { id: 'single_mm', values: [89, 55], differs: true },
        { id: 'min_font_pt', values: [null, 5], differs: true },
        { id: 'min_dpi', values: [300, 300], differs: false },
      ],
    },
  })
  expect([...host.querySelectorAll('th')].map((th) => th.textContent)).toEqual(['', 'Nature', 'Science'])
  const single = requireOne(host, '[data-answer-journals-row="single_mm"]')
  expect(single.textContent).toBe(`${t('ai:changePlan.answer.journals.rows.single_mm')}89 mm55 mm`)
  expect(single.getAttribute('data-differs')).toBe('true')
  expect(requireOne(host, '[data-answer-journals-row="min_font_pt"]').textContent).toContain(t('ai:changePlan.answer.journals.unset'))
  expect(requireOne(host, '[data-answer-journals-row="min_dpi"]').hasAttribute('data-differs')).toBe(false)
})

it('steps (phase 3): numbered steps, done ones checked; the action is the next button, not the steps', () => {
  const onSay = render({
    lead: '分三步；第 2 步我可以直接帮你做。',
    main: { kind: 'steps', items: [{ text: '拆成单独的系列', done: true }, { text: '加第二个纵轴' }, { text: '检查刻度' }] },
    next: [{ label: '帮我完成第 2 步', say: '给这条曲线加第二个纵轴' }],
  })
  expect([...host.querySelectorAll('[data-answer-step]')].map((s) => s.getAttribute('data-answer-step'))).toEqual(['done', 'todo', 'todo'])
  expect(requireOne(host, '[data-answer-steps]').querySelector('button')).toBeNull()
  expect(primaries()).toBe(1)
  click(requireOne(host, '[data-answer-next] button'))
  expect(onSay).toHaveBeenCalledWith('给这条曲线加第二个纵轴')
})

it('looks (phase 3): an option with a look draws its predrawn sketch on the left and still says its sentence', () => {
  const onSay = render({
    lead: '两组对比推荐括号加星号。',
    main: {
      kind: 'options',
      items: [
        { title: '括号加星号', detail: '一目了然', say: '用括号加星号标显著性', recommended: true, look: 'sig-bracket' },
        { title: '只标星号', detail: '最省地方', say: '只用星号标显著性', look: 'sig-stars' },
      ],
    },
  })
  expect([...host.querySelectorAll('[data-answer-look]')].map((e) => e.getAttribute('data-answer-look'))).toEqual(['sig-bracket', 'sig-stars'])
  click(host.querySelectorAll('[data-answer-option]')[1])
  expect(onSay).toHaveBeenCalledWith('只用星号标显著性')
})

it('looks (c-109fbfd9e3): inside-legend corners are distinct sketches; a concept answer can carry a three-panel style sketch with names', () => {
  render({
    lead: '左上角空着。',
    main: {
      kind: 'options',
      items: [
        { title: '左上角', detail: '', say: '图例移到左上角', look: 'legend-inside-tl' },
        { title: '右下角', detail: '', say: '图例移到右下角', look: 'legend-inside-br' },
      ],
    },
  })
  const rects = [...host.querySelectorAll('[data-answer-look] rect')].map((r) => `${r.getAttribute('x')},${r.getAttribute('y')}`)
  expect(new Set(rects).size).toBe(2)
  render({ lead: '点少时画原始点。', main: { kind: 'text', text: '误差棒概括离散程度，误差带适合连续数据，原始点最诚实。' }, sketch: 'err-styles' })
  const tri = requireOne(host, '[data-answer-sketch="err-styles"]')
  expect([...tri.querySelectorAll('[data-answer-look]')].map((e) => e.getAttribute('data-answer-look'))).toEqual(['err-bar', 'err-band', 'err-points'])
  expect([...tri.querySelectorAll('figcaption')].map((e) => e.textContent)).toEqual([t('ai:changePlan.answer.sketch.errBar'), t('ai:changePlan.answer.sketch.errBand'), t('ai:changePlan.answer.sketch.errPoints')])
})

it('option thumbnails (c-9ae105af32): rows with a preview show the figure thumbnail; picking one hands over the option reference, rows without changes just say', () => {
  const onSay = vi.fn()
  act(() =>
    root.render(
      <TooltipProvider>
        <AnswerBlocks
          answer={{
            lead: '左上角空着。',
            main: {
              kind: 'options',
              items: [
                { title: '图内左上', detail: '', say: '图例移到左上角', preview: '/api/change-plans/p1/option-1.png', changes: [{ gid: 'lg', prop: 'loc', value: 'upper left' }], box: [0.1, 0.2, 0.3, 0.1], aspect: 1.5 },
                { title: '图外右侧', detail: '', say: '图例移到图外右侧', preview: '/api/change-plans/p1/option-2.png' },
              ],
            },
          }}
          onSay={onSay}
          interactive
          planId="p1"
          imageSrc={(p) => `http://x${p}`}
        />
      </TooltipProvider>,
    ),
  )
  const thumbs = [...host.querySelectorAll('[data-answer-thumb] img')].map((e) => e.getAttribute('src'))
  expect(thumbs).toEqual(['http://x/api/change-plans/p1/option-1.png', 'http://x/api/change-plans/p1/option-2.png'])
  const box = host.querySelector<HTMLElement>('[data-answer-thumb-box]')!
  expect([box.style.left, box.style.top, box.style.width, box.style.height]).toEqual(['10%', '20%', '30%', '10%'])
  expect(host.querySelectorAll('[data-answer-thumb-box]').length).toBe(1)
  const rows = host.querySelectorAll('[data-answer-option]')
  click(rows[0])
  expect(onSay).toHaveBeenLastCalledWith('图例移到左上角', { plan_id: 'p1', index: 0 })
  click(rows[1])
  expect(onSay).toHaveBeenLastCalledWith('图例移到图外右侧')
})

// 数据是 `answerfacts.relations` 对真 worker 输出算出来的（tests/test_answerfacts.py 同一份夹具）
const REL_ROWS = {
  legend: {"type": "legend", "name": "Control", "props": ["color"], "gid": "axes_0.legend.texts_0", "a": {"shape": "line", "color": "#1f77b4", "marker": "o"}, "b": {"shape": "line", "color": "#d62728", "marker": "o"}},
  errorbar: {"type": "errorbar", "name": "Low dose", "with": "High dose", "props": ["color"], "gid": "axes_0.errorbar_0", "a": {"shape": "err", "color": "#2ca02c"}, "b": {"shape": "line", "color": "#ff7f0e"}},
  condition: {"type": "condition", "name": "WT", "panels": [2, 1], "props": ["color"], "gid": "axes_1.lines_0", "a": {"shape": "line", "color": "#009e73", "marker": "s"}, "b": {"shape": "line", "color": "#0072b2", "marker": "s"}},
  axis: {"type": "axis", "side": "right", "name": "Humidity", "with": "Temperature", "props": ["color"], "gid": "axes_1.ylabel", "a": {"shape": "axis", "color": "#d62728"}, "b": {"shape": "line", "color": "#1f77b4"}},
}
const REL = { lead: '有 4 处对不上。', main: { kind: 'relations', rows: Object.values(REL_ROWS), ok: [{ type: 'colorbar', count: 1 }], more: 2 } } as ChangePlanAnswer
const rel = (k: string, v?: Record<string, unknown>) => t(`changePlan.answer.relations.${k}`, { ns: 'ai', ...v }) as string

it('relations: one row per mismatch with both real styles; clicking says the fix in words', () => {
  const onSay = render(REL)
  const rows = [...host.querySelectorAll<HTMLElement>('[data-answer-relation]')]
  expect(rows.map((r) => r.dataset.answerRelation)).toEqual(['legend', 'errorbar', 'condition', 'axis'])
  const colors = (r: HTMLElement) => [...r.querySelectorAll<HTMLElement>('[data-answer-relation-sample]')].map((e) => e.dataset.answerRelationSample)
  expect(colors(rows[0])).toEqual(['#1f77b4', '#d62728'])
  // 同名系列：作参照的那个子图画在左边
  expect(colors(rows[2])).toEqual(['#0072b2', '#009e73'])
  expect(rows[2].textContent).toContain(rel('panel', { n: 1 }))
  for (const s of [rel('more', { n: 2 }), rel('ok.colorbar')]) expect(host.textContent).toContain(s)
  // 每个占位符都填上了
  expect(host.textContent).not.toMatch(/\{\{|undefined/)
  click(rows[1])
  expect(onSay).toHaveBeenLastCalledWith(rel('errorbar.say', { name: 'Low dose' }))
  click(rows[3])
  expect(onSay).toHaveBeenLastCalledWith(rel('axis.say', { side: rel('side.right'), name: 'Humidity' }))
})

it('relations: an old turn shows the rows but nothing to click', () => {
  const onSay = render(REL, vi.fn(), false)
  const rows = [...host.querySelectorAll('[data-answer-relation]')]
  expect(rows.map((r) => r.tagName)).toEqual(['DIV', 'DIV', 'DIV', 'DIV'])
  click(rows[0])
  expect(onSay).not.toHaveBeenCalled()
})

it('relations: nothing left after a recompute draws no empty frame', () => {
  render({ lead: '有 1 处对不上。', main: { kind: 'relations', rows: [], ok: [] } } as ChangePlanAnswer)
  expect(host.querySelector('[data-answer-relations]')).toBeNull()
  expect(host.textContent).toContain('有 1 处对不上。')
})

it('relations: markers are drawn from the shape on the figure, including unnamed ones', () => {
  const path = { kind: 'path', vertices: [[-0.5, -0.5], [0.5, 0.5]], codes: null }
  const row = { ...REL_ROWS.condition, props: ['marker'], a: { shape: 'mark', marker: 'custom', path }, b: { shape: 'mark', marker: 'x' } }
  render({ lead: 'x', main: { kind: 'relations', rows: [row], ok: [] } } as unknown as ChangePlanAnswer)
  const marks = [...host.querySelectorAll('[data-answer-relation-marker]')]
  expect(marks.map((m) => m.getAttribute('data-answer-relation-marker'))).toEqual(['x', 'custom'])
  expect(marks.every((m) => m.childElementCount > 0 && !m.querySelector('circle'))).toBe(true)
})
