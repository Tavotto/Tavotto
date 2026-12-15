import { describe, expect, it } from 'vitest'
import type { ChangePlanGroup } from '@/lib/api'
import { scriptHandoffPrompt } from './assistantScriptContext'

const g = (key: string, gid: string, prop: string, after: unknown): ChangePlanGroup => ({
  key, label: key, atomic: false, boxes: { after: [] },
  changes: [{ target_gid: gid, prop, before: 1, after, patch: { gid, prop, value: after } }],
})
const plan = { groups: [g('g1', 'ax.line', 'linewidth', 3), g('g2', 'ax.title', 'text', 'Kinetics')] }
const labelOf = (gid: string) => (gid === 'ax.line' ? '曲线 1' : undefined)

describe('scriptHandoffPrompt', () => {
  it('已应用：逐条列出元素显示名 + 属性 + 新值，没有显示名退到 gid，并写明只需做原话里剩下的', () => {
    const out = scriptHandoffPrompt('加粗并改对数坐标', plan, { applied: true, unchecked: {}, labelOf })
    expect(out.startsWith('加粗并改对数坐标\n')).toBe(true)
    expect(out).toContain('已经在图内改好（不必再改）')
    expect(out).toContain('- 曲线 1 · linewidth → 3')
    expect(out).toContain('- ax.title · text → Kinetics')
    expect(out).toContain('只需做：加粗并改对数坐标')
  })

  it('未应用：写明用户还没应用、不要在脚本里重复', () => {
    const out = scriptHandoffPrompt('x', plan, { applied: false, unchecked: {}, labelOf })
    expect(out).toContain('还没应用，不要在脚本里重复它们')
    expect(out).not.toContain('已经在图内改好')
  })

  it('取消勾选的组不列；一处图内修改都没有 = 原话一个字不加', () => {
    expect(scriptHandoffPrompt('x', plan, { applied: true, unchecked: { g1: true }, labelOf })).not.toContain('曲线 1')
    expect(scriptHandoffPrompt('x', plan, { applied: true, unchecked: { g1: true, g2: true }, labelOf })).toBe('x')
    expect(scriptHandoffPrompt('x', { groups: [] }, { applied: false, unchecked: {}, labelOf })).toBe('x')
    expect(scriptHandoffPrompt('x', undefined, { applied: false, unchecked: {}, labelOf })).toBe('x')
  })

  it('同样的输入同样的输出；太多条只列前 20 条并说另有几处', () => {
    const many = { groups: Array.from({ length: 25 }, (_, i) => g(`g${i}`, `e${i}`, 'color', '#000000')) }
    const a = scriptHandoffPrompt('x', many, { applied: true, unchecked: {}, labelOf })
    expect(a).toBe(scriptHandoffPrompt('x', many, { applied: true, unchecked: {}, labelOf }))
    expect(a).toContain('另有 5 处')
    expect(a.split('\n').filter((l) => l.startsWith('- e')).length).toBe(20)
  })

  const cov = (over: object = {}) => ({ comment_id: 'a1', prop: 'fontsize', value: 7, matched: 5, reached: 2, ...over })
  const el = (gid: string, role: string, size: number, extra: object[] = []) => ({ gid, role, label: `文字SECRET-${gid}`, bbox: [0, 0, 0, 0], editable: [{ prop: 'fontsize', value: size }, ...extra] })
  const manifest = {
    elements: [
      el('axes_0.title', 'title', 7), // 已达到
      el('axes_0.xlabel', 'axis_label', 8), // 方案里改了它
      el('axes_1.t', 'text', 5.6),
      el('axes_1.ticks', 'ticks', 8),
      el('axes_2.t', 'text', 5.6),
      el('axes_2.h', 'text', 5.6, [{ prop: 'visible', value: false }]), // 隐藏的不数
      { gid: 'axes_3.colorbar', role: 'colorbar', label: 'c', bbox: [0, 0, 0, 0], editable: [{ prop: 'tick_fontsize', value: 6 }] },
    ],
  } as never
  const withCov = { groups: [g('g1', 'axes_0.xlabel', 'fontsize', 7)], coverage: [cov()] }

  it('批量没改全：告诉脚本 Agent 还差哪些——属性、目标值、还差几处、role 与子图分布，不带图内文字', () => {
    const out = scriptHandoffPrompt('所有字体改 7pt', withCov, { applied: true, unchecked: {}, labelOf, manifest })
    expect(out).toContain('核对：fontsize 目标 7，共 5 处，图内已达到 2 处，还差 3 处没改到。')
    expect(out).toContain('元素类型：text 2、colorbar 1、ticks 1')
    expect(out).toContain('所在子图：axes_1 2、axes_2 1、axes_3 1')
    expect(out).not.toContain('SECRET')
    expect(out).toContain('已达到的不要动')
    expect(out.indexOf('核对：')).toBeGreaterThan(out.indexOf('- axes_0.xlabel · fontsize → 7'))
    expect(out.endsWith('（上面这些图内修改已经覆盖的部分除外）')).toBe(true)
  })

  it('全部达到 / 没有覆盖率 / 取消勾选过组：不加这段；没有 manifest 也给数字行', () => {
    const base = { applied: true, unchecked: {}, labelOf, manifest }
    expect(scriptHandoffPrompt('x', { ...withCov, coverage: [cov({ reached: 5 })] }, base)).not.toContain('核对：')
    expect(scriptHandoffPrompt('x', { groups: withCov.groups }, base)).not.toContain('核对：')
    expect(scriptHandoffPrompt('x', { ...withCov, groups: [...withCov.groups, g('g2', 'e', 'color', '#000000')] }, { ...base, unchecked: { g2: true } })).not.toContain('核对：')
    const bare = scriptHandoffPrompt('x', withCov, { applied: true, unchecked: {}, labelOf })
    expect(bare).toContain('还差 3 处没改到')
    expect(bare).not.toContain('元素类型')
  })
})
