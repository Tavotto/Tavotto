/**
 * 推荐配色的纯逻辑（ADR 0210 §四、§五、§七）：
 * 1. 色键表：同身份跨子图成一组；槽一旦分配就不动；归一化同名只建议并入；没有身份的不参与。
 * 2. 排序：色数不够 / 撞色的排后；默认 batlowS 过得了就用它，过不了换排第一的。
 * 3. 计划：只写配色管的那几格；用户手改过的不覆盖；一次计划 = 一次 commit 的全部 patch。
 * 4. 目录：期刊风格色板带 copyleft 标记；Okabe–Ito 只有目录里一份色值。
 */
import { describe, expect, it } from 'vitest'
import type { Manifest, ManifestElement } from '@/lib/api'
import type { PanelObject, PanelOverride } from '@/types/document'
import { DEFAULT_SCHEME, PALETTES, paletteById } from './catalog'
import {
  assignUnlabeledSlots,
  collectSeries,
  emptyTable,
  looksNeutral,
  mergeKeys,
  normalizeName,
  readColorKeys,
  reconcile,
  setNeutral,
  setScheme,
  unidentifiedPanelIds,
} from './colorKeys'
import { planPalette } from './plan'
import { colorForSlot, evaluate, initialScheme, rankPalettes } from './rank'
import { OKABE_ITO } from '@/lib/swatches'
import { canvasToDoc, docToCanvas, type FigureDocument } from '@/types/document'
import copyleftEmpty from './copyleftEmpty.json'
import { copyleftExcluded, isCopyleftCatalog, noCopyleftPalettes } from '../../../scripts/palette-copyleft-path.mjs'

/** 假的身份摘要：同名同摘要、不含原文（真摘要是 sha256 的前 16 位） */
const id = (label: string) => {
  let h = 2166136261
  for (const ch of label) h = Math.imul(h ^ ch.codePointAt(0)!, 16777619) >>> 0
  return `l1:${h.toString(16).padStart(8, '0')}${(h ^ 0xa5a5a5a5).toString(16).padStart(8, '0')}`
}

function series(gid: string, label: string | null, role = 'line'): ManifestElement {
  const prop = role === 'line' ? 'color' : 'facecolor'
  return {
    gid,
    role,
    label: gid,
    ...(label !== null ? { identity: id(label) } : {}),
    bbox: [0, 0, 1, 1],
    editable: [
      { prop, type: 'color', value: '#000000' },
      { prop: 'label', type: 'text', value: label ?? '' },
    ],
    draggable: false,
  } as unknown as ManifestElement
}

const manifestOf = (els: ManifestElement[]): Manifest =>
  ({ stem: 'f', size_mm: [80, 60], elements: [{ gid: 'axes_0', role: 'axes', label: 'ax', bbox: [0, 0, 1, 1], editable: [], draggable: false }, ...els] }) as unknown as Manifest

const panel = (pid: string, overrides: PanelOverride[] = []): PanelObject =>
  ({ id: pid, type: 'panel', fileId: `${pid}.pdf`, fileKind: 'pdf', nativeW: 80, nativeH: 60, x: 0, y: 0, w: 80, h: 60, overrides }) as unknown as PanelObject

/** 两张子图：A 里 Control、Drug A，B 里顺序反过来，外加一条没名字的 */
function twoPanels(overridesB: PanelOverride[] = []) {
  const pA = panel('A')
  const pB = panel('B', overridesB)
  const ms: Record<string, Manifest> = {
    A: manifestOf([series('axes_0.lines_0', 'Control'), series('axes_0.lines_1', 'Drug A')]),
    B: manifestOf([
      series('axes_0.lines_0', 'Drug A'),
      series('axes_0.lines_1', 'Control'),
      series('axes_0.lines_2', null),
    ]),
  }
  return { panels: [pA, pB], manifestOf: (p: PanelObject) => ms[p.id] }
}

describe('色键表', () => {
  it('同一个显式 label 跨子图是同一组，顺序不同也同色', () => {
    const { panels, manifestOf: m } = twoPanels()
    const r = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(panels, m))
    expect(r.groups.map((g) => [g.name, g.slot, g.series.length])).toEqual([
      ['Control', 0, 2],
      ['Drug A', 1, 2],
    ])
    expect(r.unlabeled.map((s) => s.gid)).toEqual(['axes_0.lines_2'])
    // 文档里只有身份摘要，没有 label 原文
    expect(JSON.stringify(r.table)).not.toContain('Drug A')
  })

  it('槽一旦分配就不动：新组取最小空槽，消失的组也不让出槽', () => {
    const { panels, manifestOf: m } = twoPanels()
    const t1 = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(panels, m)).table
    // 第二次只剩 Drug A，再加一组新的
    const only = [panel('A')]
    const t2 = reconcile(t1, collectSeries(only, () => manifestOf([series('axes_0.lines_0', 'Drug A'), series('axes_0.lines_1', 'Drug B')])))
    expect(t2.groups.map((g) => [g.name, g.slot])).toEqual([
      ['Drug A', 1],
      ['Drug B', 2],
    ])
    expect(t2.table.keys.map((k) => k.slot)).toEqual([0, 1, 2])
  })

  it('归一化后同名（大小写、全半角、空格）只建议并入，确认后才合', () => {
    const p = [panel('A')]
    const ms = manifestOf([series('l0', 'Drug A'), series('l1', 'ｄｒｕｇ  a')])
    const r = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(p, () => ms))
    expect(r.groups).toHaveLength(2)
    expect(r.merges).toEqual([{ into: 'k1', from: 'k2', name: 'Drug A' }])
    const merged = mergeKeys(r.table, 'k1', 'k2')
    const r2 = reconcile(merged, collectSeries(p, () => ms))
    expect(r2.groups.map((g) => [g.key, g.series.length])).toEqual([['k1', 2]])
    expect(r2.merges).toEqual([])
    expect(normalizeName('  Ｃｏｎｔｒｏｌ\tGroup ')).toBe('control group')
  })

  it('对照组只建议中性灰；设上后取消回到最小空槽', () => {
    const { panels, manifestOf: m } = twoPanels()
    const r = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(panels, m))
    expect(r.groups.map((g) => g.suggestNeutral)).toEqual([true, false])
    expect(r.table.keys[0].slot).toBe(0) // 没有自动生效
    const n = setNeutral(r.table, 'k1', true)
    expect(n.keys[0].slot).toBe('neutral')
    expect(reconcile(n, collectSeries(panels, m)).groups[0].suggestNeutral).toBe(false)
    expect(setNeutral(n, 'k1', false).keys[0].slot).toBe(0)
    for (const name of ['Vehicle', 'WT', 'wild-type', 'Sham', '对照组', 'DMSO']) expect(looksNeutral(name)).toBe(true)
    for (const name of ['Drug A', 'Controlled release', 'KO']) expect(looksNeutral(name)).toBe(false)
  })

  it('从文档读：形状不对的整份不认，坏条目逐条丢', () => {
    expect(readColorKeys(null)).toBeNull()
    expect(readColorKeys({ version: 2, scheme: 'x', keys: [] })).toBeNull()
    const t = readColorKeys({
      version: 1,
      scheme: 'okabe-ito',
      keys: [
        { key: 'k1', slot: 0, identities: ['l1:a'] },
        { key: 'k2', slot: 0, identities: ['l1:b'] }, // 槽重复
        { key: 'k3', slot: -1, identities: ['l1:c'] },
        { key: 'k4', slot: 'neutral', identities: ['l1:a', 'l1:d'] }, // l1:a 已归 k1
        'junk',
      ],
      owned: [{ panel: 'A', gid: 'g', prop: 'color', value: '#000000' }, { panel: 'A' }],
    })!
    expect(t.keys).toEqual([
      { key: 'k1', slot: 0, identities: ['l1:a'] },
      { key: 'k4', slot: 'neutral', identities: ['l1:d'] },
    ])
    expect(t.owned).toHaveLength(1)
  })

  it('换方案只换槽到颜色，不动键到槽', () => {
    const { panels, manifestOf: m } = twoPanels()
    const t = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(panels, m)).table
    const t2 = setScheme(t, 'okabe-ito')
    expect(t2.keys).toBe(t.keys)
    expect(t2.scheme).toBe('okabe-ito')
  })
})

/** 复刻 seaborn 小提琴：主体是 `fill`（不在配色名单里），内部须线 / 箱体 / 中位数点是无名 `line`，引擎判成装饰线 */
const decor = (gid: string): ManifestElement => ({ ...series(gid, null), palette_series: false }) as ManifestElement
const violinManifest = (unclaimed = 3): Manifest => ({
  ...manifestOf([
    { gid: 'axes_0.fill_0', role: 'fill', label: 'f', bbox: [0, 0, 1, 1], editable: [], draggable: false } as unknown as ManifestElement,
    decor('axes_0.lines_0'),
    decor('axes_0.lines_1'),
    decor('axes_0.lines_2'),
  ]),
  ...(unclaimed ? { palette_unclaimed: unclaimed } : {}),
})

describe('装饰线不是系列（ADR 0210 修订 2026-12-09：小提琴不被改坏）', () => {
  it('collectSeries 跳过 palette_series=false；字段缺席或为 true 的照旧是系列', () => {
    const m = manifestOf([series('axes_0.lines_0', 'A'), decor('axes_0.lines_1'), { ...series('axes_0.lines_2', 'B'), palette_series: true } as ManifestElement])
    const got = collectSeries([panel('A')], () => m)
    expect(got.map((s) => s.gid)).toEqual(['axes_0.lines_0', 'axes_0.lines_2'])
  })

  it('字段缺席（旧后端）时与过去逐字相同：每一条 line 都是系列', () => {
    const m = manifestOf([series('axes_0.lines_0', null), series('axes_0.lines_1', null), series('axes_0.lines_2', null)])
    expect(collectSeries([panel('A')], () => m).map((s) => s.gid)).toEqual(['axes_0.lines_0', 'axes_0.lines_1', 'axes_0.lines_2'])
  })

  it('整张小提琴面板不写任何颜色，并被计入「认不出数据系列」', () => {
    const pV = panel('V')
    const pL = panel('L')
    const ms: Record<string, Manifest> = { V: violinManifest(), L: manifestOf([series('axes_0.lines_0', 'Control')]) }
    const m = (p: PanelObject) => ms[p.id]
    const rec = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries([pV, pL], m))
    const plan = planPalette(rec.table, paletteById(DEFAULT_SCHEME)!, rec.groups, [pV, pL], undefined, undefined, rec.unlabeled)
    expect(plan.panels.map((p) => p.panel.id)).toEqual(['L'])
    expect(unidentifiedPanelIds([pV, pL], m)).toEqual(['V'])
  })

  it('有数据型的面、却还有真系列的面板不算「认不出」（误差带 + 有名曲线）', () => {
    const m = { ...manifestOf([series('axes_0.lines_0', 'mean')]), palette_unclaimed: 1 } as Manifest
    expect(unidentifiedPanelIds([panel('A')], () => m)).toEqual([])
  })

  it('没有 palette_unclaimed（旧后端或没有数据型的面）永远不报', () => {
    expect(unidentifiedPanelIds([panel('A')], () => violinManifest(0))).toEqual([])
  })
})

/** 小提琴 / 箱线的主体：引擎写 `palette_body: true`，原色在 `facecolor`（被配色改过时 `value_original` 才是脚本原来的） */
const body = (gid: string, orig: string, now = orig, role = 'fill'): ManifestElement =>
  ({
    gid,
    role,
    label: gid,
    bbox: [0, 0, 1, 1],
    draggable: false,
    palette_body: true,
    editable: [{ prop: 'facecolor', type: 'color', value: now, ...(now !== orig ? { value_original: orig } : {}) }],
  }) as unknown as ManifestElement

describe('主体按原色分类取色（ADR 0210 修订 2026-12-10）', () => {
  const hueViolin = (): Manifest =>
    manifestOf([
      body('axes_0.fill_0', '#3274a1'),
      body('axes_0.fill_1', '#e1812c'),
      body('axes_0.fill_2', '#3274a1'),
      body('axes_0.fill_3', '#e1812c'),
      decor('axes_0.lines_0'),
    ])

  it('只有 palette_body 为真的 fill / patch 才参与；伴随带、缺字段的不参与', () => {
    const band = { ...body('axes_0.fill_9', '#1f77b4'), palette_body: undefined } as ManifestElement
    const box = body('axes_0.patches_0', '#3274a1', '#3274a1', 'patch')
    const m = manifestOf([body('axes_0.fill_0', '#3274a1'), band, box])
    const got = collectSeries([panel('A')], () => m)
    expect(got.map((s) => [s.gid, s.prop, s.bodyClass])).toEqual([
      ['axes_0.fill_0', 'facecolor', '#3274a1'],
      ['axes_0.patches_0', 'facecolor', '#3274a1'],
    ])
  })

  it('同一张图里原色相同的主体共用一个槽，按第一次出现的先后；换图各自从头', () => {
    const ms: Record<string, Manifest> = { A: hueViolin(), B: manifestOf([body('axes_0.fill_0', '#e1812c'), body('axes_0.fill_1', '#3274a1')]) }
    const panels = [panel('A'), panel('B')]
    const rec = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(panels, (p) => ms[p.id]))
    expect(rec.groups).toEqual([])
    expect(assignUnlabeledSlots(rec.groups, rec.unlabeled).map((u) => [u.series.panelId, u.series.gid, u.slot])).toEqual([
      ['A', 'axes_0.fill_0', 0],
      ['A', 'axes_0.fill_1', 1],
      ['A', 'axes_0.fill_2', 0],
      ['A', 'axes_0.fill_3', 1],
      ['B', 'axes_0.fill_0', 0],
      ['B', 'axes_0.fill_1', 1],
    ])
  })

  it('分类看脚本原色（value_original），不看此刻的颜色：被改过的主体不会因此换类', () => {
    const m = manifestOf([
      body('axes_0.fill_0', '#3274a1', '#ff0000'),
      body('axes_0.fill_1', '#e1812c', '#ff0000'),
      body('axes_0.fill_2', '#3274a1', '#009e73'),
    ])
    const rec = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries([panel('A')], () => m))
    expect(assignUnlabeledSlots(rec.groups, rec.unlabeled).map((u) => u.slot)).toEqual([0, 1, 0])
  })

  it('有名字的组已占的槽跳过；系列（非主体）仍一条一槽', () => {
    const m = manifestOf([series('axes_0.lines_0', 'Control'), body('axes_0.fill_0', '#3274a1'), body('axes_0.fill_1', '#e1812c'), series('axes_0.lines_1', null)])
    const rec = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries([panel('A')], () => m))
    expect(assignUnlabeledSlots(rec.groups, rec.unlabeled).map((u) => [u.series.gid, u.slot])).toEqual([
      ['axes_0.fill_0', 1],
      ['axes_0.fill_1', 2],
      ['axes_0.lines_1', 3],
    ])
  })

  it('写入计划写 facecolor，同类主体同色；装饰线不写；整张面板因此不再算「认不出」', () => {
    const p = panel('A')
    const m = { ...hueViolin(), palette_unclaimed: 2 } as Manifest
    const rec = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries([p], () => m))
    const palette = paletteById(DEFAULT_SCHEME)!
    const plan = planPalette(rec.table, palette, rec.groups, [p], undefined, undefined, rec.unlabeled)
    const patches = plan.panels[0].patches
    expect(patches.map((x) => [x.gid, x.prop])).toEqual([
      ['axes_0.fill_0', 'facecolor'],
      ['axes_0.fill_1', 'facecolor'],
      ['axes_0.fill_2', 'facecolor'],
      ['axes_0.fill_3', 'facecolor'],
    ])
    expect(patches[0].value).toBe(patches[2].value)
    expect(patches[1].value).toBe(patches[3].value)
    expect(patches[0].value).not.toBe(patches[1].value)
    expect(unidentifiedPanelIds([p], () => m)).toEqual([])
  })

  const coll = (gid: string, color: string, part = true): ManifestElement =>
    ({
      gid,
      role: 'linecoll',
      label: gid,
      bbox: [0, 0, 1, 1],
      draggable: false,
      ...(part ? { palette_body_part: true } : {}),
      editable: [{ prop: 'color', type: 'color', value: color }],
    }) as unknown as ManifestElement
  const legendEntry = (gid: string, color: string): ManifestElement =>
    ({
      gid,
      role: 'legend_text',
      label: gid,
      bbox: [0, 0, 1, 1],
      draggable: false,
      legend_entry: { index: 0 },
      editable: [
        { prop: 'text', type: 'text', value: 'x' },
        { prop: 'handle_color', type: 'color', value: color },
      ],
    }) as unknown as ManifestElement

  it('伴随线组与装饰线：原色与同一个 axes 里某类主体相同就跟着改，不同的保持不动', () => {
    const m = manifestOf([
      body('axes_0.fill_0', '#1f77b4'),
      body('axes_0.fill_1', '#ff7f0e'),
      coll('axes_0.linecoll_2', '#1f77b4'), // matplotlib violinplot 的 cbars：与第一类同色
      coll('axes_0.linecoll_3', '#ff7f0e'),
      coll('axes_0.linecoll_4', '#404040'), // 原色不同：不动
      { ...series('axes_0.lines_0', null), palette_series: false, editable: [{ prop: 'color', type: 'color', value: '#ff7f0e' }] } as ManifestElement, // 同色装饰线跟
      { ...series('axes_0.lines_1', null), palette_series: false, editable: [{ prop: 'color', type: 'color', value: '#404040' }] } as ManifestElement, // 深灰内箱：不动
      coll('axes_1.linecoll_0', '#1f77b4'), // 别的 axes 里没有这类主体：不跟
    ])
    const rec = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries([panel('A')], () => m))
    const got = assignUnlabeledSlots(rec.groups, rec.unlabeled).map((u) => [u.series.gid, u.slot])
    expect(got).toEqual([
      ['axes_0.fill_0', 0],
      ['axes_0.fill_1', 1],
      ['axes_0.linecoll_2', 0],
      ['axes_0.linecoll_3', 1],
      ['axes_0.lines_0', 1],
    ])
  })

  it('图例色块（handle_color）与主体同原色：跟着同槽改', () => {
    const m = manifestOf([
      body('axes_0.fill_0', '#3274a1'),
      body('axes_0.fill_1', '#e1812c'),
      legendEntry('axes_0.legend.texts_0', '#3274a1'),
      legendEntry('axes_0.legend.texts_1', '#e1812c'),
    ])
    const rec = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries([panel('A')], () => m))
    const got = assignUnlabeledSlots(rec.groups, rec.unlabeled).map((u) => [u.series.gid, u.series.prop, u.slot])
    expect(got).toEqual([
      ['axes_0.fill_0', 'facecolor', 0],
      ['axes_0.fill_1', 'facecolor', 1],
      ['axes_0.legend.texts_0', 'handle_color', 0],
      ['axes_0.legend.texts_1', 'handle_color', 1],
    ])
  })

  it('图例关联不上（两类以上主体、有图例项、没有一个色块同色）：这个 axes 的主体不改色，并计入「认不出」', () => {
    const m = {
      ...manifestOf([
        body('axes_0.fill_0', '#3274a1'),
        body('axes_0.fill_1', '#e1812c'),
        legendEntry('axes_0.legend.texts_0', '#123456'),
      ]),
      palette_unclaimed: 0,
    } as Manifest
    expect(collectSeries([panel('A')], () => m)).toEqual([])
    expect(unidentifiedPanelIds([panel('A')], () => m)).toEqual(['A'])
  })

  it('只有一类主体、或没有图例：不受图例影响，照常上色', () => {
    const one = manifestOf([body('axes_0.fill_0', '#3274a1'), legendEntry('axes_0.legend.texts_0', '#123456')])
    expect(collectSeries([panel('A')], () => one).map((s) => s.gid)).toEqual(['axes_0.fill_0'])
    const noLegend = manifestOf([body('axes_0.fill_0', '#3274a1'), body('axes_0.fill_1', '#e1812c')])
    expect(collectSeries([panel('A')], () => noLegend)).toHaveLength(2)
  })

  it('旧后端（没有 palette_body）：小提琴仍然一格都不写，并算「认不出」', () => {
    const m = violinManifest()
    expect(collectSeries([panel('V')], () => m)).toEqual([])
    expect(unidentifiedPanelIds([panel('V')], () => m)).toEqual(['V'])
  })
})

describe('近乎单色的方案降权（ADR 0210 §五 修订 2026-12-08）', () => {
  it('turku S 前三色近乎单色：三组时不排第一，也排在所有不单色且过约束的方案之后', () => {
    const ranked = rankPalettes([0, 1, 2])
    const turku = ranked.findIndex((r) => r.palette.id === 'crameri.turkuS')
    expect(ranked[turku].mono).toBe(true)
    expect(ranked[0].palette.id).not.toBe('crameri.turkuS')
    const firstMono = ranked.findIndex((r) => r.fits && r.mono)
    const lastOkFit = ranked.findLastIndex((r) => r.fits && !r.mono)
    expect(lastOkFit).toBeLessThan(firstMono)
  })

  it('常见分类色板不受影响：不被判成单色，彼此的相对顺序与只看最小色差时一致', () => {
    const slots = [0, 1, 2]
    for (const id of ['okabe-ito', 'tol.bright', 'colorbrewer.set1', 'colorbrewer.dark2', 'ggsci.npg']) {
      expect(evaluate(paletteById(id)!, slots).mono, id).toBe(false)
    }
    const ranked = rankPalettes(slots).filter((r) => !r.mono)
    const byScoreOnly = [...ranked].sort(
      (a, b) =>
        Number(b.fits) - Number(a.fits) ||
        (b.tooFew ? -1 : (b.closest?.deltaE ?? Infinity)) - (a.tooFew ? -1 : (a.closest?.deltaE ?? Infinity)),
    )
    expect(ranked.map((r) => r.palette.id)).toEqual(byScoreOnly.map((r) => r.palette.id))
  })

  it('一组或只有中性灰时不判单色；两组起就判（两组的画布上 turku S 也不排第一）', () => {
    expect(evaluate(paletteById('crameri.turkuS')!, [0]).mono).toBe(false)
    expect(evaluate(paletteById('crameri.turkuS')!, ['neutral', 0]).mono).toBe(false)
    expect(evaluate(paletteById('crameri.turkuS')!, [0, 1]).mono).toBe(true)
    const ranked = rankPalettes([0, 1])
    expect(ranked[0].palette.id).not.toBe('crameri.turkuS')
    for (const id of ['okabe-ito', 'tol.vibrant', 'ggsci.jco']) expect(evaluate(paletteById(id)!, [0, 1]).mono, id).toBe(false)
  })
})

describe('推荐排序', () => {
  it('色数不够的排后，且不循环复用颜色', () => {
    const tol = paletteById('tol.high-contrast')!
    expect(colorForSlot(3, tol)).toBeNull()
    const r = evaluate(tol, [0, 1, 2, 3])
    expect([r.tooFew, r.fits]).toEqual([true, false])
    const ranked = rankPalettes([0, 1, 2, 3])
    expect(ranked.findIndex((x) => x.palette.id === 'tol.high-contrast')).toBeGreaterThan(
      ranked.findLastIndex((x) => x.fits),
    )
  })

  it('过了硬约束的在前，按四种视觉下的最小色差从大到小', () => {
    const ranked = rankPalettes([0, 1, 2, 'neutral'])
    const fit = ranked.filter((r) => r.fits)
    expect(fit.length).toBeGreaterThan(3)
    // 近乎单色的方案另排在后面（次级降权），两段各自按最小色差从大到小
    for (const part of [fit.filter((r) => !r.mono), fit.filter((r) => r.mono)])
      for (let i = 1; i < part.length; i++) expect(part[i - 1].closest!.deltaE).toBeGreaterThanOrEqual(part[i].closest!.deltaE)
    for (const r of ranked.filter((x) => !x.fits && !x.tooFew)) expect(r.closest!.deltaE).toBeLessThan(10)
    // ColorBrewer Set2 前 3 色加灰：灰和 Set2 的浅色在红弱下撞
    expect(ranked.find((r) => r.palette.id === 'colorbrewer.set2')!.fits).toBe(false)
  })

  it('默认 batlowS：过得了就用它，过不了换排第一的', () => {
    expect(initialScheme([0, 1, 2, 'neutral'])).toBe(DEFAULT_SCHEME)
    const five: (number | 'neutral')[] = [0, 1, 2, 3, 4]
    expect(evaluate(paletteById(DEFAULT_SCHEME)!, five).fits).toBe(false)
    expect(initialScheme(five)).toBe(rankPalettes(five)[0].palette.id)
    expect(initialScheme([0])).toBe(DEFAULT_SCHEME)
  })
})

describe('写入计划', () => {
  it('同一组在每张子图里写同一个颜色，一份计划覆盖所有面板', () => {
    const { panels, manifestOf: m } = twoPanels()
    const r = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(panels, m))
    const pal = paletteById(DEFAULT_SCHEME)!
    const plan = planPalette(r.table, pal, r.groups, panels)
    const colorOf = (pid: string, gid: string) =>
      plan.panels.find((p) => p.panel.id === pid)!.patches.find((x) => x.gid === gid)!.value
    expect(colorOf('A', 'axes_0.lines_0')).toBe(pal.colors[0])
    expect(colorOf('B', 'axes_0.lines_1')).toBe(pal.colors[0])
    expect(colorOf('B', 'axes_0.lines_0')).toBe(pal.colors[1])
    expect(plan.panels.flatMap((p) => p.patches).some((x) => x.gid === 'axes_0.lines_2')).toBe(false)
    expect(plan.owned).toHaveLength(4)
  })

  it('用户手改过的不覆盖；配色自己上次写的照常换', () => {
    const pal = paletteById(DEFAULT_SCHEME)!
    const { panels: p0, manifestOf: m } = twoPanels([{ gid: 'axes_0.lines_0', prop: 'color', value: '#ff0000' }])
    const r = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(p0, m))
    const first = planPalette(r.table, pal, r.groups, p0)
    expect(first.skipped.map((s) => [s.panelId, s.gid])).toEqual([['B', 'axes_0.lines_0']])
    // 把第一次的计划落下去，再换方案
    const applied = p0.map((p) => {
      const pp = first.panels.find((x) => x.panel.id === p.id)
      return pp ? { ...p, overrides: [...p.overrides, ...pp.patches] } : p
    })
    const table = { ...r.table, owned: first.owned }
    const oi = paletteById('okabe-ito')!
    const second = planPalette(setScheme(table, 'okabe-ito'), oi, r.groups, applied)
    expect(second.skipped.map((s) => [s.panelId, s.gid])).toEqual([['B', 'axes_0.lines_0']])
    expect(second.panels.find((x) => x.panel.id === 'A')!.patches.map((x) => x.value)).toEqual([oi.colors[0], oi.colors[1]])
    // 用户在属性页里改了配色写下的那一格：从此归用户
    const edited = applied.map((p) =>
      p.id === 'A' ? { ...p, overrides: [...p.overrides, { gid: 'axes_0.lines_1', prop: 'color', value: '#123456' }] } : p,
    )
    const third = planPalette({ ...table, scheme: 'okabe-ito' }, oi, r.groups, edited)
    expect(third.skipped.map((s) => [s.panelId, s.gid])).toContainEqual(['A', 'axes_0.lines_1'])
    expect(third.owned.some((o) => o.panel === 'A' && o.gid === 'axes_0.lines_1')).toBe(false)
  })

  it('画布样式写下、仍归样式的那一格不算手改，配色照写', () => {
    const pal = paletteById(DEFAULT_SCHEME)!
    const { panels, manifestOf: m } = twoPanels([{ gid: 'axes_0.lines_0', prop: 'color', value: '#ff0000' }])
    const r = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(panels, m))
    const plan = planPalette(r.table, pal, r.groups, panels, (p, gid) => p.id === 'B' && gid === 'axes_0.lines_0')
    expect(plan.skipped).toEqual([])
    expect(plan.panels.find((x) => x.panel.id === 'B')!.patches.find((x) => x.gid === 'axes_0.lines_0')!.value).toBe(pal.colors[1])
  })

  it('柱形系列盖着的某根柱被手改过：整条系列按手改跳过；那根柱是样式写的就照写（Codex #2271）', () => {
    const pal = paletteById(DEFAULT_SCHEME)!
    const ms = manifestOf([series('axes_0.bars_0', 'Control', 'bar_series'), series('axes_0.bars_1', 'Drug A', 'bar_series')])
    const covers = (_p: PanelObject, gid: string, prop: string) =>
      gid === 'axes_0.bars_0' && prop === 'facecolor'
        ? [{ gid: 'axes_0.patches_0', prop: 'facecolor' }, { gid: 'axes_0.patches_1', prop: 'facecolor' }]
        : []
    const p = [panel('A', [{ gid: 'axes_0.patches_1', prop: 'facecolor', value: '#ff00ff' }])]
    const r = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries(p, () => ms))
    const plan = planPalette(r.table, pal, r.groups, p, () => false, covers)
    expect(plan.skipped.map((x) => x.gid)).toEqual(['axes_0.bars_0'])
    expect(plan.panels[0].patches.map((x) => x.gid)).toEqual(['axes_0.bars_1'])
    expect(plan.owned.some((o) => o.gid === 'axes_0.bars_0')).toBe(false)
    // 那根柱的颜色归样式（不是用户手改）：照写
    const yielded = planPalette(r.table, pal, r.groups, p, (_p, gid) => gid === 'axes_0.patches_1', covers)
    expect(yielded.skipped).toEqual([])
    expect(yielded.panels[0].patches.map((x) => x.gid)).toEqual(['axes_0.bars_0', 'axes_0.bars_1'])
  })

  it('色数不够的组不上色，计划里列出来', () => {
    const p = [panel('A')]
    const ms = manifestOf(['a', 'b', 'c', 'd'].map((n, i) => series(`l${i}`, n)))
    const r = reconcile(emptyTable('tol.high-contrast'), collectSeries(p, () => ms))
    const plan = planPalette(r.table, paletteById('tol.high-contrast')!, r.groups, p)
    expect(plan.uncolored).toEqual(['k4'])
    expect(plan.panels[0].patches).toHaveLength(3)
  })
})

describe('目录', () => {
  it('期刊风格色板带 copyleft 标记，其余都是宽松许可', () => {
    const gpl = PALETTES.filter((p) => p.copyleft)
    expect(gpl.map((p) => p.source)).toEqual(gpl.map(() => 'ggsci'))
    expect(PALETTES.filter((p) => !p.copyleft).every((p) => !p.license.startsWith('GPL'))).toBe(true)
    if (process.env.TAVOTTO_NO_COPYLEFT_PALETTES?.trim() === '1') {
      // 排除构建：产物里一个 GPL 方案都没有
      expect(gpl).toEqual([])
      expect(paletteById('ggsci.npg')).toBeNull()
    } else {
      expect(gpl.length).toBe(6)
      expect(paletteById('ggsci.npg')?.styleOf).toBe('Nature Publishing Group')
    }
    expect(paletteById('tol.bright')?.neutral).toBe('#BBBBBB')
  })

  it('构建开关 TAVOTTO_NO_COPYLEFT_PALETTES=1 只在加载那份 GPL 目录时换成空表', () => {
    expect(copyleftExcluded({})).toBe(false)
    expect(copyleftExcluded({ TAVOTTO_NO_COPYLEFT_PALETTES: '1' })).toBe(true)
    expect(copyleftExcluded({ TAVOTTO_NO_COPYLEFT_PALETTES: '0' })).toBe(false)
    expect(isCopyleftCatalog('/repo/src/tavotto/profiles/palettes_copyleft.json?import')).toBe(true)
    expect(isCopyleftCatalog('C:\\repo\\src\\tavotto\\profiles\\palettes_copyleft.json')).toBe(true)
    expect(isCopyleftCatalog('/repo/src/tavotto/profiles/palettes.json')).toBe(false)
    // 开关没开：插件什么都不接管（走正常加载）；开着也不碰别的文件
    expect(noCopyleftPalettes({}).load('/repo/src/tavotto/profiles/palettes_copyleft.json')).toBeNull()
    expect(noCopyleftPalettes({ TAVOTTO_NO_COPYLEFT_PALETTES: '1' }).load('/repo/src/tavotto/profiles/palettes.json')).toBeNull()
    expect(copyleftEmpty.palettes).toEqual([])
    expect(copyleftEmpty.copyleft).toBe(true)
  })

  it('色键表随画布存取；没有它的旧画布逐字不变', () => {
    const base = { schema: 2, name: 'F', page: { w: 180, h: 120 }, objects: [], guides: [] } as unknown as FigureDocument
    const colorKeys = { version: 1 as const, scheme: 'okabe-ito', keys: [{ key: 'k1', slot: 0, identities: ['l1:0123456789abcdef'] }], owned: [] }
    expect(canvasToDoc(docToCanvas({ ...base, colorKeys }, 'c1')).colorKeys).toEqual(colorKeys)
    expect(Object.keys(docToCanvas(base, 'c1'))).not.toContain('colorKeys')
  })

  it('取色面板的 Okabe–Ito 就是目录里那一份', () => {
    expect(OKABE_ITO).toEqual(paletteById('okabe-ito')!.colors.map((c) => c.toLowerCase()))
    expect(OKABE_ITO[7]).toBe('#000000')
  })
})

describe('脚本逐柱分了颜色的柱组（ADR 0210 修订 2026-12-11）', () => {
  const S = 'axes_0.barseries_0'
  const bar = (k: number) => `${S}.bar_${k}`
  /** 一组柱 + 每根柱；`groups` = 引擎给的 `palette_groups` */
  const barChart = (groups: number[] | undefined, label: string | null = null) =>
    manifestOf([
      { ...series(S, label, 'bar_series'), ...(groups ? { palette_groups: groups } : {}) },
      ...[0, 1, 2, 3].map((k) => series(bar(k), null, 'bar')),
    ])
  const pal = PALETTES.find((p) => p.id === DEFAULT_SCHEME)!
  const run = (m: Manifest, p: PanelObject, owned: { panel: string; gid: string; prop: string; value: string }[] = []) => {
    const rec = reconcile({ ...emptyTable(pal.id), owned }, collectSeries([p], () => m))
    return planPalette(rec.table, pal, rec.groups, [p], () => false, () => [0, 1, 2, 3].map((k) => ({ gid: bar(k), prop: 'facecolor' })), rec.unlabeled)
  }
  const ov = (gid: string, value: string) => ({ gid, prop: 'facecolor', value }) as PanelOverride

  it('四种颜色拿到方案的前四个颜色，写在每根柱上；有图例名也一样', () => {
    for (const label of [null, 'Yield']) {
      const plan = run(barChart([0, 1, 2, 3], label), panel('A'))
      expect(plan.panels[0].patches).toEqual([0, 1, 2, 3].map((k) => ov(bar(k), pal.colors[k])))
      expect(plan.panels[0].removals).toEqual([])
    }
  })

  it('强调一根柱的图：同色的柱仍同色；空心柱不上色；整组同色仍按整组写', () => {
    expect(run(barChart([0, 0, 0, 1]), panel('A')).panels[0].patches.map((x) => x.value)).toEqual(
      [0, 0, 0, 1].map((i) => pal.colors[i]),
    )
    expect(run(barChart([-1, 0, 0, 1]), panel('A')).panels[0].patches.map((x) => x.gid)).toEqual([1, 2, 3].map(bar))
    expect(run(barChart(undefined), panel('A')).panels[0].patches).toEqual([ov(S, pal.colors[0])])
  })

  it('配色以前把整组涂成一个颜色的那一格：删掉，改成逐柱', () => {
    const old = { panel: 'A', gid: S, prop: 'facecolor', value: '#123456' }
    const plan = run(barChart([0, 1, 2, 3]), panel('A', [ov(S, '#123456')]), [old])
    expect(plan.panels[0].removals).toEqual([{ gid: S, prop: 'facecolor' }])
    expect(plan.panels[0].patches).toHaveLength(4)
    expect(plan.owned.map((o) => o.gid)).toEqual([0, 1, 2, 3].map(bar))
  })

  it('用户自己给整组上的颜色不动；单根手改过的只跳过那一根', () => {
    const whole = run(barChart([0, 1, 2, 3]), panel('A', [ov(S, '#123456')]))
    expect(whole.panels).toEqual([])
    expect(whole.skipped).not.toHaveLength(0)
    const one = run(barChart([0, 1, 2, 3]), panel('A', [ov(bar(2), '#123456')]))
    expect(one.panels[0].patches.map((x) => x.gid)).toEqual([0, 1, 3].map(bar))
    expect(one.skipped).toHaveLength(1)
  })
})

describe('逐柱分色（2026-12-11）与主体分类（2026-12-10）两套事实同时出现', () => {
  const pal = PALETTES.find((p) => p.id === DEFAULT_SCHEME)!
  const S = 'axes_0.barseries_0'
  const barChart = (): Manifest =>
    manifestOf([
      { ...series(S, null, 'bar_series'), palette_groups: [0, 1, 2] },
      ...[0, 1, 2].map((k) => series(`${S}.bar_${k}`, null, 'bar')),
    ])
  const hueViolin = (): Manifest =>
    manifestOf([body('axes_0.fill_0', '#3274a1'), body('axes_0.fill_1', '#e1812c'), body('axes_0.fill_2', '#3274a1'), decor('axes_0.lines_0')])

  it('同一张图里柱组逐柱、主体按类，互不串槽；分开的两张图结果与单独算时一致', () => {
    const mixed = (): Manifest => {
      const b = barChart()
      const v = hueViolin()
      return { ...b, elements: [...b.elements, ...v.elements.map((e) => ({ ...e, gid: e.gid.replace('axes_0', 'axes_1') }))] } as Manifest
    }
    const run = (m: Manifest, p: PanelObject, covers: { gid: string; prop: string }[]) => {
      const rec = reconcile(emptyTable(pal.id), collectSeries([p], () => m))
      return planPalette(rec.table, pal, rec.groups, [p], () => false, () => covers, rec.unlabeled)
    }
    const bars = [0, 1, 2].map((k) => ({ gid: `${S}.bar_${k}`, prop: 'facecolor' }))
    const all = [...bars, ...['axes_1.fill_0', 'axes_1.fill_1', 'axes_1.fill_2'].map((gid) => ({ gid, prop: 'facecolor' }))]
    const plan = run(mixed(), panel('A'), all).panels[0].patches
    const byGid = Object.fromEntries(plan.map((x) => [x.gid, x.value]))
    // 柱：一种颜色一根；不写整条系列那一格，也没有当作主体
    expect([0, 1, 2].map((k) => byGid[`${S}.bar_${k}`])).toHaveLength(3)
    expect(new Set([0, 1, 2].map((k) => byGid[`${S}.bar_${k}`])).size).toBe(3)
    expect(byGid[S]).toBeUndefined()
    // 主体：原色相同同色，不同类不同色
    expect(byGid['axes_1.fill_0']).toBe(byGid['axes_1.fill_2'])
    expect(byGid['axes_1.fill_0']).not.toBe(byGid['axes_1.fill_1'])
    // 装饰线与主体不同色时不被当系列
    expect(byGid['axes_1.lines_0']).toBeUndefined()
    // 单独算两张图，柱的写入与混合时一致
    const solo = run(barChart(), panel('A'), bars).panels[0].patches
    expect(solo.map((x) => x.value)).toEqual([0, 1, 2].map((k) => byGid[`${S}.bar_${k}`]))
  })
})

describe('主体带 label、图例项另有来源（Codex 评审 #2810）', () => {
  const legend = (gid: string, color: string, source?: string): ManifestElement =>
    ({
      gid,
      role: 'legend_text',
      label: gid,
      bbox: [0, 0, 1, 1],
      draggable: false,
      legend_entry: { index: 0, ...(source ? { source_gid: source } : {}) },
      editable: [
        { prop: 'text', type: 'text', value: 'x' },
        { prop: 'handle_color', type: 'color', value: color },
      ],
    }) as unknown as ManifestElement
  const slots = (m: Manifest) => {
    const rec = reconcile(emptyTable(DEFAULT_SCHEME), collectSeries([panel('A')], () => m))
    return { rec, got: assignUnlabeledSlots(rec.groups, rec.unlabeled).map((u) => [u.series.gid, u.slot]) }
  }

  it('主体设了 label（有 identity）也按原色取槽，图例项照样跟随；不进命名组', () => {
    const labeled = (gid: string, orig: string) => ({ ...body(gid, orig), identity: id('Control') }) as ManifestElement
    const { rec, got } = slots(
      manifestOf([labeled('axes_0.fill_0', '#3274a1'), labeled('axes_0.fill_1', '#e1812c'), legend('axes_0.legend.texts_0', '#3274a1')]),
    )
    expect(rec.groups).toEqual([])
    expect(got).toEqual([
      ['axes_0.fill_0', 0],
      ['axes_0.fill_1', 1],
      ['axes_0.legend.texts_0', 0],
    ])
  })

  it('图例项绑定的是另一条独立系列：不当作主体的跟随者，仍跟那条系列', () => {
    const line = { ...series('axes_0.lines_0', 'Fit'), editable: [{ prop: 'color', type: 'color', value: '#3274a1' }, { prop: 'label', type: 'text', value: 'Fit' }] } as ManifestElement
    const { got } = slots(
      manifestOf([body('axes_0.fill_0', '#3274a1'), body('axes_0.fill_1', '#e1812c'), line, legend('axes_0.legend.texts_0', '#3274a1', 'axes_0.lines_0')]),
    )
    expect(got.map((x) => x[0])).not.toContain('axes_0.legend.texts_0')
  })

  it('图例项没有来源信息时靠颜色兜底，但同色的具名线占用了该颜色就不认作主体的跟随者', () => {
    const line = { ...series('axes_0.lines_0', 'Fit'), editable: [{ prop: 'color', type: 'color', value: '#3274a1' }, { prop: 'label', type: 'text', value: 'Fit' }] } as ManifestElement
    const { got } = slots(
      manifestOf([body('axes_0.fill_0', '#3274a1'), body('axes_0.fill_1', '#e1812c'), line, legend('axes_0.legend.texts_0', '#3274a1'), legend('axes_0.legend.texts_1', '#e1812c')]),
    )
    expect(got.map((x) => x[0])).not.toContain('axes_0.legend.texts_0')
    expect(got.map((x) => x[0])).toContain('axes_0.legend.texts_1')
  })
})
