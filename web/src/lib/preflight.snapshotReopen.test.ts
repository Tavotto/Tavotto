/**
 * 1.0.0 真机发现：项目里的脚本图「全部添加到画布」+「一键排版」写了 overrides，退出重开后
 * 渲染态是空的（重开不自动执行脚本，ADR 0013 §6；存档面板也不进 `renderTargets`），
 * 问题栏却冒出每面板一条「修改还没应用」，等多久都不消。
 *
 * 判据的主语：**画布此刻显示的存档图是不是按面板当前整张 overrides 画的**。存档预览端点
 * 要求引用的 patchHash == hash(当前 overrides)，后端验过（`figureSnapshots[key] === true`，键含
 * overrides 内容）就是证明；没验过 / 验败 / overrides 改过（换键）/ figureOrigin 面板，一律照报。
 */
import { describe, expect, it } from 'vitest'
import { buildOriginalSpec } from './preflight'
import { figureSnapshotSourceKey } from './panelSourceEvidence'
import { renderKeyOf, renderRequestIdentity, type PanelRender } from '@/store/renderStore'
import type { PanelObject, PanelOverride } from '@/types/document'

const FILE = 'runtime:fig.py#fig'
const snapshot = { version: 1, sourceId: FILE, patchHash: 'a'.repeat(64), receiptId: 'r1', snapshotId: 's1' }
const overrides = [
  { gid: 'figure', prop: 'size_mm', value: [80, 60] },
  { gid: 'axes_0', prop: 'position', value: [0.1, 0.1, 0.8, 0.8] },
] as unknown as PanelOverride[]
const base = {
  id: 'p1', type: 'panel', fileId: FILE, fileKind: 'runtime', x: 0, y: 0, w: 80, h: 60, nativeW: 80, nativeH: 60,
  overrides, figureSnapshot: snapshot,
} as unknown as PanelObject
const size = { widthMm: 80, heightMm: 60 }
const EMPTY = { byKey: {}, latest: {} }

const evidence = (p: PanelObject, ok: boolean | undefined) => {
  const key = figureSnapshotSourceKey(p)!
  return { originalSources: {}, figureSnapshots: ok === undefined ? {} : { [key]: ok } }
}
const unapplied = (p: PanelObject, ok: boolean | undefined, render: { byKey: Record<string, PanelRender>; latest: Record<string, string> } = EMPTY) =>
  buildOriginalSpec(p, {}, render, size, ['pdf'], null, null, evidence(p, ok)).panels[0]!.unapplied_overrides

describe('重开后存档面板的「未应用」', () => {
  it('渲染态为空 + 存档配对已验证 → 0（存档就是带这些修改画的）', () => {
    expect(unapplied(base, true)).toBe(0)
  })

  it('反例：存档没验过（待定）/ 验败 → 照报条数', () => {
    expect(unapplied(base, undefined)).toBe(overrides.length)
    expect(unapplied(base, false)).toBe(overrides.length)
  })

  it('反例：重开后又改了 overrides——旧证据换键落空，照报', () => {
    const edited = { ...base, overrides: [...overrides, { gid: 'axes_0.title', prop: 'fontsize', value: 9 }] } as unknown as PanelObject
    const stale = { originalSources: {}, figureSnapshots: { [figureSnapshotSourceKey(base)!]: true } }
    const n = buildOriginalSpec(edited, {}, EMPTY, size, ['pdf'], null, null, stale).panels[0]!.unapplied_overrides
    expect(n).toBe(overrides.length + 1)
  })

  it('反例：figureOrigin 面板验的是历史执行输入，不证明当前 overrides → 照报', () => {
    const { figureSnapshot: _drop, ...rest } = base as unknown as Record<string, unknown>
    const origin = { ...rest, figureOrigin: { version: 1, snapshot, patches: [] } } as unknown as PanelObject
    expect(unapplied(origin, true)).toBe(overrides.length)
  })

  it('反例：没有存档引用的 runtime 面板 + 空渲染态 → 照报；有同身份渲染 → 0', () => {
    const { figureSnapshot: _drop, ...rest } = base as unknown as Record<string, unknown>
    const plain = rest as unknown as PanelObject
    expect(unapplied(plain, undefined)).toBe(overrides.length)
    const key = renderKeyOf(plain)
    const lastPatches = renderRequestIdentity(plain.overrides, undefined, undefined, undefined, undefined)
    const render = { byKey: { [key]: { lastPatches, manifest: { stem: 'fig', size_mm: [80, 60], elements: [] } } as unknown as PanelRender }, latest: {} }
    expect(unapplied(plain, undefined, render)).toBe(0)
  })
})
