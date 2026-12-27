import { describe, expect, it } from 'vitest'
import { formatMessage, setLocale } from '@/i18n'
import type { Manifest } from '@/lib/api'
import { originNotSavedMessage, type OriginNotSaved } from './originNotSaved'

const manifest = {
  elements: [
    { gid: 'axes_0.lines_0', label: '曲线 “setosa”', role: 'line' },
    { gid: 'fig.texts_0', label: '文字 “n = 150”', role: 'text' },
  ],
} as unknown as Manifest
const entry = (over: Partial<OriginNotSaved>): OriginNotSaved => ({
  page: null, gid: 'axes_0.lines_0', prop: 'color', kind: 'style',
  wanted: null, actual: null, reason: 'unsupported', ...over,
})
const say = (entries: OriginNotSaved[], pages = 1) =>
  formatMessage(originNotSavedMessage(entries, () => manifest, pages).message)

describe('originNotSavedMessage', () => {
  it('names objects and properties the way the interface does, never by gid', () => {
    setLocale('zh-CN')
    const text = say([entry({}), entry({ gid: 'fig.texts_0', prop: 'ha' }), entry({ gid: 'axes_9.gone', prop: 'visible' })])
    expect(text).toContain('曲线 “setosa”的')
    expect(text).toContain('页面外观')
    expect(text).not.toMatch(/axes_|fig\./)
  })

  it('says plainly what is missing when nothing at all was written', () => {
    setLocale('zh-CN')
    const text = formatMessage(originNotSavedMessage([entry({}), entry({ gid: 'Book1_A', prop: 'cells', kind: 'data' })], () => manifest, 1, true).message)
    expect(text).toContain('未写入：')
    expect(text).not.toContain('准确显示')
  })

  it('puts data first, merges row ranges of a column, and counts what it does not name', () => {
    setLocale('zh-CN')
    const data = ['Book2_D', 'Book2_D[0:8]'].map(gid => entry({ gid, prop: 'cells', kind: 'data' }))
    const styles = ['a', 'b', 'c', 'd'].map(gid => entry({ gid: 'axes_0.lines_0', prop: gid }))
    const text = say([...data, ...styles])
    expect(text.startsWith('数据列 Book2_D 的修改未能写入工程文件')).toBe(true)
    expect(text.match(/Book2_D/g)).toHaveLength(1)
    expect(text).toContain('其他 4\u00a0项')
  })

  it('does not name values that only followed from a named change', () => {
    setLocale('zh-CN')
    const text = say([entry({ prop: 'color' }), entry({ gid: 'fig.texts_0', prop: 'geometry', reason: 'follows' })])
    expect(text).not.toContain('r = 0.87')
    expect(say([entry({ gid: 'fig.texts_0', prop: 'geometry' })])).toContain('n = 150')
  })

  it('leaves a page that kept nothing out of the sentence and lists its items as not written', () => {
    setLocale('zh-CN')
    const lost = entry({ page: 'Graph2', prop: 'ha' })
    const only = originNotSavedMessage([lost], () => manifest, 2, false, ['Graph2'])
    expect(only.message).toBeUndefined()
    expect(only.list).toHaveLength(1)
    expect(only.list![0]).toMatch(/Graph2 .*（未写入）$/)
    const both = originNotSavedMessage([lost, entry({ page: 'Graph4' })], () => manifest, 2, false, ['Graph2'])
    expect(formatMessage(both.message)).toContain('Graph4')
    expect(formatMessage(both.message)).not.toContain('Graph2')
    expect(both.list).toHaveLength(2)
  })

  it('says which page when several were saved', () => {
    setLocale('en-US')
    expect(say([entry({ page: 'Graph2' })], 2)).toContain('on Graph2')
  })

  it('counts instead of naming past three, and hands every name to the details button', () => {
    setLocale('zh-CN')
    const styles = ['color', 'ha', 'va', 'linewidth'].map(prop => entry({ prop }))
    const three = originNotSavedMessage(styles.slice(0, 3), () => manifest, 1)
    expect(three.list).toBeUndefined()
    expect(three.total).toBeUndefined()
    const four = originNotSavedMessage(styles, () => manifest, 1)
    expect(formatMessage(four.message)).toBe('4\u00a0项修改可能无法在工程文件中准确显示。')
    expect(four.list).toHaveLength(4)
    const none = originNotSavedMessage(styles, () => manifest, 1, true)
    expect(none.message).toBeUndefined()
    expect(none.total).toBe(4)
  })

  it('always names data beside a counted style, and lists data first as not written', () => {
    setLocale('zh-CN')
    const styles = ['color', 'ha', 'va', 'linewidth'].map(prop => entry({ prop }))
    const column = entry({ gid: 'Book1_A', prop: 'cells', kind: 'data' })
    const both = originNotSavedMessage([column, ...styles], () => manifest, 1)
    expect(formatMessage(both.message)).toBe('数据列 Book1_A 的修改未能写入工程文件，其他 4\u00a0项可能无法准确显示。')
    expect(both.list?.[0]).toBe('数据列 Book1_A（未写入）')
    const columns = ['A', 'B', 'C', 'D'].map(key => entry({ gid: `Book1_${key}`, prop: 'cells', kind: 'data' }))
    expect(formatMessage(originNotSavedMessage(columns, () => manifest, 1).message)).toContain('4\u00a0个数据列')
  })

  it('spaces digits from Chinese text and keeps names lower case inside an English sentence', () => {
    const numbered = { elements: [{ gid: 'axes_0.fill_0', label: '填充区域 1', role: 'fill' }, ...manifest.elements] } as unknown as Manifest
    const entries = [entry({ gid: 'axes_0.fill_0', prop: 'hatch' }), entry({ gid: 'fig.texts_0', prop: 'ha' })]
    setLocale('zh-CN')
    const zh = formatMessage(originNotSavedMessage(entries, () => numbered, 1).message)
    expect(zh).toContain('填充区域 1 的')
    expect(zh).toContain('”的')
    setLocale('en-US')
    const en = formatMessage(originNotSavedMessage(entries, () => numbered, 1).message)
    expect(en).toMatch(/^[A-Z]/)
    expect(en).toContain(', horizontal')
    setLocale('zh-CN')
  })

  it('names what looks different when only a setting without a name was changed', () => {
    setLocale('zh-CN')
    const setting = entry({ gid: 'axes_0', prop: 'tick_marks', kind: 'setting' })
    const moved = entry({ gid: 'fig.texts_0', prop: 'geometry', reason: 'follows' })
    const text = say([setting, moved])
    expect(text).toContain('n = 150')
    expect(text).not.toContain('页面外观')
    // 另有叫得出名字的改动时，跟着变的仍不点名；图上看不出差别时仍要说有一项没写进
    expect(say([setting, moved, entry({ prop: 'color' })])).not.toContain('n = 150')
    expect(say([setting])).toContain('页面外观')
  })

  it('names a chart setting as the data dialog does, and one without a name as the page look', () => {
    setLocale('zh-CN')
    const setting = (prop: string) => entry({ gid: 'pie', prop, kind: 'setting' })
    expect(say([setting('min_label_percent')])).toBe('标签下限可能无法在工程文件中准确显示。')
    expect(say([setting('tick_marks')])).toContain('页面外观')
    expect(formatMessage(originNotSavedMessage([setting('ring_gap')], () => manifest, 1, true).message)).toBe('未写入：环间距。')
  })
})
