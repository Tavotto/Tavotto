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
    expect(text).not.toContain('完美')
  })

  it('puts data first, merges row ranges of a column, and counts what it does not name', () => {
    setLocale('zh-CN')
    const data = ['Book2_D', 'Book2_D[0:8]'].map(gid => entry({ gid, prop: 'cells', kind: 'data' }))
    const styles = ['a', 'b', 'c', 'd'].map(gid => entry({ gid: 'axes_0.lines_0', prop: gid }))
    const text = say([...data, ...styles])
    expect(text.startsWith('数据列 Book2_D 的修改未能写入工程文件')).toBe(true)
    expect(text.match(/Book2_D/g)).toHaveLength(1)
    expect(text).toContain('等 4 项')
  })

  it('does not name values that only followed from a named change', () => {
    setLocale('zh-CN')
    const text = say([entry({ prop: 'color' }), entry({ gid: 'fig.texts_0', prop: 'geometry', reason: 'follows' })])
    expect(text).not.toContain('r = 0.87')
    expect(say([entry({ gid: 'fig.texts_0', prop: 'geometry' })])).toContain('n = 150')
  })

  it('says which page when several were saved', () => {
    setLocale('en-US')
    expect(say([entry({ page: 'Graph2' })], 2)).toContain('on Graph2')
  })

  it('hands the whole list to the details button only when the sentence cannot name it', () => {
    setLocale('zh-CN')
    const styles = ['a', 'b', 'c', 'd'].map(prop => entry({ prop }))
    expect(originNotSavedMessage(styles.slice(0, 3), () => manifest, 1).list).toBeUndefined()
    expect(originNotSavedMessage(styles, () => manifest, 1).list).toHaveLength(4)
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
})
