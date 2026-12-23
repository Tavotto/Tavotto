import { describe, expect, it } from 'vitest'
import { buildReleaseNotesView, notesLangFor, parseNotesDoc } from './releaseNotes'

const LABELS = {
  levels: {
    breaking: { en: 'Before you upgrade', 'zh-CN': '升级前须知' },
    feature: { en: 'New', 'zh-CN': '新功能' },
    improvement: { en: 'Improved', 'zh-CN': '改进' },
    fix: { en: 'Fixed', 'zh-CN': '修复' },
    security: { en: 'Security', 'zh-CN': '安全' },
  },
  areas: {},
}

const item = (id: string, level: string, en: string, zh?: string) => ({
  id,
  level,
  area: 'canvas',
  title: { en, ...(zh ? { 'zh-CN': zh } : {}) },
  body: { en: `${en} body`, ...(zh ? { 'zh-CN': `${zh}正文` } : {}) },
})

const doc = (version: string, items: unknown[], extra: Record<string, unknown> = {}) => ({
  schema: 1,
  version,
  date: '2026-12-22',
  intro: { en: `Intro ${version}`, 'zh-CN': `总述 ${version}` },
  highlights: [],
  items,
  labels: LABELS,
  links: { en: `https://x/${version}.md`, 'zh-CN': `https://x/${version}.zh-CN.md` },
  ...extra,
})

describe('notesLangFor', () => {
  it('only Chinese interfaces get the Chinese log; every other language gets English', () => {
    expect(notesLangFor('zh-CN')).toBe('zh-CN')
    expect(notesLangFor('zh-TW')).toBe('zh-CN')
    expect(notesLangFor('en-US')).toBe('en')
    expect(notesLangFor('ja-JP')).toBe('en')
    expect(notesLangFor(undefined)).toBe('en')
  })
})

describe('parseNotesDoc', () => {
  it('rejects unknown schemas and malformed docs', () => {
    expect(parseNotesDoc(doc('1.0.4', []))).not.toBeNull()
    expect(parseNotesDoc({ ...doc('1.0.4', []), schema: 2 })).toBeNull()
    expect(parseNotesDoc({ schema: 1, version: '1.0.4' })).toBeNull()
    expect(parseNotesDoc('nope')).toBeNull()
  })

  it('drops items with an unknown level or no title instead of failing the whole doc', () => {
    const d = parseNotesDoc(
      doc('1.0.4', [item('a', 'fix', 'A'), item('b', 'nonsense', 'B'), { id: 'c', level: 'fix', title: {} }]),
    )
    expect(d?.items.map((i) => i.id)).toEqual(['a'])
  })
})

describe('buildReleaseNotesView', () => {
  it('groups in the fixed order, with security fixes first in Fixed and labelled in the log language', () => {
    const v = buildReleaseNotesView(
      [
        doc('1.0.4', [
          item('fix1', 'fix', 'Fix one', '修复一'),
          item('sec', 'security', 'Sec', '安全修复'),
          item('new', 'feature', 'Shiny', '新东西'),
          item('brk', 'breaking', 'Renamed', '改名了'),
        ]),
      ],
      'zh-CN',
    )!
    expect(v.groups.map((g) => g.label)).toEqual(['升级前须知', '新功能', '修复'])
    const fixed = v.groups[2]
    expect(fixed.items.map((i) => [i.title, i.security])).toEqual([
      ['安全修复', true],
      ['修复一', false],
    ])
    expect(v.securityLabel).toBe('安全')
    expect(v.fullUrl).toBe('https://x/1.0.4.zh-CN.md')
    expect(v.intro).toBe('总述 1.0.4')
  })

  it('a non-Chinese interface reads the English log', () => {
    const v = buildReleaseNotesView([doc('1.0.4', [item('a', 'fix', 'Fix', '修复')])], 'ja-JP')!
    expect(v.lang).toBe('en')
    expect(v.groups[0]).toMatchObject({ label: 'Fixed', items: [{ title: 'Fix', body: 'Fix body' }] })
  })

  it('an item missing the chosen language falls back to the other one for that item only', () => {
    const v = buildReleaseNotesView(
      [doc('1.0.4', [item('a', 'fix', 'Only English'), item('b', 'fix', 'Both', '都有')])],
      'zh-CN',
    )!
    expect(v.groups[0].items.map((i) => i.title)).toEqual(['Only English', '都有'])
  })

  it('several versions merge into one list, each item tagged with its version; intro is the target’s', () => {
    const v = buildReleaseNotesView(
      [
        doc('1.0.6', [item('a', 'fix', 'Six')]),
        doc('1.0.5', [item('a', 'fix', 'Five'), item('b', 'breaking', 'Changed')]),
      ],
      'en',
      true,
    )!
    expect(v.versions).toEqual(['1.0.6', '1.0.5'])
    expect(v.truncated).toBe(true)
    // 不全时链官网版本目录（英文界面 → 英文目录），不链目标版那一份
    expect(v.fullUrl).toBe('https://www.tavotto.com/changelog/')
    expect(v.intro).toBe('Intro 1.0.6')
    expect(v.groups[0]).toMatchObject({ level: 'breaking', items: [{ title: 'Changed', version: '1.0.5' }] })
    expect(v.groups[1].items.map((i) => [i.title, i.version])).toEqual([
      ['Six', '1.0.6'],
      ['Five', '1.0.5'],
    ])
    // 同一 id 在两版里各出现一次：渲染用的 key 不能撞
    expect(new Set(v.groups[1].items.map((i) => i.id)).size).toBe(2)
  })

  it('a single version is not tagged', () => {
    const v = buildReleaseNotesView([doc('1.0.4', [item('a', 'fix', 'A')])], 'en')!
    expect(v.groups[0].items[0].version).toBeNull()
  })

  it('highlights are titles of the target version’s items, in the listed order', () => {
    const v = buildReleaseNotesView(
      [
        doc('1.0.4', [item('a', 'fix', 'A', '甲'), item('b', 'feature', 'B', '乙')], {
          highlights: ['b', 'missing', 'a'],
        }),
      ],
      'zh-CN',
    )!
    expect(v.highlights).toEqual(['乙', '甲'])
  })

  it('nothing usable means null, so the caller falls back to the summary text', () => {
    expect(buildReleaseNotesView([], 'en')).toBeNull()
    expect(buildReleaseNotesView([{ schema: 9 }], 'en')).toBeNull()
    expect(buildReleaseNotesView([doc('1.0.4', [])], 'en')).toBeNull()
  })

  it('a missing group label falls back to the level key instead of breaking the view', () => {
    const v = buildReleaseNotesView([doc('1.0.4', [item('a', 'fix', 'A')], { labels: {} })], 'en')!
    expect(v.groups[0].label).toBe('fix')
  })
})
