/**
 * ADR 0219 §四：「图例与曲线对不上」（`legend-style-mismatch`，worker 确证来源的发现）的单项修复「让图例跟随曲线」。
 *
 * - 事实在 worker（图例项元素上的 `legend_style_mismatch` + 确证来源 `legend_style_source`），预检只折叠；
 * - **只在目标校验通过时才有按钮**：写入后图例项跟随的曲线（0034 的 `legend_entry.source_gid`，可能是猜的）
 *   必须就是这次核实的 `legend_style_source`；不一致 / 没有绑定字段 → 问题照列、不给修复；
 * - **不进「全部修复」**：`batchable()`（批量按钮的唯一判据）不收它，连「含建议」那一档也不收；
 * - 点下去 = 与检查器「恢复跟随图中对象」同一份计划：删掉这一项的 `handle_*`，脚本原样跟随的把 `binding`
 *   override 也删掉（回到「没表态」），脚本原样 custom 的写 `binding = follow_source`；一次 commit、一步撤销。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import real from '../../../tests/golden/legend_style_mismatch_real.json'
import type { Manifest, ManifestElement } from '@/lib/api'
import { fixOptions, planFix, singleActionLabelKey } from '@/lib/issueFix'
import { loadProfile } from '@/lib/profile'
import { renderKeyOf } from '@/store/renderStore'
import { validateCanvas, type ValidationIssue } from '@/lib/validation'
import { fixLabel } from '@/lib/validationText'
import { emptyProject, type PanelObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { applyIssueFix, batchable } from './issueFixActions'

const s = () => useDocumentStore.getState()
const PROFILE = loadProfile('lab-publication-v1')
const LEG = 'axes_0.legend.texts_1'
const SRC = 'axes_0.lines_1'

const el = (gid: string, role: string, extra: Partial<ManifestElement> = {}): ManifestElement =>
  ({ gid, role, label: gid, draggable: false, bbox: [0.1, 0.1, 0, 0], editable: [], ...extra }) as ManifestElement

const BINDING = { prop: 'binding', type: 'enum', value: 'custom', options: ['follow_source', 'custom'], group: '图例项' }

/** 一份带「图例项与曲线颜色不一致」事实的 manifest；各参数用来造出目标校验不通过的变体 */
function manifest(
  opts: {
    bindingDefault?: 'follow_source' | 'custom'
    entrySource?: string
    verifiedSource?: string
    withBinding?: boolean
  } = {},
): Manifest {
  const { bindingDefault = 'follow_source', entrySource = SRC, verifiedSource = SRC, withBinding = true } = opts
  return {
    stem: 'Fig1',
    size_mm: [80, 60],
    elements: [
      el('axes_0', 'axes'),
      el(SRC, 'line'),
      el('axes_0.lines_2', 'line'),
      el('axes_0.legend', 'legend'),
      el(LEG, 'legend_text', {
        editable: withBinding ? [BINDING as never] : [],
        legend_entry: { index: 1, source_gid: entrySource, binding_default: bindingDefault },
        legend_style_source: verifiedSource,
        legend_style_mismatch: [{ prop: 'color', legend: '#1b3a6b', source: '#c0562a' }],
      } as never),
    ],
  } as unknown as Manifest
}

const panel = (overrides: PanelObject['overrides']): PanelObject => ({
  id: 'a',
  type: 'panel',
  fileId: 'Fig1',
  fileKind: 'pdf',
  script: 'fig1.py',
  name: 'Fig1',
  nativeW: 80,
  nativeH: 60,
  x: 0,
  y: 0,
  w: 80,
  h: 60,
  overrides,
})

async function seed(overrides: PanelObject['overrides']) {
  const project = emptyProject()
  project.canvases[0].objects = [panel(overrides)]
  await s().switchDocument(project, `d_${Math.random().toString(36).slice(2)}`)
}

function issuesFor(m: Manifest): ValidationIssue[] {
  const doc = s().doc
  const p = doc.objects[0] as PanelObject
  const render = {
    byKey: {
      [renderKeyOf(p)]: {
        status: 'ready',
        manifest: m,
        svg: null,
        lastPatches: JSON.stringify(p.overrides),
        stale: false,
      },
    },
    latest: {},
  } as never
  return validateCanvas(
    { canvasId: s().activeCanvasId, canvasName: 'c', doc, profile: PROFILE },
    s().documentId,
    { Fig1: { id: 'Fig1' } } as never,
    render,
  ).issues.filter((i) => i.ruleCode === 'legend-style-mismatch')
}

/** 载入时文档会补一条 `figure.frame`（与本修复无关），只看图里元素的 override */
const ovs = () => (s().doc.objects[0] as PanelObject).overrides.filter((o) => o.gid !== 'figure')

describe('图例与曲线对不上：单项修复「让图例跟随曲线」（ADR 0219 §四）', () => {
  beforeEach(async () => {
    await seed([
      { gid: LEG, prop: 'handle_color', value: '#1b3a6b' },
      { gid: LEG, prop: 'binding', value: 'custom' },
      { gid: SRC, prop: 'linewidth', value: 2 },
    ])
  })

  it('目标一致：问题是 user_choice、只有一个选项，按钮直接写动作；不进任何批量集合', () => {
    const [issue] = issuesFor(manifest())
    expect(issue.ruleCode).toBe('legend-style-mismatch')
    expect(issue.objectRef.gid).toBe(LEG)
    expect(issue.fixKind).toBe('user_choice')
    expect(fixOptions(issue, PROFILE).map((o) => o.choice)).toEqual(['follow_source'])
    expect(singleActionLabelKey(issue.ruleCode)).toBe('legendFollowSource')
    expect(fixLabel(issue)).toBe('让图例跟随曲线')
    const env = { doc: s().doc, assets: {} }
    expect(batchable([issue], s().activeCanvasId, {}, env)).toEqual([])
    expect(batchable([issue], s().activeCanvasId, { includeSuggestions: true }, env)).toEqual([])
    // 没选（菜单式调用）算不出计划：选项是必须的
    expect(planFix(issue, PROFILE, s().doc)).toBeNull()
  })

  it('写入后会跟随别的曲线（确证来源 ≠ 0034 的绑定）：问题照列、不出按钮', () => {
    const [issue] = issuesFor(manifest({ entrySource: 'axes_0.lines_2' }))
    expect(issue.ruleCode).toBe('legend-style-mismatch')
    expect(issue.fixKind).toBe('none')
    expect(fixOptions(issue, PROFILE)).toEqual([])
    expect(planFix(issue, PROFILE, s().doc, 'follow_source')).toBeNull()
  })

  it('借来的 manifest（面板自己这一版还没画出来，显示回退借的别的变体）：问题照列、不出按钮', () => {
    const m = manifest()
    const doc = s().doc
    const p = doc.objects[0] as PanelObject
    // 自己那条渲染记录没有对上文档此刻的 override（lastPatches 不同）→ 不是这张面板自己那份
    const render = {
      byKey: { [renderKeyOf(p)]: { status: 'ready', manifest: m, svg: null, lastPatches: '[]', stale: false } },
      latest: {},
    } as never
    const out = validateCanvas(
      { canvasId: s().activeCanvasId, canvasName: 'c', doc, profile: PROFILE },
      s().documentId,
      { Fig1: { id: 'Fig1' } } as never,
      render,
    ).issues.filter((i) => i.ruleCode === 'legend-style-mismatch')
    expect(out.length).toBe(1)
    expect(out[0].fixKind).toBe('none')
    expect(fixOptions(out[0], PROFILE)).toEqual([])
  })

  it('这一项没有 binding 字段（没有源、编辑不了）：不出按钮', () => {
    const [issue] = issuesFor(manifest({ withBinding: false }))
    expect(issue.fixKind).toBe('none')
  })

  it('真 worker 快照里每条确证来源的发现：绑定与确证一致才有按钮（binding 字段补上，真快照只留了 text / visible）', () => {
    const elements = (real as unknown as { elements: ManifestElement[] }).elements.map((e) =>
      e.legend_entry?.source_gid ? { ...e, editable: [...e.editable, BINDING as never] } : e,
    )
    const m = { stem: 'Cases', size_mm: [80, 60], elements } as unknown as Manifest
    const issues = issuesFor(m)
    expect(issues.length).toBeGreaterThan(0)
    for (const i of issues) {
      const e = elements.find((x) => x.gid === i.objectRef.gid)!
      const same = e.legend_entry?.source_gid === e.legend_style_source
      expect(i.fixKind).toBe(same ? 'user_choice' : 'none')
    }
  })

  it('脚本原样跟随：删 handle_* 与 binding override，回到「没表态」；别的 override 不动；一步撤销', async () => {
    const [issue] = issuesFor(manifest({ bindingDefault: 'follow_source' }))
    const res = await applyIssueFix(issue, 'follow_source')
    expect(res.ok).toBe(true)
    expect(ovs()).toEqual([{ gid: SRC, prop: 'linewidth', value: 2 }])
    s().undo()
    expect(ovs().filter((o) => o.gid === LEG).map((o) => o.prop)).toEqual(['handle_color', 'binding'])
  })

  it('脚本原样 custom：删 handle_*、写 binding = follow_source（一步撤销回原状）', async () => {
    const [issue] = issuesFor(manifest({ bindingDefault: 'custom' }))
    const before = JSON.stringify(ovs())
    const res = await applyIssueFix(issue, 'follow_source')
    expect(res.ok).toBe(true)
    const mine = ovs().filter((o) => o.gid === LEG)
    expect(mine).toEqual([{ gid: LEG, prop: 'binding', value: 'follow_source' }])
    expect(mine.some((o) => o.prop.startsWith('handle_'))).toBe(false)
    s().undo()
    expect(JSON.stringify(ovs())).toBe(before)
  })
})
