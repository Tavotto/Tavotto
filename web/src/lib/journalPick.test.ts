/**
 * 期刊选择器 / 出处卡的判据层（ADR 0155 PR 2）。用的全是夹具期刊（`fx-*`、`example.invalid`，
 * 来自 golden 向量），不含任何真实期刊数据。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import vectors from '../../../tests/golden/journal_vectors.json'
import { setLocale } from '@/i18n'
import { journalProfile, journalSources, listJournals, loadCatalog, type JournalFieldSource } from './journals'
import {
  adviceSentence,
  cardConclusion,
  groupByPublisher,
  highlightQuote,
  nearestColumnWidth,
  pickJournal,
  requirementRows,
  searchJournals,
  sourcesForCheck,
  valueText,
} from './journalPick'
import { derivePageColumns } from './profile'

const CAT = loadCatalog(vectors.catalog)
const ALL = listJournals(CAT)

/** 自写的小目录：Science 式自有栏位 + Springer 式「只展示不判」的 174 mm */
const MINI = loadCatalog({
  schema: 1,
  catalog_rev: 1,
  publishers: {
    'fx-multi': {
      label: 'Fixture Multi',
      sources: { m1: { url: 'https://example.invalid/fx-multi/a', kind: 'html', retrieved: '2000-01-02' } },
    },
  },
  journals: {
    'fx-sci': {
      label: 'Fixture Sci',
      publisher: 'fx-multi',
      sources: { m1: { url: 'https://example.invalid/fx-sci/a', kind: 'html', retrieved: '2000-01-02' } },
      rules: {
        page_columns: {
          value: [
            { id: 'col2', label: { zh: '2 栏', en: '2 columns' }, width_mm: 121, qualifier: 'exact' },
            { id: 'col3', label: { zh: '3 栏', en: '3 columns' }, width_mm: 184, qualifier: 'exact' },
          ],
          src: 'm1',
          quote: 'FIXTURE 2 columns 121 mm, 3 columns 184 mm',
        },
      },
    },
    'fx-disp': {
      label: 'Fixture Display',
      publisher: 'fx-multi',
      sources: { m1: { url: 'https://example.invalid/fx-disp/a', kind: 'html', retrieved: '2000-01-02' } },
      rules: {
        'info.width_double_mm': { value: 174, src: 'm1', quote: 'FIXTURE double column 174 mm', qualifier: 'typical' },
      },
    },
  },
})

beforeEach(async () => {
  await setLocale('zh-CN')
})

describe('选择器搜索与分组', () => {
  it('名称、缩写、ISSN（带不带连字符都认）都能搜到；大小写与全角不敏感', () => {
    expect(searchJournals(ALL, 'fixture alpha').map((j) => j.journal_id)).toEqual(['fx-alpha'])
    expect(searchJournals(ALL, 'fxa').map((j) => j.journal_id)).toEqual(['fx-alpha'])
    expect(searchJournals(ALL, '0000-0000').map((j) => j.journal_id)).toEqual(['fx-alpha'])
    expect(searchJournals(ALL, '00000000').map((j) => j.journal_id)).toEqual(['fx-alpha'])
    expect(searchJournals(ALL, 'ＦｘＡ').map((j) => j.journal_id)).toEqual(['fx-alpha'])
  })

  it('空查询给全部；没有匹配给空', () => {
    expect(searchJournals(ALL, '  ')).toHaveLength(ALL.length)
    expect(searchJournals(ALL, 'nosuchjournal')).toEqual([])
  })

  it('按出版社分组，同一出版社的期刊在同一组', () => {
    const groups = groupByPublisher(ALL)
    const press = groups.find((g) => g.publisher === 'fx-press')!
    expect(press.journals.map((j) => j.journal_id).sort()).toEqual(
      ALL.filter((j) => j.publisher === 'fx-press').map((j) => j.journal_id).sort(),
    )
    expect(new Set(groups.map((g) => g.publisher)).size).toBe(groups.length)
  })
})

describe('出处卡：一句话与高亮', () => {
  const src = (id: string, path: string) => journalSources(id, CAT)[path]

  it('结论是「字段 值」', () => {
    const s = src('fx-beta', 'widths_mm.double')
    expect(cardConclusion('widths_mm.double', s)).toBe(`双栏 ${s.value} mm`)
  })

  it('摘录里命中的数按数据里的 mark 标出；没给 mark 就按数值找，且 7 不会命中 17 或 7.5', () => {
    expect(highlightQuote('width 183 mm', { mark: '', value: 183, value_alt: null })).toEqual([
      { text: 'width ', hit: false },
      { text: '183', hit: true },
      { text: ' mm', hit: false },
    ])
    expect(highlightQuote('font 17 pt or 7.5 pt', { mark: '', value: 7, value_alt: null })).toEqual([
      { text: 'font 17 pt or 7.5 pt', hit: false },
    ])
    // mark 优先，且一字不差
    expect(highlightQuote('字高统一为7 pt', { mark: '字高统一为7 pt', value: 7, value_alt: null })).toEqual([
      { text: '字高统一为7 pt', hit: true },
    ])
    // value_alt（如 Nature 1.5 栏 120 或 136）也能找
    expect(highlightQuote('120 or 136 mm', { mark: '', value: 999, value_alt: 136 })[1]).toEqual({
      text: '136',
      hit: true,
    })
  })

  it('typical / recommended / range 显示原话，不显示成一个像判据的数', () => {
    const zeta = src('fx-zeta', 'min_effective_font_size_pt')
    expect(zeta.qualifier).toBe('typical')
    expect(valueText('min_effective_font_size_pt', zeta)).toBe(zeta.mark || '有要求')
    // 只有原句、没有可标的数：值这一栏统一「有要求」，原话留给出处卡
    expect(valueText('info.color_mode', { ...zeta, value: 'RGB recommended', mark: '' })).toBe('有要求')
    const wide = src('fx-cols', 'page_columns')
    expect(valueText('page_columns', wide)).toContain('90 mm')
  })

  it('展示项里的对象值不露 JSON：文件格式说成「推荐 … ；可接受 …」，按图类的 dpi 逐项列', () => {
    const base = { qualifier: 'exact', stage: 'any', affects: 'info' } as unknown as JournalFieldSource
    const fmt = { ...base, value: { preferred: ['EPS', 'PDF'], accepted: ['TIFF'] } } as JournalFieldSource
    expect(valueText('info.formats_raw', fmt)).toBe('推荐 EPS / PDF；可接受 TIFF')
    const only = { ...base, value: { preferred: [], accepted: ['AI', 'EPS'] } } as JournalFieldSource
    expect(valueText('info.formats_raw', only)).toBe('可接受 AI / EPS')
    // 一段范围写成「300–600 dpi」，不露技术键名
    const range = { lower: 300, lower_inclusive: true, upper: 600, upper_inclusive: true }
    expect(valueText('min_raster_dpi', { ...only, value: range })).toBe('300–600 dpi')
    const dpi = { ...base, value: { halftone: 300, 'line art': 1000 } } as JournalFieldSource
    expect(valueText('info.dpi_by_kind', dpi)).toBe('halftone 300 dpi / line art 1000 dpi')
    const fonts = { ...base, value: { 中文: '幼圆', 英文: 'Arial' } } as JournalFieldSource
    expect(valueText('info.font_names_raw', fonts)).toBe('中文 幼圆 / 英文 Arial')
  })

  it('min / max 带方向记号；栏位列出全部「名字 + 宽度」', () => {
    expect(valueText('max_font_size_pt', src('fx-zeta', 'max_font_size_pt'))).toBe('≥ 5 pt')
    const cols = src('fx-cols-inherit', 'page_columns')
    expect(valueText('page_columns', cols)).toBe('1 栏 57 mm / 2 栏 121 mm / 3 栏 184 mm')
  })

  it('建议性字号：一张卡里正文与上下标合成一句（Elsevier 式）', () => {
    const entries = Object.fromEntries(sourcesForCheck('font-size-recommended', journalSources('fx-adv', CAT)))
    expect(Object.keys(entries).sort()).toEqual(['min_effective_font_size_pt', 'min_script_font_size_pt'])
    expect(adviceSentence('Elsevier', entries)).toBe(
      '字号记录，请参阅来源原文',
    )
  })

  it('字号反例：图件 8 pt 并非正文限定，6 pt 是下界；卡标题不编造语气或角色', () => {
    const src = journalSources('fx-adv', CAT)
    const general = { ...src.min_effective_font_size_pt, value: 8, quote: 'Make sure you use uniform lettering and sizing of your original artwork(usually 8 pt).' }
    const subscript = { ...src.min_script_font_size_pt, value: 6, quote: 'As a general rule, the lettering on the artwork should have a finished, printed size of 7 pt for normal text and no smaller than 6 pt for subscript and superscript characters.' }
    expect(adviceSentence('Journal', { min_effective_font_size_pt: general, min_script_font_size_pt: subscript })).toBe('字号记录，请参阅来源原文')
    expect(adviceSentence('Journal', { min_effective_font_size_pt: general })).toBe('字号记录，请参阅来源原文')
    expect(adviceSentence('Journal', { min_script_font_size_pt: subscript })).toBe('字号记录，请参阅来源原文')
  })

  it('英文界面：同一张卡换成英文句子', async () => {
    await setLocale('en-US')
    const entries = Object.fromEntries(sourcesForCheck('font-size-recommended', journalSources('fx-adv', CAT)))
    expect(adviceSentence('Elsevier', entries)).toBe(
      'Text size records: see source text',
    )
  })
})

describe('「该期刊未规定」', () => {
  it('期刊没写的要紧项各出一行 source=null，不拿别的规范补', () => {
    const rows = requirementRows(journalSources('fx-delta', CAT))
    expect(rows.map((r) => r.path)).toEqual([
      'page_columns',
      'min_effective_font_size_pt',
      'min_raster_dpi',
      'line_widths_pt',
    ])
    expect(rows.every((r) => r.source === null)).toBe(true)
  })

  it('写了的项有出处、没写的仍是 null；展示项垫底', () => {
    const byPath = new Map(requirementRows(journalSources('fx-adv-own', CAT)).map((r) => [r.path, r]))
    expect(byPath.get('min_effective_font_size_pt')!.source).not.toBeNull()
    expect(byPath.get('min_raster_dpi')!.source).toBeNull()
    const rows = requirementRows(journalSources('fx-beta', CAT))
    expect(rows.find((r) => r.path === 'widths_mm.double')!.source).not.toBeNull()
    expect(rows.at(-1)!.path.startsWith('info.')).toBe(true)
  })
})

describe('期刊更希望的分辨率（info.preferred_raster_dpi）', () => {
  it('紧跟在「位图分辨率」后面、写出数；只有它时不再补「未记录」一行', () => {
    const floor = journalSources('fx-beta', CAT).min_raster_dpi
    const wanted: JournalFieldSource = { ...floor, value: 600, qualifier: 'recommended', strength: 'preferred' }
    const paths = requirementRows({ min_raster_dpi: floor, 'info.preferred_raster_dpi': wanted }).map((r) => r.path)
    expect(paths.indexOf('info.preferred_raster_dpi')).toBe(paths.indexOf('min_raster_dpi') + 1)
    expect(valueText('info.preferred_raster_dpi', wanted)).toBe('600 dpi')
    expect(requirementRows({ 'info.preferred_raster_dpi': wanted }).some((r) => r.path === 'min_raster_dpi')).toBe(false)
  })
})

describe('按图类的分辨率下限与通用「位图分辨率」行（ADR 0227）', () => {
  it('通用值没记录、按图类的下限已列出：不再补「位图分辨率 未记录」一行，按图类的行都在', () => {
    // fx-zulu 从出版社继承了通用的 min_raster_dpi：拿掉它，只剩按图类的两条
    const { min_raster_dpi: _inherited, ...kindOnly } = journalSources('fx-zulu', CAT)
    const rows = requirementRows(kindOnly)
    const paths = rows.map((r) => r.path)
    expect(paths).not.toContain('min_raster_dpi')
    expect(paths).toContain('min_raster_dpi_line_art')
    expect(paths).toContain('min_raster_dpi_photo')
    expect(rows.every((r) => r.path !== 'min_raster_dpi' || r.source !== null)).toBe(true)
  })

  it('一条按图类的行都没有：照旧补「未记录」；有通用值：照旧列通用那一行', () => {
    expect(requirementRows(journalSources('fx-delta', CAT)).find((r) => r.path === 'min_raster_dpi')!.source).toBeNull()
    // 有通用值（fx-zulu 继承来的 450 dpi）：那一行照旧在，按图类的行也在
    const rows = requirementRows(journalSources('fx-zulu', CAT))
    expect(rows.find((r) => r.path === 'min_raster_dpi')!.source).not.toBeNull()
    expect(rows.map((r) => r.path)).toContain('min_raster_dpi_line_art')
  })
})

describe('随包种子：Elsevier 系继承到栏位表，切过去页宽跟到最近的一栏', () => {
  it('chemical-engineering-journal：90 / 140 / 190，页宽 150 → 140', () => {
    const shipped = loadCatalog()
    expect(pickJournal('chemical-engineering-journal', shipped, { pageW: 150 }).pageW).toBe(140)
    expect(
      derivePageColumns(journalProfile('chemical-engineering-journal', shipped)).map((c) => c.width_mm),
    ).toEqual([90, 140, 190])
    expect(pickJournal('water-research', shipped, { pageW: 100 }).pageW).toBe(90)
  })
})

describe('选期刊：页宽跟栏', () => {
  it('自有栏位：取离当前页宽最近的一栏（同距取窄）', () => {
    const cols = derivePageColumns(journalProfile('fx-sci', MINI))
    expect(cols.map((c) => c.width_mm)).toEqual([121, 184])
    expect(nearestColumnWidth(cols, 90)).toBe(121)
    expect(nearestColumnWidth(cols, 180)).toBe(184)
    expect(nearestColumnWidth(cols, (121 + 184) / 2)).toBe(121)
  })

  it('期刊没规定栏宽：页宽不动（null）', () => {
    expect(pickJournal('fx-delta', CAT, { pageW: 90 }).pageW).toBeNull()
  })

  it('Springer 式 174 mm 只展示、不参与：栏位里没有它，页宽不动', () => {
    const pick = pickJournal('fx-disp', MINI, { pageW: 90 })
    expect(pick.pageW).toBeNull()
    expect(journalSources('fx-disp', MINI)['info.width_double_mm'].affects).toBe('info')
  })

  it('绑定存覆盖 + journalRef + 精简出处，底是中性底', () => {
    const pick = pickJournal('fx-sci', MINI, { pageW: 90, follow: true })
    const b = pick.binding
    expect(b.id).toBe('journal-base-v1')
    expect(b.journalRef).toMatchObject({ id: 'fx-sci', catalogRev: 1, label: 'Fixture Sci', retrieved: '2000-01-02' })
    expect(b.journal).toBeTruthy()
    expect(b.follow).toBe(true)
    const stored = b.journalSources as Record<string, JournalFieldSource>
    expect(stored.page_columns.quote).toContain('121 mm')
    expect(stored.page_columns.overrides).toBeNull()
    expect(pick.pageW).toBe(121)
  })
})

describe('要求清单的行', () => {
  it('severity.* 不是期刊的要求，不进清单；单栏排在双栏前；数组值带单位', () => {
    const rows = requirementRows(journalSources('fx-beta', CAT))
    const paths = rows.map((r) => r.path)
    expect(paths.some((p) => p.startsWith('severity.'))).toBe(false)
    expect(paths.indexOf('widths_mm.single')).toBeLessThan(paths.indexOf('widths_mm.double'))
    const lines = rows.find((r) => r.path === 'line_widths_pt')!
    expect(valueText('line_widths_pt', lines.source!)).toBe('0.5 / 1 pt')
  })
})
