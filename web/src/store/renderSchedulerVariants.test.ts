import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { EngineError } from '@/lib/api'
import { ArtifactValidationError } from '@/lib/artifactValidation'
import { currentProjectId, setCurrentProjectId } from '@/lib/session'
import type { PanelObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { requestRender, stopBuildOf } from './renderScheduler'
import { rejectArtifactRenders, renderKeyOf, useRenderStore } from './renderStore'

const render = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async (original) => ({
  ...(await original<typeof import('@/lib/api')>()),
  engineRender: render,
  engineStop: async () => {},
}))

const panel = (id: string, color: string, fileId = 'trace.pdf'): PanelObject => ({
  id, type: 'panel', fileId, fileKind: 'pdf', script: 'plot.py',
  x: 0, y: 0, w: 60, h: 40, nativeW: 60, nativeH: 40,
  overrides: [{ gid: 'line', prop: 'color', value: color }],
})
const put = (...objects: PanelObject[]) => useDocumentStore.setState(s => ({ doc: { ...s.doc, objects } }))
const entry = (p: PanelObject) => useRenderStore.getState().get(renderKeyOf(p))
const sent = () => render.mock.calls.map(([, patches]) => patches.at(-1).value)
const send = (...panels: PanelObject[]) => panels.forEach(p => requestRender(p, 'immediate'))
const settled = () => new Promise<void>(resolve => setTimeout(resolve, 0))

describe('同源副本的渲染顺序', () => {
  const a = panel('a', 'red'), b = panel('b', 'blue'), c = panel('c', 'green')
  const original = useDocumentStore.getState().doc
  const project = currentProjectId()
  let finish: () => void
  beforeEach(() => {
    useRenderStore.getState().clear()
    put(a, b, c)
    const first = new Promise<void>(resolve => { finish = resolve })
    render.mockReset().mockImplementation(async (_file, patches) => {
      const color = patches.at(-1).value
      if (color === 'red') await first
      return { rev: 1, svg: `<svg>${color}</svg>`, manifest: { stem: color, size_mm: [60, 40], elements: [] } }
    })
  })
  afterEach(() => {
    useRenderStore.getState().clear()
    finish()
    setCurrentProjectId(project)
    useDocumentStore.setState({ doc: original })
  })

  it('首个请求同步发布绘制状态时，订阅者重入仍排在同一队列', async () => {
    let requested = false
    const unsubscribe = useRenderStore.subscribe(() => {
      if (!requested && entry(a).status === 'rendering') {
        requested = true
        send(b)
      }
    })
    try {
      send(a)
      expect(requested).toBe(true)
      expect(sent()).toEqual(['red'])
      send(c)
      finish()
      await settled()
      expect(sent()).toEqual(['red', 'blue', 'green'])
      for (const p of [a, b, c]) expect(entry(p).status).toBe('ready')
    } finally {
      unsubscribe()
    }
  })

  it('同文件轮流画，重复的等候变体只画一次，其他文件不等', async () => {
    const other = panel('other', 'black', 'other.pdf')
    send(a, b, c, b, other)
    expect(sent()).toEqual(['red', 'black'])
    finish()
    await settled()
    expect(sent()).toEqual(['red', 'black', 'blue', 'green'])
    for (const p of [a, b, c, other]) {
      const color = p.overrides[0].value
      expect(entry(p).manifest?.stem).toBe(color)
      expect(entry(p).svg).toContain(color)
    }
  })

  it('改掉、删除的副本不发送旧版；另一副本还用的版本必须画', async () => {
    const d = panel('d', 'black')
    put(a, b, c, d)
    send(a, b, c, d)
    const changed = panel('b', 'purple')
    put(a, changed, { ...c, id: 'copied' })
    send(changed)
    finish()
    await settled()
    expect(sent()).toEqual(['red', 'green', 'purple'])
    expect(entry(b).wantPatches).toBeNull()
    expect(entry(d).wantPatches).toBeNull()
  })

  it('保留上一张的真实失败，不拖住排队的副本', async () => {
    render.mockRejectedValueOnce(new EngineError('bad patch', '', 'script_error'))
    send(a, b)
    await settled()
    expect(entry(a)).toMatchObject({ status: 'error', code: 'script_error' })
    expect(entry(b)).toMatchObject({ status: 'ready', manifest: { stem: 'blue' } })
  })

  it('停止后不因队列再起脚本', async () => {
    send(a, b)
    stopBuildOf(a.fileId)
    finish()
    await settled()
    expect(sent()).toEqual(['red'])
    expect(useRenderStore.getState().stopped[a.fileId]).toBe(true)
    expect(entry(b).wantPatches).toBe(JSON.stringify(b.overrides))
  })

  it('切到新项目再切回，同名文件和相同面板也不能唤醒旧请求', async () => {
    send(a, b)
    setCurrentProjectId('other-project')
    setCurrentProjectId(project)
    finish()
    await settled()
    expect(sent()).toEqual(['red'])
  })

  it('换代后新任务不等旧队列，也不接手旧队列', async () => {
    send(a, b)
    useRenderStore.getState().clear()
    send(c)
    expect(sent()).toEqual(['red', 'green'])
    finish()
    await settled()
    expect(sent()).toEqual(['red', 'green'])
    expect(entry(c).status).toBe('ready')
  })

  it('同一项目重新载入文档，等候的渲染交给新文档按需决定', async () => {
    const { loadSeq } = useDocumentStore.getState()
    try {
      send(a, b)
      useDocumentStore.setState({ loadSeq: loadSeq + 1 })
      finish()
      await settled()
      expect(sent()).toEqual(['red'])
      expect(entry(b).wantPatches).toBeNull()
      send(b)
      await settled()
      expect(entry(b).status).toBe('ready')
    } finally {
      useDocumentStore.setState({ loadSeq })
    }
  })

  it('等待时源 PNG 校验被撤销，不能用排队的请求恢复旧图', async () => {
    const guard = { version: 1 as const, requiredFrame: 'figsize' as const, sourceId: 'trace.png', bytesSha256: 'a'.repeat(64), sizeBytes: 10 }
    const png = (p: PanelObject): PanelObject => ({
      ...p, fileKind: 'raster', fileId: guard.sourceId, artifactValidation: guard,
      overrides: [{ gid: 'figure', prop: 'frame', value: 'figsize' }, ...p.overrides],
    })
    const left = png(a), right = png(b)
    put(left, right)
    send(left, right)
    rejectArtifactRenders(guard.sourceId, guard, new ArtifactValidationError('source_changed'))
    finish()
    await settled()
    expect(sent()).toEqual(['red'])
    expect(entry(right)).toMatchObject({ status: 'error', code: 'artifact_source_unavailable', manifest: null })
  })
})
