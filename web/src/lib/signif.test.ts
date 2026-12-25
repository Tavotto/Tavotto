import { describe, expect, it } from 'vitest'
import { endLabel, nextPair, shownPairs, validP, type SignifEnd } from './signif'

/** 与 `tests/test_ai_data_signif.py` 的 `P_CASES` 同一张表：前端放行的，后端必须认 */
const CASES: [string, boolean][] = [
  ['0.004', true], [' .03 ', true], ['0.0400', true], ['1', true], ['1.2e-9', true], ['1E-05', true], ['<0.001', true], ['＜ .05', true],
  ['0', false], ['1.01', false], ['-0.1', false], ['<0.1', false], ['', false], ['ns', false], ['0,004', false], ['0.0.1', false],
]
const at: SignifEnd[] = [['A', ''], ['B', ''], ['C', '']]

describe('显著性标注', () => {
  it.each(CASES)('P 值 %j → %s', (text, ok) => expect(validP(text)).toBe(ok))

  it('「添加比较」先给相邻的两组，用过的不再给，用完为止', () => {
    const used: { a: SignifEnd; b: SignifEnd }[] = []
    const got: string[] = []
    for (let p = nextPair(at, used); p; p = nextPair(at, used)) {
      used.push({ a: p[1], b: p[0] })
      got.push(p.map(endLabel).join('-'))
    }
    expect(got).toEqual(['A-B', 'B-C', 'A-C'])
  })

  it('有分组时写明类别与分组；对不上这张图的不算', () => {
    expect([endLabel(['24 h', '给药']), endLabel(['', '给药']), endLabel(['对照', ''])]).toEqual(['24 h · 给药', '给药', '对照'])
    const pair = (b: SignifEnd) => ({ a: at[0]!, b, p: '0.1' })
    expect(shownPairs({ as: 'p', pairs: [pair(at[1]!), pair(['D', ''])] }, at)).toHaveLength(1)
  })
})
