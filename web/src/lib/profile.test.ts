/**
 * 出版规范 profile 的加载与合并。
 *
 * 规则本身来自 `src/tavotto/profiles/publication.json`（`@profiles` 别名），
 * 与 Python 的 `engine/profiles.py` 是**同一个文件**。这里盯的是取用侧：
 * 旧文档没有 profile 字段、存了一个已经删掉的 id、期刊覆盖的合并语义。
 */
import { describe, expect, it } from 'vitest'
import displayVectors from '../../../tests/golden/profile_display_vectors.json'
import {
  columnOf,
  CHECK_PROFILE_ID,
  DEFAULT_PROFILE_ID,
  hasProfile,
  listProfiles,
  loadProfile,
  profileStamp,
  RASTER_DPI_KIND_KEYS,
  severityOf,
  UNREGISTERED_SEVERITY,
  validateSpecShape,
} from './profile'
import { readExportDefaults, writeExportDefaults } from './exportDefaults'
import { migrateToProject, type FigureDocument } from '@/types/document'

describe('规范文件', () => {
  it('默认 profile 就是课题组那套，硬数字与 Python 侧同源', () => {
    expect(DEFAULT_PROFILE_ID).toBe('lab-publication-v1')
    const p = loadProfile()
    expect(p.widths_mm.single).toBe(80)
    expect(p.widths_mm.double).toBe(150)
    expect(p.default_font_size_pt).toBe(9)
    // 最小字号只有一个数（ADR 0029）：8.5 那条比它守护的规范更严，删掉了
    expect(p.min_effective_font_size_pt).toBe(8)
    expect(p.absolute_min_font_size_pt).toBe(8)
    expect(p.legend_policy.min_font_size_pt).toBe(8)
    expect(p.min_raster_dpi).toBe(300)
    expect(p.line_widths_pt).toEqual([0.5, 0.75, 1.0, 1.5])
    expect(p.axis_policy.tick_direction).toBe('in')
    expect(p.legend_policy.frame).toBe(false)
    expect(p.font_family.latin).toBe('Times New Roman')
    expect(p.preferred_formats.vector).toEqual(['pdf', 'svg'])
    // 绝不默认替用户的图重新配色
    expect(p.palette_policy.auto_recolor).toBe(false)
  })

  it('下拉列表把默认 profile 排在最前', () => {
    expect(listProfiles()[0].profile_id).toBe(DEFAULT_PROFILE_ID)
    expect(listProfiles().length).toBeGreaterThan(1)
  })
})

describe('journal 覆盖', () => {
  it('只覆盖点名的键，其余继承，且不换身份', () => {
    const p = loadProfile('lab-publication-v1', { widths_mm: { double: 178 } })
    expect(p.widths_mm.double).toBe(178)
    expect(p.widths_mm.single).toBe(80)
    expect(p.profile_id).toBe('lab-publication-v1')
    expect(p.derived_from).toBe('lab-publication-v1')
    expect(profileStamp(p).journal).toEqual({ widths_mm: { double: 178 } })
  })

  it('覆盖后 178mm 算双栏了', () => {
    expect(columnOf(loadProfile(), 178)).toBeNull()
    expect(columnOf(loadProfile('lab-publication-v1', { widths_mm: { double: 178 } }), 178)).toBe(
      'double',
    )
  })

  it('不改原始 profile（同一份文档被多个组件读）', () => {
    loadProfile('lab-publication-v1', { widths_mm: { double: 178 } })
    expect(loadProfile().widths_mm.double).toBe(150)
  })
})

describe('旧文档兼容', () => {
  it('schema 2 的旧文档没有 profile 字段——迁移不发明一个，取用侧退默认', () => {
    const legacy: FigureDocument = {
      schema: 2,
      name: 'old',
      page: { w: 150, h: 100 },
      objects: [],
      guides: [],
    }
    const project = migrateToProject(legacy)!
    expect(project.canvases[0].profile).toBeUndefined()
    // 取用时退到默认 profile，而不是崩掉
    expect(loadProfile(project.canvases[0].profile?.id).profile_id).toBe(DEFAULT_PROFILE_ID)
  })

  it('存着一个已经删掉的 profile id 时退回默认（取用退样式默认，导出对话框的初值退检查依据），而不是让对话框卡死', () => {
    expect(hasProfile('journal-that-was-removed')).toBe(false)
    expect(loadProfile('journal-that-was-removed').profile_id).toBe(DEFAULT_PROFILE_ID)
    writeExportDefaults({ profileId: 'journal-that-was-removed' })
    expect(readExportDefaults().profileId).toBe(CHECK_PROFILE_ID)
  })

  it('文档带 profile 时，schema 3 迁移原样带过去', () => {
    const doc: FigureDocument = {
      schema: 2,
      name: 'x',
      page: { w: 80, h: 60 },
      objects: [],
      guides: [],
      profile: { id: 'free-form-v1' },
    }
    const project = migrateToProject(doc)!
    expect(project.canvases[0].profile).toEqual({ id: 'free-form-v1' })
  })
})

describe('等级', () => {
  it('没登记的检查项按 warn 兜底，绝不静默降成 suggestion', () => {
    const p = loadProfile()
    expect(severityOf(p, 'brand-new-check-nobody-registered')).toBe('warn')
    expect(severityOf(p, 'font-too-small')).toBe('error')
    expect(severityOf(p, 'raster-text-not-verifiable')).toBe('not_verifiable')
  })

  it('旧快照里没登记的 raster-dpi-kind-hint 仍是建议；显式登记的照用（Codex #2461）', () => {
    const p = loadProfile()
    const { 'raster-dpi-kind-hint': _drop, ...rest } = p.severity ?? {}
    const old = { ...p, severity: rest }
    expect(severityOf(old, 'raster-dpi-kind-hint')).toBe('suggestion')
    expect(severityOf({ ...old, severity: { ...rest, 'raster-dpi-kind-hint': 'warn' } }, 'raster-dpi-kind-hint')).toBe('warn')
    expect(UNREGISTERED_SEVERITY).toEqual({
      'raster-dpi-kind-hint': 'suggestion',
      'axis-label-missing': 'suggestion',
      'font-family-serif': 'suggestion',
      'canvas-text-not-verifiable': 'not_verifiable',
      'figure-font-inconsistent': 'suggestion',
      'page-height': 'suggestion',
      'page-width-min': 'suggestion',
      'panel-label-style': 'suggestion',
    })
    // 「坐标轴缺标题」旧快照里没登记：也是建议，不按 warn 兜底（#2861）
    expect(severityOf({ ...p, severity: {} }, 'axis-label-missing')).toBe('suggestion')
  })

  it('free-form 把版式类降级，技术性检查照旧', () => {
    const p = loadProfile('free-form-v1')
    expect(severityOf(p, 'page-width')).toBe('suggestion')
    expect(severityOf(p, 'missing-asset')).toBe('warn') // 没登记 → 兜底
    expect(severityOf(p, 'font-too-small')).toBe('warn')
  })
})


it('new stamps neutralize only the exact old journal base label without changing snapshots', () => {
  for (const { id, label, expected } of displayVectors) {
    const p = { ...loadProfile(), profile_id: id, label }
    const saved = structuredClone(p)
    expect(profileStamp(p).label).toBe(expected)
    expect(p).toEqual(saved)
  }
})

describe('按图类的分辨率下限（ADR 0227）：可选数字键，同源对 profiles.py', () => {
  it('journal-base-v1 带三个键，值是 0（= 没规定）；别的规范不带', () => {
    const base = loadProfile('journal-base-v1') as unknown as Record<string, unknown>
    for (const k of RASTER_DPI_KIND_KEYS) expect(base[k]).toBe(0)
    const lab = loadProfile('lab-publication-v1') as unknown as Record<string, unknown>
    for (const k of RASTER_DPI_KIND_KEYS) expect(k in lab).toBe(false)
  })

  it('缺席 / null / 数字都过形状检查；字符串、布尔不过', () => {
    const base = loadProfile('lab-publication-v1')
    for (const k of RASTER_DPI_KIND_KEYS) {
      expect(validateSpecShape({ ...base })).toBeNull()
      expect(validateSpecShape({ ...base, [k]: null })).toBeNull()
      expect(validateSpecShape({ ...base, [k]: 600 })).toBeNull()
      expect(validateSpecShape({ ...base, [k]: '600' })).toContain(k)
      expect(validateSpecShape({ ...base, [k]: true })).toContain(k)
    }
  })

  it('新检查项在三套规范里都登记成 suggestion（旧存档没有它时才会落到默认 warn）', () => {
    for (const id of ['lab-publication-v1', 'free-form-v1', 'journal-base-v1']) {
      expect(severityOf(loadProfile(id), 'raster-dpi-kind-hint')).toBe('suggestion')
    }
  })
})
