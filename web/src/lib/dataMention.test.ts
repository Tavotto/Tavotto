import { describe, expect, it } from 'vitest'
import { appendMentions, insertMention, matchDroppedFiles, matchFiles, mentionAt, mentionsDataFile, namedDataFiles } from './dataMention'

const FILES = ['data/patch_clamp.csv', 'data/growth.csv', 'raw/2024/Growth-curve.xlsx']

describe('mentionAt', () => {
  it('行首或空白后的 @ 才算；光标后面的字不管', () => {
    expect(mentionAt('@pa', 3)).toEqual({ start: 0, query: 'pa' })
    expect(mentionAt('用 @data/gr 画', 10)).toEqual({ start: 2, query: 'data/gr' })
    expect(mentionAt('用 @', 3)).toEqual({ start: 2, query: '' })
    expect(mentionAt('mail a@b.com', 12)).toBeNull()
    expect(mentionAt('@pa 比较', 6)).toBeNull()
  })
})

describe('insertMention', () => {
  it('替换正在打的提及，补一个空格，光标落在空格后；后面的话不丢', () => {
    expect(insertMention('用 @gr', 2, 5, 'data/growth.csv')).toEqual({ text: '用 @data/growth.csv ', caret: 19 })
    expect(insertMention('@pa 比较三组', 0, 3, 'data/patch_clamp.csv')).toEqual({ text: '@data/patch_clamp.csv 比较三组', caret: 22 })
  })
})

describe('matchFiles', () => {
  it('不分大小写按路径筛，文件名开头的排前面', () => {
    expect(matchFiles(FILES, 'gro')).toEqual(['data/growth.csv', 'raw/2024/Growth-curve.xlsx'])
    expect(matchFiles(FILES, '')).toHaveLength(3)
    expect(matchFiles(FILES, 'data')).toEqual(['data/growth.csv', 'data/patch_clamp.csv'])
  })
})

describe('mentionsDataFile', () => {
  it.each([
    ['@data/patch_clamp.csv 比较三组', true],
    ['用 patch_clamp.csv 比较三组电压', true],
    ['用patch_clamp.csv比较', true],
    ['看看 Growth-curve.xlsx 的趋势', true],
    ['把 growth 的线加粗', false], // 不带扩展名不算：图常与数据同名
    ['把图例移到左上角', false],
    ['my_patch_clamp.csv', false],
    ['growth.csv.bak', false],
  ])('%s → %s', (text, want) => {
    expect(mentionsDataFile(text, FILES)).toBe(want)
  })
})

describe('namedDataFiles：点到了哪些文件、是不是用 @ 点的', () => {
  it.each([
    ['用 @data/patch_clamp.csv 比较', [{ path: 'data/patch_clamp.csv', at: true }]],
    ['用 @patch_clamp.csv 比较', [{ path: 'data/patch_clamp.csv', at: true }]],
    ['改成读 data/growth.csv', [{ path: 'data/growth.csv', at: false }]],
    ['growth.csv 和 @data/growth.csv', [{ path: 'data/growth.csv', at: true }]],
    ['把 patch_clamp.csv 换成 growth.csv', [{ path: 'data/patch_clamp.csv', at: false }, { path: 'data/growth.csv', at: false }]],
    ['my_patch_clamp.csv', []],
    ['把图例移到左上角', []],
  ])('%s', (text, want) => {
    expect(namedDataFiles(text, FILES)).toEqual(want)
  })
})

describe('拖入文件认成项目里的数据文件', () => {
  const entries = [
    { path: 'data/Growth.csv', size: 10 },
    { path: '@data/runs/growth.csv', size: 10 },
    { path: 'data/other.dat', size: 7 },
  ]
  it('同名（不分大小写）且字节数相同才算；同名的两处都带上；不看后缀', () => {
    expect(matchDroppedFiles([{ name: 'growth.csv', size: 10 }], entries)).toEqual({ matched: ['data/Growth.csv', '@data/runs/growth.csv'], unmatched: [] })
    expect(matchDroppedFiles([{ name: 'other.dat', size: 7 }], entries)).toEqual({ matched: ['data/other.dat'], unmatched: [] })
  })
  it('大小不同 / 清单里没有：记为认不到，一个都不 @', () => {
    expect(matchDroppedFiles([{ name: 'growth.csv', size: 11 }, { name: 'x.csv', size: 1 }], entries)).toEqual({ matched: [], unmatched: [{ name: 'growth.csv', size: 11 }, { name: 'x.csv', size: 1 }] })
  })
  it('接在已有文字后面，已 @ 过的不重复', () => {
    expect(appendMentions('', ['a.csv'])).toBe('@a.csv ')
    expect(appendMentions('画图', ['a.csv'])).toBe('画图 @a.csv ')
    expect(appendMentions('画图 @a.csv ', ['a.csv', 'b.csv'])).toBe('画图 @a.csv @b.csv ')
  })
})
