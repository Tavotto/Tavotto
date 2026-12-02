/**
 * 关系发现只认面板自己那份渲染（ADR 0017 / 0219）：自己那份还没画出来、显示回退借来了别的变体的 manifest 时，
 * `panelSpec` 要标 `manifest_borrowed`——面板没有 override，`unapplied_overrides` 拦不住。
 */
import { describe, expect, it } from 'vitest'
import { buildOriginalSpec } from './preflight'
import { renderKeyOf, renderSourceKey as renderSourceKeyOf, renderRequestIdentity, type PanelRender } from '@/store/renderStore'
import type { PanelObject } from '@/types/document'

const mk = (id: string, overrides: unknown[]) =>
  ({
    id, type: 'panel', fileId: 'a.svg', fileKind: 'svg',
    x: 0, y: 0, w: 100, h: 80, nativeW: 100, nativeH: 80, overrides,
  }) as unknown as PanelObject
const manifest = { stem: 'a', size_mm: [100, 80], elements: [] }
const size = { widthMm: 100, heightMm: 80 }
const ready = (m: unknown, lastPatches: string) =>
  ({ fileId: 'a.svg', manifest: m, rev: 1, status: 'ready', stale: false, lastPatches }) as unknown as PanelRender

describe('panelSpec 的 manifest_borrowed', () => {
  it('自己那份没画出来、latest 指向别的变体有 manifest：标借来，且无 override 时 unapplied 仍为 0', () => {
    const own = mk('p1', [])
    const other = mk('p2', [{ gid: 'axes_0.title', prop: 'fontsize', value: 9 }])
    const otherKey = renderKeyOf(other)
    const render = {
      byKey: { [otherKey]: ready(manifest, renderRequestIdentity(other.overrides)) },
      latest: { [renderSourceKeyOf(own)]: otherKey },
    }
    const p = buildOriginalSpec(own, {}, render, size, ['pdf']).panels[0]!
    expect(p.manifest).toBe(manifest)
    expect(p.unapplied_overrides).toBe(0)
    expect(p.manifest_borrowed).toBe(true)
  })

  it('自己那份就有 manifest：不写这个键', () => {
    const own = mk('p1', [])
    const render = {
      byKey: { [renderKeyOf(own)]: ready(manifest, renderRequestIdentity(own.overrides)) },
      latest: {},
    }
    const p = buildOriginalSpec(own, {}, render, size, ['pdf']).panels[0]!
    expect(p.manifest).toBe(manifest)
    expect('manifest_borrowed' in p).toBe(false)
  })

  it('什么 manifest 都没有：不算借来', () => {
    const p = buildOriginalSpec(mk('p1', []), {}, { byKey: {}, latest: {} }, size, ['pdf']).panels[0]!
    expect(p.manifest).toBeNull()
    expect('manifest_borrowed' in p).toBe(false)
  })
})
