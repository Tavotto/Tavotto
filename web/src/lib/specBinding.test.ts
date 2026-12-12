/**
 * 「这个项目按哪套规范检查」的判据（ADR 0029）。
 *
 * 三条纪律各一组用例：
 *
 * 1. **项目结果稳定**：文档里有快照时它说了算，全局后来改了也不动旧项目；
 * 2. **「有没有新版」的判据是内容不等**，不是版本号——版本号是人写的；
 * 3. **绑的规范不在了 ≠ 这个项目没有规范**：快照还在，界面得说清是哪一种。
 */
import { describe, expect, it } from 'vitest'
import { CHECK_PROFILE_ID, DEFAULT_PROFILE_ID, loadProfile } from './profile'
import {
  bindingFor,
  builtinCatalog,
  builtinEntryById,
  isHiddenBuiltin,
  resolveCheckSpec,
  resolveStyleSpec,
  sameRules,
  type SpecCatalogEntry,
} from './specBinding'

const builtin = () => builtinCatalog().find((e) => e.id === DEFAULT_PROFILE_ID)!

/** 一条内容被改过的"全局现值"（把最小字号放宽到 6pt）。 */
function loosened(base: SpecCatalogEntry, version = '2.0.0'): SpecCatalogEntry {
  return {
    ...base,
    version,
    data: { ...structuredClone(base.data), min_effective_font_size_pt: 6 },
  }
}

describe('快照优先：全局改了不动旧项目', () => {
  it('有快照时用快照，即使全局那份已经换了规则', () => {
    const entry = builtin()
    const binding = bindingFor(entry)
    const got = resolveStyleSpec(binding, [loosened(entry)])
    expect(got.source).toBe('snapshot')
    expect(got.profile.min_effective_font_size_pt).toBe(8)
    expect(got.updateAvailable).toBe(true)
    expect(got.globalVersion).toBe('2.0.0')
    expect(got.snapshotVersion).toBe(entry.version)
  })

  it('明确同步之后才跟上新规则，且是一条新的绑定', () => {
    const entry = builtin()
    const next = loosened(entry)
    const synced = resolveStyleSpec(bindingFor(next), [next])
    expect(synced.profile.min_effective_font_size_pt).toBe(6)
    expect(synced.updateAvailable).toBe(false)
  })

  it('全局没动过就不提示新版（提示疲劳比不提示更糟）', () => {
    const entry = builtin()
    expect(resolveStyleSpec(bindingFor(entry), [entry]).updateAvailable).toBe(false)
  })

  it('用户选了跟随全局时，全局现值说了算', () => {
    const entry = builtin()
    const binding = bindingFor(entry, { follow: true })
    const got = resolveStyleSpec(binding, [loosened(entry)])
    expect(got.source).toBe('global')
    expect(got.profile.min_effective_font_size_pt).toBe(6)
    // 已经跟着走了，就没有"可同步"这回事
    expect(got.updateAvailable).toBe(false)
  })

  it('没选过跟随时字段根本不写进文档（恒为 false 的字段只会让 diff 变脏）', () => {
    expect('follow' in bindingFor(builtin())).toBe(false)
    expect('follow' in bindingFor(builtin(), { follow: false })).toBe(false)
    expect(bindingFor(builtin(), { follow: true }).follow).toBe(true)
  })

  it('换一套规范之后跟随的表态还在（它跟着项目走，不跟着某一套规范走）', () => {
    const a = builtin()
    const b = { ...a, id: 'other-spec', display_name: '别的规范' }
    const before = bindingFor(a, { follow: true })
    const after = bindingFor(b, { follow: before.follow })
    expect(after.follow).toBe(true)
    expect(after.id).toBe('other-spec')
  })
})

describe('老文档与找不到的规范', () => {
  it('没有快照的老文档按全局现值走（"未显式保存的旧默认"迁到新规则）', () => {
    const entry = builtin()
    const got = resolveStyleSpec({ id: entry.id }, [loosened(entry)])
    expect(got.source).toBe('global')
    expect(got.profile.min_effective_font_size_pt).toBe(6)
  })

  it('连 id 都没有时退到内置默认，而不是崩掉', () => {
    const got = resolveStyleSpec(undefined, [])
    expect(got.source).toBe('builtin')
    expect(got.profile.profile_id).toBe(DEFAULT_PROFILE_ID)
    expect(got.globalMissing).toBe(false)
  })

  it('绑的规范被删了：快照仍然管用，但如实报 globalMissing', () => {
    const got = resolveStyleSpec(bindingFor(builtin()), [])
    expect(got.source).toBe('snapshot')
    expect(got.globalMissing).toBe(true)
    // 全局都没了就没有"新版"可言——那时该说的是另一句话
    expect(got.updateAvailable).toBe(false)
    expect(got.globalVersion).toBeNull()
  })

  it('id 认不出且没有快照：退默认规范并报 globalMissing', () => {
    const got = resolveStyleSpec({ id: '早就删了' }, [])
    expect(got.source).toBe('builtin')
    expect(got.globalMissing).toBe(true)
    expect(got.profile.profile_id).toBe(DEFAULT_PROFILE_ID)
  })
})

describe('期刊覆盖', () => {
  it('覆盖照样合并进快照，且只覆盖点名的键', () => {
    const entry = builtin()
    const binding = bindingFor(entry, { journal: { widths_mm: { double: 178 } } })
    const got = resolveStyleSpec(binding, [entry])
    expect(got.profile.widths_mm.double).toBe(178)
    expect(got.profile.widths_mm.single).toBe(80)
    expect(got.profile.min_effective_font_size_pt).toBe(8)
  })

  it('覆盖不算"全局改了"：判据比的是规范本身，不是合并结果', () => {
    const entry = builtin()
    const binding = bindingFor(entry, { journal: { widths_mm: { double: 178 } } })
    expect(resolveStyleSpec(binding, [entry]).updateAvailable).toBe(false)
  })
})

describe('隐藏的内置底（journal-base-v1，listed:false）', () => {
  const BASE = 'journal-base-v1'

  it('不进内置清单（与后端 list_profiles / builtins 同判据），但认得出是隐藏内置底', () => {
    expect(builtinCatalog().map((e) => e.id)).not.toContain(BASE)
    expect(isHiddenBuiltin(BASE)).toBe(true)
    expect(isHiddenBuiltin(DEFAULT_PROFILE_ID)).toBe(false)
    expect(isHiddenBuiltin('早就删了')).toBe(false)
    expect(isHiddenBuiltin(undefined)).toBe(false)
  })

  it('绑到它不报 globalMissing（后端清单里本来就没有它）', () => {
    const base = loadProfile(BASE)
    const journal = { widths_mm: { double: 170 } }
    // 带快照、不跟随
    const snap = resolveStyleSpec(
      { id: BASE, journal, snapshot: structuredClone(base) as unknown as Record<string, unknown>, snapshotVersion: base.version },
      builtinCatalog(),
    )
    expect(snap.globalMissing).toBe(false)
    expect(snap.updateAvailable).toBe(false)
    expect(snap.profile.widths_mm.double).toBe(170)
    expect(snap.profile.widths_mm.single).toBeNull()
    // 只有 id（没有快照）：按底解析，仍然不是"被删了"
    const bare = resolveStyleSpec({ id: BASE, journal }, builtinCatalog())
    expect(bare.globalMissing).toBe(false)
    expect(bare.source).toBe('global')
    expect(bare.profile.profile_id).toBe(BASE)
  })

  it('真被删的 id 仍然报 globalMissing（判据没放宽）', () => {
    expect(resolveStyleSpec({ id: '早就删了' }, builtinCatalog()).globalMissing).toBe(true)
  })
})

describe('内容判据本身', () => {
  it('键序不同不算不同', () => {
    expect(sameRules({ a: 1, b: { c: 2, d: 3 } }, { b: { d: 3, c: 2 }, a: 1 })).toBe(true)
  })

  it('值差一点点就算不同', () => {
    expect(sameRules({ a: 8 }, { a: 8.5 })).toBe(false)
  })

  it('版本号一样但规则改了 —— 仍然报有新版', () => {
    const entry = builtin()
    const sneaky = loosened(entry, entry.version) // 版本号原封不动
    const got = resolveStyleSpec(bindingFor(entry), [sneaky])
    expect(got.updateAvailable).toBe(true)
  })

  it('版本号变了但规则一个字没改 —— 不打扰用户', () => {
    const entry = builtin()
    const renumbered = { ...entry, version: '9.9.9' }
    expect(resolveStyleSpec(bindingFor(entry), [renumbered]).updateAvailable).toBe(false)
  })
})

describe('快照的内容', () => {
  it('存的是规则全文，不是一个 id', () => {
    const snap = bindingFor(builtin()).snapshot!
    expect(snap.min_effective_font_size_pt).toBe(8)
    expect(snap.severity).toBeTruthy()
  })

  it('快照与内置那份逐条相同（不是"差不多"）', () => {
    expect(sameRules(bindingFor(builtin()).snapshot, loadProfile(DEFAULT_PROFILE_ID))).toBe(true)
  })
})

/**
 * 检查依据与样式默认分开（ADR 0029 / 0030 修订 2026-12-10）：同一套解析规则，只有「没绑规范」时的回退不同。
 * 同源对：后端 `profilestore.resolve_spec(None)` ↔ `resolveCheckSpec(undefined, …)`（`tests/test_profile_store.py`）。
 */
describe('检查依据 resolveCheckSpec 与样式默认 resolveStyleSpec', () => {
  it('回退常量：样式默认仍是课题组规范，检查依据是通用可读性', () => {
    expect(DEFAULT_PROFILE_ID).toBe('lab-publication-v1')
    expect(CHECK_PROFILE_ID).toBe('readability-v1')
  })

  it('没绑规范：检查走 readability-v1，样式仍走 lab-publication-v1', () => {
    const check = resolveCheckSpec(undefined, builtinCatalog())
    const style = resolveStyleSpec(undefined, builtinCatalog())
    expect(check.profile.profile_id).toBe('readability-v1')
    expect(check.profileId).toBe('readability-v1')
    expect(check.source).toBe('builtin')
    expect(style.profile.profile_id).toBe(DEFAULT_PROFILE_ID)
    // 没有 id 的残缺绑定（只剩期刊覆盖）同样走回退
    expect(resolveCheckSpec({ id: '' }, []).profile.profile_id).toBe('readability-v1')
  })

  it('绑了规范：两条路结论逐字相同（已绑 lab-publication-v1 的画布行为不变）', () => {
    const entry = builtin()
    const binding = bindingFor(entry)
    expect(resolveCheckSpec(binding, [entry]).profile).toEqual(resolveStyleSpec(binding, [entry]).profile)
    expect(resolveCheckSpec(binding, [entry]).profile.profile_id).toBe('lab-publication-v1')
    expect(resolveCheckSpec(binding, [entry]).profile.min_effective_font_size_pt).toBe(8)
  })

  it('绑的 id 认不出且没有快照：检查退回 readability-v1 并报 globalMissing', () => {
    const got = resolveCheckSpec({ id: '早就删了' }, [])
    expect(got.profile.profile_id).toBe('readability-v1')
    expect(got.globalMissing).toBe(true)
  })

  it('期刊绑定（中性底 + 覆盖）不受回退影响：覆盖叠在 journal-base-v1 上', () => {
    const base = builtinEntryById('journal-base-v1')!
    const binding = bindingFor(base, { journal: { min_effective_font_size_pt: 7 } })
    const got = resolveCheckSpec(binding, builtinCatalog())
    expect(got.profile.profile_id).toBe('journal-base-v1')
    expect(got.profile.min_effective_font_size_pt).toBe(7)
  })

  it('readability-v1 在内置清单里列出（名字「通用可读性」由 i18n 给），字号下限 6 pt、缺字形 error', () => {
    const entry = builtinCatalog().find((e) => e.id === 'readability-v1')!
    expect(entry).toBeTruthy()
    const p = loadProfile('readability-v1')
    expect(p.min_effective_font_size_pt).toBe(6)
    expect(p.absolute_min_font_size_pt).toBe(6)
    expect(p.min_raster_dpi).toBe(300)
    expect(p.severity['glyph-missing']).toBe('error')
    expect(p.severity['element-outside-figure']).toBe('error')
    expect(p.severity['page-width']).toBe('suggestion')
    expect(p.source).toContain('6 pt')
  })
})
