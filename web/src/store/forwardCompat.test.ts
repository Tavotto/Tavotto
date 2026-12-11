/**
 * 前向兼容（ADR-XXXX）：旧版打开新版文件，不认识的键经 加载 → 迁移 → 编辑 → 切换画布 → 撤销重做 → 保存（自动保存 PUT 的字节 /
 * 本机槽位）→ 重开 往返不丢；`requires` 含不认识的项 = 不打开、零写盘。断言落在**持久化边界**（PUT 的请求体、localStorage 槽位），
 * 不只看内存里的 `buildProject()`。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { emptyProject, futureSchemaOf, migrateToProject, type ProjectDocument } from '@/types/document'
import { normalizeLayout } from '@/lib/migrate'
import { useDocumentStore, saveNow, flushAutosave } from './documentStore'
import { resetRestoreStateForTests } from './documentRestore'

const F = { z: 'future' }
const calls: { method: string; url: string }[] = []
const disk = new Map<string, string>()
globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
  const m = String(url).match(/\/api\/autosave\/([^/?]+)/)
  calls.push({ method: init?.method ?? 'GET', url: String(url) })
  if (m && init?.method === 'PUT') {
    disk.set(decodeURIComponent(m[1]), String(init.body))
    return new Response(JSON.stringify({ ok: true, saved_at: 1, revision: `r${disk.get(decodeURIComponent(m[1]))!.length}` }), { status: 200 })
  }
  return new Response('{}', { status: 404 })
}) as typeof fetch

/** 顶层、project、两张画布、对象、页面、布局组、参考线……每一层都带一个「未来字段」 */
function futureDoc(): ProjectDocument {
  const pd = emptyProject() as ProjectDocument & Record<string, unknown>
  pd.zTop = { ...F }
  ;(pd.project as Record<string, unknown>).zProject = { ...F }
  const a = pd.canvases[0] as unknown as Record<string, unknown>
  a.zCanvasA = { ...F }
  ;(a.page as Record<string, unknown>).zPage = 1
  a.objects = [
    { id: 'o1', type: 'text', text: 'x', sizePt: 9, bold: false, color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8, zObj: { ...F } },
    {
      id: 'p1', type: 'panel', fileId: 'f.pdf', fileKind: 'pdf', nativeW: 10, nativeH: 10, x: 0, y: 20, w: 10, h: 10,
      overrides: [{ gid: 'g', prop: 'color', value: '#111', zOv: 1 }], zPanel: 1,
    },
  ]
  a.guides = [{ id: 'gd', axis: 'x', pos: 5, zGuide: 1 }]
  a.layoutGroups = [{ id: 'lg', kind: 'row', order: ['o1'], gap: 2, align: 'start', zGroup: 1 }]
  pd.canvases.push({
    id: 'c_b', name: 'B', page: { w: 100, h: 80 }, objects: [], guides: [], zCanvasB: { ...F },
  } as unknown as ProjectDocument['canvases'][number])
  return pd
}

const s = () => useDocumentStore.getState()
const persisted = (id: string): Record<string, any> => JSON.parse(disk.get(id)!)

beforeEach(async () => {
  localStorage.clear()
  disk.clear()
  calls.length = 0
  resetRestoreStateForTests()
  await s().switchDocument(emptyProject(), 'd_blank')
})

function expectAllKeys(pd: Record<string, any>) {
  expect(pd.zTop).toEqual(F)
  expect(pd.project.zProject).toEqual(F)
  const a = pd.canvases.find((c: any) => c.id === pd.canvases[0].id)
  expect(a.zCanvasA).toEqual(F)
  expect(a.page.zPage).toBe(1)
  expect(a.objects[0].zObj).toEqual(F)
  expect(a.objects[1].zPanel).toBe(1)
  expect(a.objects[1].overrides[0].zOv).toBe(1)
  expect(a.guides[0].zGuide).toBe(1)
  expect(a.layoutGroups[0].zGroup).toBe(1)
  expect(pd.canvases.find((c: any) => c.id === 'c_b').zCanvasB).toEqual(F)
}

describe('不认识的键往返不丢', () => {
  it('编辑一笔并冲刷后，自动保存的请求体里每一层都在，重开后仍在', async () => {
    await s().switchDocument(futureDoc(), 'd_fut')
    s().commit({ key: 'x', ns: 'workspace' } as never, (d) => {
      d.name = '改名'
    })
    await saveNow()
    expectAllKeys(persisted('d_fut'))
    // 重开：把落盘的字节原样当文件读回，再装进另一个排版——每一层仍在
    await s().switchDocument(JSON.parse(disk.get('d_fut')!), 'd_reopen')
    expectAllKeys(s().buildProject() as unknown as Record<string, any>)
  })

  it('切换画布、撤销、重做之后仍在；未知键不压已知字段', async () => {
    await s().switchDocument(futureDoc(), 'd_fut')
    const first = s().activeCanvasId
    s().commit({ key: 'x', ns: 'workspace' } as never, (d) => {
      d.name = '改名'
    })
    s().switchCanvas('c_b')
    s().commit({ key: 'y', ns: 'workspace' } as never, (d) => {
      d.name = 'B2'
    })
    s().switchCanvas(first)
    s().undo()
    s().redo()
    s().switchCanvas('c_b')
    s().undo()
    s().redo()
    const pd = s().buildProject() as unknown as Record<string, any>
    expectAllKeys(pd)
    expect(pd.canvases.find((c: any) => c.id === first).name).toBe('改名')
    expect(pd.canvases.find((c: any) => c.id === 'c_b').name).toBe('B2')
  })

  it('复制画布：未知键跟着复制，且互不共享引用', async () => {
    await s().switchDocument(futureDoc(), 'd_fut')
    const nid = s().duplicateCanvas(s().activeCanvasId)!
    const copy = s().canvases.find((c) => c.id === nid) as unknown as Record<string, any>
    expect(copy.zCanvasA).toEqual(F)
    expect(copy.zCanvasA).not.toBe((s().canvases[0] as unknown as Record<string, any>).zCanvasA)
  })

  it('已知字段永远压过同名未知键；__proto__ / constructor / prototype 不搬运、不污染原型', async () => {
    const pd = futureDoc() as unknown as Record<string, any>
    // JSON.parse 才会产生名叫 __proto__ 的自有键
    const evil = JSON.parse(
      JSON.stringify(pd).replace('"zTop"', '"__proto__":{"polluted":1},"constructor":{"x":1},"prototype":{"y":1},"zTop"'),
    )
    evil.canvases[0].objects[0].text = 'kept'
    await s().switchDocument(evil, 'd_evil')
    const out = s().buildProject() as unknown as Record<string, any>
    expect(Object.prototype.hasOwnProperty.call(out, '__proto__')).toBe(false)
    expect(Object.prototype.hasOwnProperty.call(out, 'constructor')).toBe(false)
    expect(Object.prototype.hasOwnProperty.call(out, 'prototype')).toBe(false)
    expect(({} as Record<string, unknown>).polluted).toBeUndefined()
    expect(out.zTop).toEqual(F)
    expect(out.canvases[0].objects[0].text).toBe('kept')
    // 未知键伪装成已知键：schema / canvases 来自已知字段，不是未知键通道
    expect(out.schema).toBe(3)
    expect(Array.isArray(out.canvases)).toBe(true)
  })

  it('画布里叫 schema / id 的未知键压不过已知字段（活文档里 schema 恒为 2）', async () => {
    const pd = futureDoc() as unknown as Record<string, any>
    pd.canvases[0].schema = 99
    await s().switchDocument(pd as unknown as ProjectDocument, 'd_collide')
    expect(s().doc.schema).toBe(2)
    // 活文档那层的 `schema` 是文档形状的版本标记，不属于画布：写回时不把它冒充成画布字段（两层撞名的键不保，仅此一类）
    expect(Object.prototype.hasOwnProperty.call(s().buildProject().canvases[0], 'schema')).toBe(false)
  })

  it('schema 2 旧文档迁移后，画布级未知键保留', () => {
    const pd = migrateToProject({ schema: 2, name: 'n', page: { w: 1, h: 1 }, objects: [], guides: [], zLegacy: 7 })!
    expect((pd.canvases[0] as unknown as Record<string, unknown>).zLegacy).toBe(7)
  })

  it('normalizeLayout 的 schema 2 分支也带着未知键', () => {
    const doc = normalizeLayout({ schema: 2, name: 'n', page: { w: 1, h: 1 }, objects: [], guides: [], zLegacy: 7 }, 'x') as unknown as Record<string, unknown>
    expect(doc.zLegacy).toBe(7)
    expect(doc.schema).toBe(2)
  })

  it('经 normalizeLayout（schema 3 直通）与 migrateToProject 后，顶层未知键仍在', () => {
    const doc = normalizeLayout(futureDoc(), 'n') as unknown as Record<string, any>
    expect(doc.zTop).toEqual(F)
    expect(doc.canvases[1].zCanvasB).toEqual(F)
  })
})

describe('requires：必需功能清单', () => {
  it('版本恢复：节点正文含满足不了的 requires 时一个字节不写', async () => {
    const { restoreNode } = await import('@/components/VersionDialog')
    const before = s().doc
    calls.length = 0
    const meta = { id: 'v1', name: 'n', ts: 1, auto: true, named: false, kind: 'auto', description: '', objects: 0, page: { w: 1, h: 1 }, schema: 3, canvasId: 'c_b' }
    const ok = await restoreNode(meta as never, { ...futureDoc(), requires: ['x'] } as unknown as ProjectDocument, { projectConfirmed: true })
    expect(ok).toBe(false)
    expect(s().doc).toBe(before)
    expect(calls.filter((c) => c.method !== 'GET')).toEqual([])
  })

  const withRequires = (requires: unknown) => ({ ...futureDoc(), requires }) as unknown as ProjectDocument

  it.each([[[]], [undefined]])('空清单 / 缺省：照常打开，且原样写回（%j）', async (req) => {
    const doc = withRequires(req) as unknown as Record<string, unknown>
    if (req === undefined) delete doc.requires
    expect(futureSchemaOf(doc)).toBeNull()
    expect(await s().switchDocument(doc as unknown as ProjectDocument, 'd_req')).toBe(true)
    expect(Object.prototype.hasOwnProperty.call(s().buildProject(), 'requires')).toBe(req !== undefined)
    if (req !== undefined) expect((s().buildProject() as unknown as Record<string, unknown>).requires).toEqual([])
  })

  it.each([[['x']], [['', 'a']], ['x'], [null], [{ 0: 'x' }], [[1]], [[['x']]]])(
    '含不认识的项或形状不对（%j）：不打开、不写盘、当前文档不动',
    async (req) => {
      const before = s().doc
      const id = s().documentId
      calls.length = 0
      expect(futureSchemaOf(withRequires(req))).not.toBeNull()
      expect(migrateToProject(withRequires(req))).toBeNull()
      expect(() => normalizeLayout(withRequires(req), 'n')).toThrow('schema_too_new')
      expect(await s().switchDocument(withRequires(req), 'd_refused')).toBe(false)
      flushAutosave(true)
      await saveNow()
      expect(s().doc).toBe(before)
      expect(s().documentId).toBe(id)
      // 被拒的那份：没有任何请求提到它（当前文档自己的冲刷是另一回事）
      expect(calls.filter((c) => c.url.includes('d_refused'))).toEqual([])
      expect(disk.has('d_refused')).toBe(false)
      expect(localStorage.getItem('d_refused')).toBeNull()
    },
  )

  it('schema 过新仍是同一条路（回归）', () => {
    expect(futureSchemaOf({ schema: 9 })).toBe(9)
  })
})
