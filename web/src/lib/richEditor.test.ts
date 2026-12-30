import { undo } from 'prosemirror-history'
import { TextSelection, type EditorState, type Transaction } from 'prosemirror-state'
import { describe, expect, it } from 'vitest'
import {
  annotationCodec,
  createRichState,
  docToRuns,
  figureTextCodec,
  insertBreak,
  markActive,
  runsToDoc,
  toggleRichMark,
} from './richEditor'
import type { TextRun } from './richText'

/** 在纯状态上跑一条命令（不挂 DOM），回新状态 */
function apply(state: EditorState, cmd: (s: EditorState, d: (tr: Transaction) => void) => boolean) {
  let next = state
  cmd(state, (tr) => (next = state.apply(tr)))
  return next
}
const select = (state: EditorState, from: number, to: number) =>
  state.apply(state.tr.setSelection(TextSelection.create(state.doc, from, to)))
const latex = annotationCodec('latex')

describe('片段 ↔ 编辑框文档', () => {
  const cases: [string, TextRun[]][] = [
    ['纯文字', [{ text: 'abc', script: '' }]],
    ['斜体', [{ text: 'T ', script: '' }, { text: 'x', script: '', italic: true }]],
    ['粗斜体 + 下标', [{ text: 'x', script: '', italic: true, bold: true }, { text: 'i', script: 'sub', italic: true }]],
    ['换行', [{ text: 'a\nb', script: '' }]],
    ['公式块', [{ text: 'k = ', script: '' }, { text: 'A e^{-E}', script: '', math: true }]],
    ['读不懂的命令', [{ text: '\\textsc{abc}', script: '', raw: true }, { text: ' d', script: '' }]],
    ['空', []],
  ]
  for (const [name, runs] of cases) {
    it(name, () => expect(docToRuns(runsToDoc(runs))).toEqual(runs))
  }

  it('打开不改：标注字符串经编辑框读写不变（规范形）', () => {
    for (const s of ['Temperature \\textit{T} (K)', '\\textbf{a \\textit{b}} c', 'k = $A e^{-E}$', '\\textsc{x} y']) {
      expect(latex.serialize(docToRuns(runsToDoc(latex.parse(s))))).toBe(s)
    }
  })

  it('老标注（旧标记）读进来，写回成 LaTeX 子集，画出来一样', () => {
    const legacy = annotationCodec(undefined)
    expect(legacy.serialize(docToRuns(runsToDoc(legacy.parse('cm^{-1}'))))).toBe('cm\\textsuperscript{-1}')
  })
})

describe('样式命令作用在选区上', () => {
  it('选中 T 点斜体：只有 T 变斜体，再点取消', () => {
    let s = createRichState(latex.parse('Temperature T (K)'))
    s = select(s, 12, 13) // 文档顶层就是行内内容：位置 = 字符偏移
    s = apply(s, toggleRichMark('italic'))
    expect(latex.serialize(docToRuns(s.doc))).toBe('Temperature \\textit{T} (K)')
    expect(markActive(s, 'italic')).toBe(true)
    s = apply(s, toggleRichMark('italic'))
    expect(latex.serialize(docToRuns(s.doc))).toBe('Temperature T (K)')
  })

  it('上下标互斥：给上标的字点下标，变成下标', () => {
    let s = select(createRichState(latex.parse('x2')), 1, 2)
    s = apply(s, toggleRichMark('sup'))
    s = apply(s, toggleRichMark('sub'))
    expect(docToRuns(s.doc)).toEqual([{ text: 'x', script: '' }, { text: '2', script: 'sub' }])
  })

  it('没有选区时点粗体：接下来打的字是粗体', () => {
    let s = select(createRichState(latex.parse('a')), 1, 1)
    s = apply(s, toggleRichMark('bold'))
    expect(markActive(s, 'bold')).toBe(true)
    s = s.apply(s.tr.insertText('b'))
    expect(latex.serialize(docToRuns(s.doc))).toBe('a\\textbf{b}')
  })

  it('插入换行', () => {
    let s = select(createRichState(latex.parse('ab')), 1, 1)
    s = apply(s, insertBreak)
    expect(docToRuns(s.doc)).toEqual([{ text: 'a\nb', script: '' }])
  })

  it('挨着读不懂的命令打字，新字不继承 raw（写回会被转义，不会拼进命令里）', () => {
    let s = createRichState(latex.parse('\\textsc{a}'))
    s = select(s, s.doc.content.size, s.doc.content.size)
    s = s.apply(s.tr.insertText('{'))
    expect(latex.serialize(docToRuns(s.doc))).toBe('\\textsc{a}\\{')
  })
})

describe('写法表达不了的样式', () => {
  it('图内文字里的中文斜体写回时丢样式（mathtext 画不出），读回来也是正体——框要跟着同步', async () => {
    const { figureTextCodec } = await import('./richEditor')
    const runs: TextRun[] = [{ text: '温度', script: '', italic: true }]
    const text = figureTextCodec.serialize(runs)
    expect(figureTextCodec.parse(text)).toEqual([{ text: '温度', script: '' }])
  })
})

describe('codec 的读回', () => {
  it('老标注的 codec：写出 LaTeX 子集，读回也按 LaTeX 子集（不把命令当字）', () => {
    const legacy = annotationCodec(undefined)
    const runs: TextRun[] = [{ text: 'H', script: '', italic: true }, { text: '2O', script: '' }]
    const out = legacy.serialize(runs)
    expect(out).toBe('\\textit{H}2O')
    expect(legacy.reparse!(out)).toEqual(runs)
  })
})

describe('剪贴板（Codex #1489）', () => {
  it('自己复制出去的上下标 / raw 标签粘回来认得', async () => {
    const { DOMParser: PMParser, DOMSerializer } = await import('prosemirror-model')
    const { richSchema } = await import('./richEditor')
    const runs: TextRun[] = [
      { text: 'x', script: '' },
      { text: '2', script: 'sup' },
      { text: 'i', script: 'sub' },
      { text: '\\textsc{a}', script: '', raw: true },
    ]
    const frag = DOMSerializer.fromSchema(richSchema).serializeFragment(runsToDoc(runs).content)
    const div = document.createElement('div')
    div.appendChild(frag)
    expect(docToRuns(PMParser.fromSchema(richSchema).parse(div))).toEqual(runs)
  })
})

describe('粘贴识别（ADR 0152 PR 3）', () => {
  it('论文里的公式变成公式块，周围的字原样', async () => {
    const { pastedRuns } = await import('./richEditor')
    expect(pastedRuns('Rate $k = A e^{-E/RT}$ at 300 K', 'annotation')).toEqual([
      { text: 'Rate ', script: '' },
      { text: 'k = A e^{-E/RT}', script: '', math: true },
      { text: ' at 300 K', script: '' },
    ])
    expect(pastedRuns('\\(x^2\\) and \\[y_i\\]', 'mathtext')).toEqual([
      { text: 'x^2', script: '', math: true },
      { text: ' and ', script: '' },
      { text: 'y_i', script: '', math: true },
    ])
    expect(pastedRuns('$$\\frac{a}{b}$$', 'annotation')).toEqual([{ text: '\\frac{a}{b}', script: '', math: true }])
  })

  it('单个字母的 $x$ 是公式；「$5 and $10」不是，交给默认粘贴', async () => {
    const { pastedRuns } = await import('./richEditor')
    expect(pastedRuns('$x$', 'annotation')).toEqual([{ text: 'x', script: '', math: true }])
    expect(pastedRuns('costs $5 and $10', 'annotation')).toBeNull()
    expect(pastedRuns('plain text', 'mathtext')).toBeNull()
  })

  it('标注认 \\textit 这类样式命令；图内文字不认（那里没有文字模式命令）', async () => {
    const { pastedRuns } = await import('./richEditor')
    expect(pastedRuns('Temperature \\textit{T} (K)', 'annotation')).toEqual([
      { text: 'Temperature ', script: '' },
      { text: 'T', script: '', italic: true },
      { text: ' (K)', script: '' },
    ])
    expect(pastedRuns('Temperature \\textit{T} (K)', 'mathtext')).toBeNull()
  })

  it('转义的 \\$ 不当定界符', async () => {
    const { pastedRuns } = await import('./richEditor')
    expect(pastedRuns('\\$x\\$', 'annotation')).toBeNull()
  })
})

describe('源码校验', () => {
  it('花括号不配对 / $ 不成对给出位置；配对的、转义的不算错', async () => {
    const { validateSource } = await import('./richEditor')
    expect(validateSource('\\textit{T', 'annotation')).toEqual({ code: 'brace', at: 8 })
    expect(validateSource('a}b', 'annotation')).toEqual({ code: 'brace', at: 2 })
    expect(validateSource('k = $A e^{-E', 'annotation')).toEqual({ code: 'brace', at: 10 })
    expect(validateSource('cost $5', 'annotation')).toEqual({ code: 'dollar', at: 6 })
    expect(validateSource('\\{ \\$ $x$ $$y$$', 'annotation')).toBeNull()
    expect(validateSource('Temperature \\textit{T} (K)', 'annotation')).toBeNull()
  })

  it('图内文字按行查：公式段不跨行', async () => {
    const { validateSource } = await import('./richEditor')
    expect(validateSource('$x\ny$', 'mathtext')).toEqual({ code: 'dollar', at: 1 })
    expect(validateSource('cm$^{-1}$\n$x$', 'mathtext')).toBeNull()
  })
})

describe('粘贴：样式命令里套公式（Codex #1492）', () => {
  it('\\textit{T $x$} 整段按 LaTeX 子集读，钱数仍是字', async () => {
    const { pastedRuns } = await import('./richEditor')
    expect(pastedRuns('\\textit{T $x$} costs $5 and $10', 'annotation')).toEqual([
      { text: 'T ', script: '', italic: true },
      { text: 'x', script: '', italic: true, math: true },
      { text: ' costs $5 and $10', script: '' },
    ])
  })
})

describe('粘贴：$$…$$ 不被当钱数转义（Codex #1492 复核）', () => {
  it('\\textit{T} $$a+b$$ 的公式源码原样', async () => {
    const { pastedRuns } = await import('./richEditor')
    expect(pastedRuns('\\textit{T} $$a+b$$', 'annotation')).toEqual([
      { text: 'T', script: '', italic: true },
      { text: ' ', script: '' },
      { text: 'a+b', script: '', math: true },
    ])
  })
})

describe('直接写成字符的上下标', () => {
  const figure = (text: string) => createRichState(figureTextCodec.parse(text))
  const written = (s: EditorState) => figureTextCodec.serialize(docToRuns(s.doc))

  it('按上标把 x² 的 ² 还原成 2，再按一次成为公式上标', () => {
    let s = select(figure('x²'), 1, 2)
    expect(markActive(s, 'sup')).toBe(true)
    s = apply(s, toggleRichMark('sup'))
    expect(written(s)).toBe('x2')
    s = apply(s, toggleRichMark('sup'))
    expect(written(s)).toBe('x$^{2}$')
  })

  it('按下标把 H₂O 的 ₂ 还原', () => {
    const s = apply(select(figure('H₂O'), 1, 2), toggleRichMark('sub'))
    expect(written(s)).toBe('H2O')
  })

  it('对带 ² 的整段加上标，² 不再套一层', () => {
    const s = apply(select(figure('x²'), 0, 2), toggleRichMark('sup'))
    expect(written(s)).toBe('$^{\\mathrm{x2}}$')
  })

  it('同一行有公式段时，别处的 ₂、⁻¹ 一起写成公式', () => {
    const s = apply(select(figure('x H₂O s⁻¹'), 0, 1), toggleRichMark('sup'))
    expect(written(s)).toBe('$^{\\mathrm{x}}$ H$_{2}$O s$^{-1}$')
  })

  it('没按过按钮的行原样写回', () => {
    for (const text of ['H₂O x²', 'H₂O\nsecond', '$\\alpha$ H₂O']) {
      expect(written(figure(text))).toBe(text)
    }
    const s = apply(select(figure('a\nH₂O'), 0, 1), toggleRichMark('sup'))
    expect(written(s)).toBe('$^{\\mathrm{a}}$\nH₂O')
  })

  it('选区里 ² 与 ₂ 都有时按上标，两个都成为上标', () => {
    let s = apply(select(figure('x²₂'), 1, 3), toggleRichMark('sup'))
    expect(written(s)).toBe('x$^{22}$')
    expect(markActive(s, 'sup')).toBe(true)
    s = apply(s, toggleRichMark('sup'))
    expect(written(s)).toBe('x22')
  })

  it('选区跨行时每行都改，换行保留，一次撤销全部还原', () => {
    const before = 'x²\nH₂O'
    let s = select(figure(before), 1, 5)
    s = apply(s, toggleRichMark('sup'))
    expect(written(s)).toBe('x$^{2}$\n$^{\\mathrm{H2}}$O')
    expect(written(apply(s, undo))).toBe(before)
  })
})
