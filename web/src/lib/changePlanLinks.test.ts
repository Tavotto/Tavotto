/** 改图联动（ADR 0219 §五）：联动行的勾选键、默认不勾、「是不是默认勾选」。应用算术本身由 golden 对拍（changePlanApply.golden.test.ts）。 */
import { describe, expect, it } from 'vitest'
import type { ChangePlanGroup } from '@/lib/api'
import { applyGroups, checkedKeys, initialUnchecked, isDefaultSelection } from './changePlanApply'

const patch = (gid: string, value: string) => ({ gid, prop: 'color', value })
const groups = [
  {
    key: 'g1',
    changes: [
      { target_gid: 'a', prop: 'color', before: '#1f77b4', after: '#d62728', patch: patch('a', '#d62728') },
      { target_gid: 'leg', prop: 'handle_color', before: '#1f77b4', after: '#d62728', key: 'g1.l1', link: { from: 'a', prop: 'color', via: 'legend' as const, certain: true }, patch: { gid: 'leg', prop: 'handle_color', value: '#d62728' } },
      { target_gid: 'b', prop: 'color', before: '#1f77b4', after: '#d62728', key: 'g1.l2', default_off: true, link: { from: 'a', prop: 'color', via: 'same_name' as const, certain: false }, patch: patch('b', '#d62728') },
    ],
  },
  { key: 'g2', changes: [{ target_gid: 'c', prop: 'color', before: '#000000', after: '#ffffff', patch: patch('c', '#ffffff') }] },
] as unknown as ChangePlanGroup[]

describe('联动行的勾选', () => {
  it('按名字对上的那行初始不勾，其余照旧（没有联动行 = 空对象）', () => {
    expect(initialUnchecked({ groups })).toEqual({ 'g1.l2': true })
    expect(initialUnchecked({ groups: [groups[1]] })).toEqual({})
    expect(initialUnchecked(null)).toEqual({})
  })

  it('初始状态就是默认勾选；勾上同名那行、取消图例那行、取消一组都不再是默认', () => {
    const init = initialUnchecked({ groups })
    expect(isDefaultSelection(groups, init)).toBe(true)
    expect(isDefaultSelection(groups, {})).toBe(false)
    expect(isDefaultSelection(groups, { ...init, 'g1.l1': true })).toBe(false)
    expect(isDefaultSelection(groups, { ...init, g2: true })).toBe(false)
  })

  it('勾选键：组没勾时它的联动行也不算；应用只写勾上的行', () => {
    const init = initialUnchecked({ groups })
    expect(checkedKeys(groups, init)).toEqual(['g1', 'g1.l1', 'g2'])
    expect(checkedKeys(groups, { ...init, g1: true })).toEqual(['g2'])
    const out = applyGroups([], groups, checkedKeys(groups, init)).map((p) => p.gid)
    expect(out).toEqual(['a', 'c', 'leg'])
  })
})

describe('新一版到达时的勾选（seedUnchecked）', () => {
  it('上一版已有的 key 保留用户的选择；新出现的默认不勾的行补成不勾', async () => {
    const { seedUnchecked } = await import('./changePlanApply')
    // 用户勾上了同名那行：新一版里它还在，不被改回不勾
    expect(seedUnchecked({}, { groups }, { groups })).toEqual({})
    // 第一版没有联动行（插件 / 再加一条后才出现）：补成不勾，且不动已有的取消
    expect(seedUnchecked({ g2: true }, { groups: [groups[1]] }, { groups })).toEqual({ g2: true, 'g1.l2': true })
  })
})
