/**
 * 项目默认的文字居中（ADR 0241 §二，分期 3b，维护者 2026-12-16 选乙）：项目字段 `textBoxCentering` 经文档写入口
 * 展开成每张图一条 `figure.text_box_centering`，只跟着「本来就由引擎画」的图走；字段缺失的旧项目一条都不加。
 * 分期 4 起新建项目写 `glyph`（`emptyProject`）；`project()` 不给值时删掉这个字段，模拟读进来的旧项目。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { emptyProject, projectMetaOf, type PanelObject, type PanelOverride, type ProjectDocument } from '@/types/document'
import { applyDerivedUpdate, projectFromState, useDocumentStore } from './documentStore'
import { resetRestoreStateForTests } from './documentRestore'
import { useAssetStore } from './assetStore'
import { isProjectCenteringOverride, PROJECT_CENTERING_OVERRIDE } from '@/lib/textBoxCentering'
import { overrideCounts, userEditCount } from '@/lib/overrideCounts'
import { hasRealEdits } from '@/lib/artifactValidation'

globalThis.fetch = (async () => new Response('{}', { status: 404 })) as typeof fetch

const s = () => useDocumentStore.getState()
const COLOR: PanelOverride = { gid: 'text_1', prop: 'color', value: '#111111' }

function panel(id: string, fileKind: PanelObject['fileKind'], overrides: PanelOverride[] = []): PanelObject {
  return {
    id, type: 'panel', fileId: `${id}.pdf`, fileKind, nativeW: 10, nativeH: 10, x: 0, y: 0, w: 10, h: 10, overrides,
  } as unknown as PanelObject
}

function project(centering?: string): ProjectDocument {
  const { textBoxCentering: _new, ...pd }: ProjectDocument = emptyProject()
  return centering === undefined ? pd : { ...pd, textBoxCentering: centering }
}

const find = (id: string) => s().doc.objects.find((o) => o.id === id) as PanelObject
const stamped = (id: string) => find(id).overrides.filter(isProjectCenteringOverride)

function add(...objs: PanelObject[]) {
  s().commit({ key: 'test' }, (d) => {
    d.objects.push(...objs)
  })
}

function setOverrides(id: string, overrides: PanelOverride[]) {
  s().commit({ key: 'test' }, (d) => {
    ;(d.objects.find((o) => o.id === id) as PanelObject).overrides = overrides
  })
}

beforeEach(async () => {
  localStorage.clear()
  resetRestoreStateForTests()
  await s().switchDocument(project(), 'd_blank')
})

describe('glyph 项目：只跟着本来就由引擎画的图走', () => {
  beforeEach(async () => {
    await s().switchDocument(project('glyph'), 'd_glyph')
  })

  it('脚本现画的 runtime 图带上；没改过的 PDF 原件不带', () => {
    add(panel('rt', 'runtime'), panel('pdf', 'pdf'))
    expect(find('rt').overrides).toEqual([PROJECT_CENTERING_OVERRIDE])
    expect(find('pdf').overrides).toEqual([])
  })

  it('原件第一次改动时一并带上；撤销回原件时一起撤掉，重做再回来', () => {
    add(panel('pdf', 'pdf'))
    setOverrides('pdf', [COLOR])
    expect(find('pdf').overrides).toEqual([COLOR, PROJECT_CENTERING_OVERRIDE])
    s().undo()
    expect(find('pdf').overrides).toEqual([])
    s().redo()
    expect(find('pdf').overrides).toEqual([COLOR, PROJECT_CENTERING_OVERRIDE])
  })

  it('清空修改后原件回到零条（这一条从不成为重画的理由）', () => {
    add(panel('pdf', 'pdf', [COLOR]))
    expect(stamped('pdf')).toHaveLength(1)
    setOverrides('pdf', [])
    expect(find('pdf').overrides).toEqual([])
  })

  it('不重复：已有的那一条不再补；别的 override 顺序不变', () => {
    add(panel('rt', 'runtime', [COLOR, { ...PROJECT_CENTERING_OVERRIDE }]))
    setOverrides('rt', [COLOR, { ...PROJECT_CENTERING_OVERRIDE }, { gid: 'text_2', prop: 'color', value: '#222222' }])
    expect(stamped('rt')).toHaveLength(1)
    expect(find('rt').overrides.map((o) => o.gid)).toEqual(['text_1', 'figure', 'text_2'])
  })

  it('写回过的 PDF 带着与原件一致的基线放上来：仍显示原件，不带；基线之外再改一笔才带（Codex #3022 P2）', () => {
    const before = useAssetStore.getState().byId
    useAssetStore.setState({ byId: { ...before, 'wb.pdf': { baked_overrides: [COLOR], baked_current: true } as never } })
    try {
      add({ ...panel('wb', 'pdf', [COLOR]) })
      expect(find('wb').overrides).toEqual([COLOR])
      const more: PanelOverride = { gid: 'text_2', prop: 'color', value: '#222222' }
      setOverrides('wb', [COLOR, more])
      expect(find('wb').overrides).toEqual([COLOR, more, PROJECT_CENTERING_OVERRIDE])
      setOverrides('wb', [COLOR, PROJECT_CENTERING_OVERRIDE])
      expect(find('wb').overrides).toEqual([COLOR])
    } finally {
      useAssetStore.setState({ byId: before })
    }
  })

  it('计算图表不带', () => {
    add({ ...panel('ch', 'svg', [COLOR]), chart: {} } as unknown as PanelObject)
    expect(stamped('ch')).toHaveLength(0)
  })

  it('派生同步把原件换成 runtime 时补上', () => {
    add(panel('p', 'pdf'))
    const doc = structuredClone(s().doc)
    ;(doc.objects[0] as PanelObject).fileKind = 'runtime'
    applyDerivedUpdate({ doc })
    expect(stamped('p')).toHaveLength(1)
  })

  it('不算用户的修改：计数与零编辑判据都不数它', () => {
    add(panel('rt', 'runtime'))
    const ov = find('rt').overrides
    expect(userEditCount(ov)).toBe(0)
    expect(overrideCounts(ov, 'figure')).toEqual({ element: 0, figure: 0 })
    expect(hasRealEdits(ov)).toBe(false)
  })
})

describe('缺 overrides 数组的面板（极旧 / 手写文档）', () => {
  it('字段缺失时不碰它；glyph 项目里 runtime 图补成一条', async () => {
    const bare = () => ({ ...panel('b', 'runtime'), overrides: undefined }) as unknown as PanelObject
    add(bare())
    expect(find('b').overrides).toBeUndefined()
    await s().switchDocument(project('glyph'), 'd_glyph_bare')
    add(bare(), { ...panel('p', 'pdf'), overrides: undefined } as unknown as PanelObject)
    expect(find('b').overrides).toEqual([PROJECT_CENTERING_OVERRIDE])
    expect(find('p').overrides).toBeUndefined()
  })
})

describe('旧项目（字段缺失）与其它值', () => {
  it('字段缺失：一条都不加', () => {
    add(panel('rt', 'runtime'), panel('pdf', 'pdf', [COLOR]))
    expect(stamped('rt')).toHaveLength(0)
    expect(find('pdf').overrides).toEqual([COLOR])
  })

  it('layout 或不认识的值：一条都不加，值原样带回项目正文', async () => {
    for (const v of ['layout', 'future-mode']) {
      await s().switchDocument(project(v), `d_${v}`)
      add(panel('rt', 'runtime'))
      expect(stamped('rt')).toHaveLength(0)
      expect(projectFromState(s()).textBoxCentering).toBe(v)
    }
  })

  it('字段缺失的项目存出来也没有这个键', () => {
    expect('textBoxCentering' in projectFromState(s())).toBe(false)
    expect('textBoxCentering' in projectMetaOf(project())).toBe(false)
  })

  it('新建项目写 glyph；之后打开旧项目不沿用它（读档整份换掉项目字段）', async () => {
    expect(emptyProject().textBoxCentering).toBe('glyph')
    await s().switchDocument(emptyProject(), 'd_new')
    add(panel('rt', 'runtime'))
    expect(stamped('rt')).toHaveLength(1)
    expect(projectFromState(s()).textBoxCentering).toBe('glyph')
    await s().switchDocument(project(), 'd_old')
    add(panel('rt2', 'runtime'))
    expect(stamped('rt2')).toHaveLength(0)
    expect('textBoxCentering' in projectFromState(s())).toBe(false)
  })
})
