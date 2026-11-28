/**
 * ADR 0219 第 1 期：「图例与它代表的数据对不上」（`legend-series-mismatch`）的单项修复「让图例跟随曲线」。
 *
 * - 结论在 worker（manifest 只读字段 `relations`），预检只折叠：这里从一份带 `relations` 的 manifest 走真的
 *   `validateCanvas`，拿到的 issue 是 `user_choice`、带一个选项；
 * - **不进「全部修复」**：`batchable()`（批量按钮的唯一判据）不收它，连「含建议」那一档也不收；
 * - 点下去 = 与检查器「恢复跟随图中对象」同一份计划：删掉这一项的 `handle_*`，脚本原样跟随的把 `binding`
 *   override 也删掉（回到「没表态」），脚本原样 custom 的写 `binding = follow_source`；一次 commit、一步撤销；
 * - 另两条（误差线 / 跨子图）「以哪边为准」由作者定，不给修复按钮。
 */
import { beforeEach, describe, expect, it } from 'vitest'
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

const el = (gid: string, role: string, extra: Partial<ManifestElement> = {}): ManifestElement =>
  ({ gid, role, label: gid, draggable: false, bbox: [0.1, 0.1, 0, 0], editable: [], ...extra }) as ManifestElement

function manifest(findings: unknown[]): Manifest {
  return {
    stem: 'Fig1',
    size_mm: [80, 60],
    elements: [
      el('axes_0', 'axes'),
      el('axes_0.lines_1', 'line'),
      el('axes_0.errorbar_0', 'errorbar'),
      el('axes_0.legend', 'legend'),
      el(LEG, 'legend_text', { legend_entry: { index: 1, source_gid: 'axes_0.lines_1', binding_default: 'follow_source' } }),
    ],
    relations: { version: 1, status: 'ok', entities: [], relations: [], findings },
  } as unknown as Manifest
}

const legendFinding = (bindingDefault: string) => ({
  check: 'legend-series-mismatch',
  confidence: 'certain',
  subject: LEG,
  other: 'axes_0.lines_1',
  axes: 'axes_0',
  props: ['color'],
  detail: { binding_default: bindingDefault, values: { color: ['#1b3a6b', '#c0562a'] } },
})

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
  project.canvases[0].objects = [panel(overrides), panel([])].map((p, i) => (i ? { ...p, id: 'b', x: 90 } : p))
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
  ).issues.filter((i) => i.ruleCode.endsWith('-mismatch'))
}

/** 载入时文档会补一条 `figure.frame`（与本修复无关），只看图里元素的 override */
const ovs = () => (s().doc.objects[0] as PanelObject).overrides.filter((o) => o.gid !== 'figure')

describe('图例与曲线对不上：单项修复「让图例跟随曲线」（ADR 0219）', () => {
  beforeEach(async () => {
    await seed([
      { gid: LEG, prop: 'handle_color', value: '#1b3a6b' },
      { gid: LEG, prop: 'binding', value: 'custom' },
      { gid: 'axes_0.lines_1', prop: 'linewidth', value: 2 },
    ])
  })

  it('问题是 user_choice、只有一个选项，按钮直接写动作；不进任何批量集合', () => {
    const [issue] = issuesFor(manifest([legendFinding('follow_source')]))
    expect(issue.ruleCode).toBe('legend-series-mismatch')
    expect(issue.severity).toBe('warn')
    expect(issue.objectRef.gid).toBe(LEG)
    expect(issue.fixKind).toBe('user_choice')
    const opts = fixOptions(issue, PROFILE)
    expect(opts.map((o) => o.choice)).toEqual(['follow_source'])
    expect(singleActionLabelKey(issue.ruleCode)).toBe('legendFollowSource')
    expect(fixLabel(issue)).toBe('让图例跟随曲线')
    const env = { doc: s().doc, assets: {} }
    expect(batchable([issue], s().activeCanvasId, {}, env)).toEqual([])
    expect(batchable([issue], s().activeCanvasId, { includeSuggestions: true }, env)).toEqual([])
    // 没选（菜单式调用）算不出计划：选项是必须的
    expect(planFix(issue, PROFILE, s().doc)).toBeNull()
  })

  it('脚本原样跟随：删 handle_* 与 binding override，回到「没表态」；别的 override 不动；一步撤销', async () => {
    const [issue] = issuesFor(manifest([legendFinding('follow_source')]))
    const res = await applyIssueFix(issue, 'follow_source')
    expect(res.ok).toBe(true)
    expect(ovs()).toEqual([{ gid: 'axes_0.lines_1', prop: 'linewidth', value: 2 }])
    s().undo()
    expect(ovs().filter((o) => o.gid === LEG).map((o) => o.prop)).toEqual(['handle_color', 'binding'])
  })

  it('脚本原样 custom：删 handle_*、写 binding = follow_source', async () => {
    const [issue] = issuesFor(manifest([legendFinding('custom')]))
    await applyIssueFix(issue, 'follow_source')
    expect(ovs().filter((o) => o.gid === LEG)).toEqual([{ gid: LEG, prop: 'binding', value: 'follow_source' }])
  })

  it('误差线 / 跨子图两条不给修复；inferred 的发现不进问题面板', () => {
    const issues = issuesFor(
      manifest([
        {
          check: 'errorbar-color-mismatch',
          confidence: 'certain',
          subject: 'axes_0.errorbar_0',
          other: 'axes_0.lines_1',
          detail: { values: { errorbar: '#ff7f0e', series: '#1f77b4' } },
        },
        { ...legendFinding('custom'), confidence: 'inferred' },
      ]),
    )
    expect(issues.map((i) => [i.ruleCode, i.severity, i.fixKind])).toEqual([
      ['errorbar-color-mismatch', 'suggestion', 'none'],
    ])
  })
})
