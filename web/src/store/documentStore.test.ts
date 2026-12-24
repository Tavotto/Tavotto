import { formatMessage, literal } from '@/i18n'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { emptyProject } from '@/types/document'
import type { PanelObject, TextObject } from '@/types/document'
import { setTelemetryEnabled } from '@/lib/telemetry'
import {
  discardLocalCopy,
  flushAutosave,
  readAutosaveDoc,
  recoverLocalCopy,
  restoreSession,
  saveNow,
  startAutosave,
  beginRestore,
  supersedeRestore,
  useDocumentStore,
} from './documentStore'
// 恢复协调：加载时把自己登记成 `restoreSession` 的实现（documentStore 不 import 它，见那里的说明）
import { resetRestoreStateForTests } from './documentRestore'

const text = (id: string, t: string): TextObject => ({
  id, type: 'text', text: t, sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
})

/** 带计算图表状态的面板：`chart` 只要在场就足以让正文是 schema 4（判据是字段，不是值）。 */
const chartPanel = (id: string): PanelObject => ({
  id, type: 'panel', fileId: 'input.svg', fileKind: 'svg',
  nativeW: 10, nativeH: 10, x: 0, y: 0, w: 10, h: 10,
  overrides: [], chart: null as unknown as PanelObject['chart'],
})

/**
 * 模拟后端 /api/autosave 槽位（PUT/GET/DELETE），其余请求 404。
 *
 * 修订号用「内容长度 + 前 8 个字符」现算：它只需要满足"内容变了它就变"，
 * 而真后端算的是 sha256。用例断言的是**基线怎么传怎么推进**，不是 hash 算法。
 */
const diskSlots = new Map<string, string>()
const revisionOf = (body: string) => `r${body.length}-${body.slice(0, 8).replace(/\W/g, '')}`
const baseFetchImpl = (async (url: unknown, init?: RequestInit) => {
  const m = String(url).match(/\/api\/autosave\/([^/?]+)/)
  if (m) {
    const id = decodeURIComponent(m[1])
    if (init?.method === 'PUT') {
      const body = String(init.body)
      diskSlots.set(id, body)
      return new Response(JSON.stringify({ ok: true, saved_at: 1, revision: revisionOf(body) }), {
        status: 200,
      })
    }
    if (init?.method === 'DELETE') {
      diskSlots.delete(id)
      return new Response('{"ok":true}', { status: 200 })
    }
    const v = diskSlots.get(id)
    return new Response(v ?? '{}', {
      status: v ? 200 : 404,
      headers: v ? { 'X-Tavotto-Revision': revisionOf(v) } : undefined,
    })
  }
  return new Response('{}', { status: 404 })
}) as typeof fetch
globalThis.fetch = baseFetchImpl

const tick = () => new Promise((r) => setTimeout(r, 10))

const reset = async () => {
  localStorage.clear()
  diskSlots.clear()
  // 每个用例都是又一次全新启动：恢复门回初值（真实的全新启动是模块重新求值）
  resetRestoreStateForTests()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_test')
}

describe('多画布数据层', () => {
  beforeEach(reset)

  it('addCanvas 新建并切换；undo 栈按画布隔离', () => {
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字A'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    const firstId = s().activeCanvasId
    expect(s().past).toHaveLength(1)

    const secondId = s().addCanvas()
    expect(s().activeCanvasId).toBe(secondId)
    expect(s().doc.objects).toHaveLength(0)
    expect(s().past).toHaveLength(0) // 新画布是干净的撤销栈

    s().commit(literal('加字B'), (d) => {
      d.objects.push(text('t2', 'B'))
    })
    s().switchCanvas(firstId)
    expect(s().doc.objects.map((o) => o.id)).toEqual(['t1'])
    expect(s().past.map((e) => formatMessage(e.label))).toEqual(['加字A'])
    expect(formatMessage(s().undo())).toBe('加字A')
    expect(s().doc.objects).toHaveLength(0)

    s().switchCanvas(secondId)
    expect(s().doc.objects.map((o) => o.id)).toEqual(['t2'])
    expect(s().past.map((e) => formatMessage(e.label))).toEqual(['加字B'])
  })

  it('commitCanvas 写非激活画布：进那块画布自己的撤销栈，切过去 ⌘Z 撤回；激活画布那边不动', () => {
    const s = () => useDocumentStore.getState()
    const firstId = s().activeCanvasId
    s().commit(literal('加字A'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    const secondId = s().addCanvas()
    s().commit(literal('加字B'), (d) => {
      d.objects.push(text('t2', 'B'))
    })
    // 激活的是第二块；改第一块
    expect(
      s().commitCanvas(firstId, literal('改字号'), (d) => {
        ;(d.objects[0] as TextObject).sizePt = 7
      }),
    ).toBe(true)
    expect(s().activeCanvasId).toBe(secondId)
    expect(s().past.map((e) => formatMessage(e.label))).toEqual(['加字B'])
    expect((s().canvases.find((c) => c.id === firstId)!.objects[0] as TextObject).sizePt).toBe(7)

    s().switchCanvas(firstId)
    expect((s().doc.objects[0] as TextObject).sizePt).toBe(7)
    expect(s().past.map((e) => formatMessage(e.label))).toEqual(['加字A', '改字号'])
    expect(formatMessage(s().undo())).toBe('改字号')
    expect((s().doc.objects[0] as TextObject).sizePt).toBe(9)
    expect(formatMessage(s().redo())).toBe('改字号')
    expect((s().doc.objects[0] as TextObject).sizePt).toBe(7)
  })

  it('commitCanvas 写激活画布 = commit；没改动、画布不存在都返回 false', () => {
    const s = () => useDocumentStore.getState()
    const id = s().activeCanvasId
    s().commit(literal('加字A'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    expect(s().commitCanvas(id, literal('改'), (d) => void ((d.objects[0] as TextObject).sizePt = 7))).toBe(true)
    expect(s().past).toHaveLength(2)
    expect(s().commitCanvas(id, literal('不改'), () => {})).toBe(false)
    expect(s().commitCanvas('nope', literal('改'), () => {})).toBe(false)
    expect(s().past).toHaveLength(2)
  })

  it('commitCanvas 写非激活画布也照 undoAlso：撤销后与写激活画布时一致', () => {
    const s = () => useDocumentStore.getState()
    const firstId = s().activeCanvasId
    s().commit(literal('加字A'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    s().addCanvas()
    s().commitCanvas(firstId, literal('改字号'), (d) => void ((d.objects[0] as TextObject).sizePt = 7), {
      undoAlso: (d) => void ((d.objects[0] as TextObject).bold = true),
    })
    s().switchCanvas(firstId)
    s().undo()
    const t = s().doc.objects[0] as TextObject
    expect([t.sizePt, t.bold]).toEqual([9, true])
    s().redo()
    const r = s().doc.objects[0] as TextObject
    expect([r.sizePt, r.bold]).toEqual([7, false])
  })

  it('amendLast 补进非激活画布的那条历史：切过去一次撤销两笔都退；激活画布的事务不挡它', () => {
    const s = () => useDocumentStore.getState()
    const firstId = s().activeCanvasId
    s().commit(literal('加字A'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    const secondId = s().addCanvas()
    s().commitCanvas(firstId, literal('改字号'), (d) => void ((d.objects[0] as TextObject).sizePt = 7))
    const entry = s().canvasSessions[firstId].past.at(-1)!
    const shown = s().doc
    s().beginTxn(literal('拖动'))
    expect(s().amendLast(entry, (d) => void ((d.objects[0] as TextObject).bold = true), firstId)).toBe(true)
    s().endTxn({ discard: true })
    expect(s().doc).toBe(shown)
    // 已经换成合并后的那一条：旧的那条、别的画布都补不进去
    expect(s().amendLast(entry, (d) => void d.objects.pop(), firstId)).toBe(false)
    expect(s().amendLast(s().canvasSessions[firstId].past.at(-1)!, (d) => void d.objects.pop(), secondId)).toBe(false)
    expect(s().amendLast(entry, (d) => void d.objects.pop(), 'nope')).toBe(false)
    s().switchCanvas(firstId)
    const t = () => s().doc.objects[0] as TextObject
    expect([t().sizePt, t().bold]).toEqual([7, true])
    expect(s().past).toHaveLength(2)
    s().undo()
    expect([t().sizePt, t().bold]).toEqual([9, false])
    s().redo()
    expect([t().sizePt, t().bold]).toEqual([7, true])
  })

  it('commitCanvas 写非激活画布清掉它的重做栈', () => {
    const s = () => useDocumentStore.getState()
    const firstId = s().activeCanvasId
    s().commit(literal('加字A'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    s().commit(literal('改A'), (d) => void ((d.objects[0] as TextObject).sizePt = 8))
    s().undo()
    expect(s().future).toHaveLength(1)
    s().addCanvas()
    s().commitCanvas(firstId, literal('改字号'), (d) => void ((d.objects[0] as TextObject).sizePt = 7))
    s().switchCanvas(firstId)
    expect(s().future).toHaveLength(0)
    expect(s().past.map((e) => formatMessage(e.label))).toEqual(['加字A', '改字号'])
  })

  it('buildProject 汇总激活画布的最新内容', () => {
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    const pd = s().buildProject()
    expect(pd.schema).toBe(3)
    expect(pd.canvases[0].objects).toHaveLength(1)
    expect(pd.activeCanvasId).toBe(s().activeCanvasId)
  })

  it('buildProject 按内容写 schema：无图表 3、有图表 4、删光回 3、再加回 4', () => {
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    expect(s().buildProject().schema).toBe(3)
    s().commit(literal('加图表'), (d) => {
      d.objects.push(chartPanel('p1'))
    })
    expect(s().buildProject().schema).toBe(4)
    s().commit(literal('删光'), (d) => {
      d.objects = []
    })
    expect(s().buildProject().schema).toBe(3)
    s().commit(literal('再加图表'), (d) => {
      d.objects.push(chartPanel('p2'))
    })
    expect(s().buildProject().schema).toBe(4)
  })

  it('duplicateCanvas 换新全部对象/成组 id', () => {
    const s = () => useDocumentStore.getState()
    s().commit(literal('加组'), (d) => {
      d.objects.push({ ...text('t1', 'x'), groupId: 'g1' })
      d.objects.push({ ...text('t2', 'y'), groupId: 'g1' })
      d.layoutGroups = [{ id: 'g1', kind: 'row', order: ['t1', 't2'], gap: 4, align: 'center' }]
    })
    const nid = s().duplicateCanvas(s().activeCanvasId)!
    const copy = s().canvases.find((c) => c.id === nid)!
    expect(copy.objects).toHaveLength(2)
    expect(copy.objects.map((o) => o.id)).not.toContain('t1')
    expect(copy.layoutGroups).toHaveLength(1)
    expect(copy.layoutGroups![0].id).not.toBe('g1')
    expect(copy.layoutGroups![0].order).toEqual(copy.objects.map((o) => o.id))
    expect(copy.objects[0].groupId).toBe(copy.layoutGroups![0].id)
  })

  it('deleteCanvas 守住最后一张；删除激活画布切到邻居', () => {
    const s = () => useDocumentStore.getState()
    expect(s().deleteCanvas(s().activeCanvasId)).toBe(false)
    const secondId = s().addCanvas()
    expect(s().deleteCanvas(secondId)).toBe(true)
    expect(s().canvases).toHaveLength(1)
  })

  it('reorderCanvases 移动显示顺序', () => {
    const s = () => useDocumentStore.getState()
    const first = s().activeCanvasId
    const second = s().addCanvas()
    s().reorderCanvases(1, 0)
    expect(s().canvases.map((c) => c.id)).toEqual([second, first])
  })

  it('标签：打开/关闭/重排；关闭激活标签切到邻居；最后一个不可关', () => {
    const s = () => useDocumentStore.getState()
    const first = s().activeCanvasId
    expect(s().openTabs).toEqual([first])
    expect(s().closeCanvasTab(first)).toBe(false)

    const second = s().addCanvas()
    const third = s().addCanvas()
    expect(s().openTabs).toEqual([first, second, third])

    s().reorderTabs(2, 0)
    expect(s().openTabs).toEqual([third, first, second])

    // 关闭激活标签（third）→ 切到邻居 first；画布仍在
    expect(s().activeCanvasId).toBe(third)
    expect(s().closeCanvasTab(third)).toBe(true)
    expect(s().activeCanvasId).toBe(first)
    expect(s().openTabs).toEqual([first, second])
    expect(s().canvases.map((c) => c.id)).toContain(third)
  })

  it('标签按 documentId 持久化，switchDocument 恢复', async () => {
    const s = () => useDocumentStore.getState()
    const second = s().addCanvas()
    const pd = s().buildProject()
    const docId = s().documentId
    // 换走再换回：openTabs 从本机恢复
    await s().switchDocument(emptyProject(), 'd_other')
    expect(s().openTabs).toHaveLength(1)
    await s().switchDocument(pd, docId)
    expect(s().openTabs).toEqual([pd.canvases[0].id, second])
  })

  it('deleteCanvas 一并关掉对应标签', () => {
    const s = () => useDocumentStore.getState()
    const second = s().addCanvas()
    expect(s().openTabs).toContain(second)
    s().deleteCanvas(second)
    expect(s().openTabs).not.toContain(second)
  })

  it('画布列表的结构性改动也要置 dirty —— 它们只动 canvases，不动 doc', () => {
    const s = () => useDocumentStore.getState()
    const first = s().activeCanvasId
    s().addCanvas()                              // 切到新画布，first 变成非激活
    const stop = startAutosave()
    try {
      // 重命名**非激活**画布：走的是 set({ canvases }) 那条分支，doc 不变
      useDocumentStore.setState({ dirty: false })
      s().renameCanvas(first, '改过的名字')
      expect(s().canvases.find((c) => c.id === first)!.name).toBe('改过的名字')
      expect(s().dirty).toBe(true)

      // 调整画布顺序同理：doc 一个字节没动
      useDocumentStore.setState({ dirty: false })
      s().reorderCanvases(0, 1)
      expect(s().dirty).toBe(true)

      // 投稿核对改非激活画布（commitCanvas）同理
      useDocumentStore.setState({ dirty: false })
      s().commitCanvas(first, literal('改页宽'), (d) => void (d.page.w = 89))
      expect(s().dirty).toBe(true)
    } finally {
      stop()
    }
  })

  it('从磁盘恢复不是一次编辑 —— 打开文档不该把它重写一遍', async () => {
    // 磁盘上先有一份文档，且它就是「上次打开的那个」
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    expect(flushAutosave()).toBe('saved')
    await tick()
    const docId = s().documentId

    // 换到别处，再像启动那样恢复回来（订阅先于恢复完成挂上，与 App.tsx 同序）
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_other')
    localStorage.setItem('tavotto.currentDoc', docId)   // switchDocument 会覆盖它
    const stop = startAutosave()
    try {
      expect(await restoreSession()).toBe(true)
      expect(s().documentId).toBe(docId)
      // 恢复自己写的就是 dirty:false，订阅不许把它翻回来：否则一开文档就
      // 在 1 秒后原样重写一遍（带新的 updatedAt），另一个标签页开着同一份
      // 时还会撞出 stale_write
      expect(s().dirty).toBe(false)
    } finally {
      stop()
    }
  })

  it('工作台挂载前已经装进来的文档，恢复不再从磁盘读一遍盖上去', async () => {
    // 教程 / 切项目的 prepareDocument 先把文档装好了（documentId 就是 currentDoc），
    // 用户随即开始编辑；启动恢复的那次读盘晚到的话，会把磁盘上旧一版盖回来——慢机器上
    // 教程一打开就拖，拖动当场作废（windows-exe-smoke）
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    expect(flushAutosave()).toBe('saved')
    await tick()
    const docId = s().documentId
    localStorage.setItem('tavotto.currentDoc', docId)
    // 装它的那一方（教程 prepare / 切项目接回上次的文档）是在恢复这一代里装的：门已经落定。
    // 旧实现靠 `currentDoc === documentId` 判「已经装好」；现在只认「这一代明确落定了」（见 restoreGate / documentRestore 用例）
    beginRestore(null)
    supersedeRestore(docId, 'prepared')
    // 内存里这份在磁盘那一版之后又改过
    s().commit(literal('再加字'), (d) => {
      d.objects.push(text('t2', 'y'))
    })
    let reads = 0
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      if (!init?.method || init.method === 'GET') reads += 1
      return baseFetchImpl(url as string, init)
    }) as typeof fetch
    try {
      expect(await restoreSession()).toBe(false)
    } finally {
      globalThis.fetch = baseFetchImpl
    }
    expect(reads).toBe(0)
    expect(s().doc.objects.map((o) => o.id)).toEqual(['t1', 't2'])
  })

  it('读盘在路上时用户动手编辑：编辑被恢复门拒掉（不再抢走初始空白），恢复完成后原文档回来', async () => {
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    expect(flushAutosave()).toBe('saved')
    await tick()
    const docId = s().documentId
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_other')
    localStorage.setItem('tavotto.currentDoc', docId)
    // 扣住那次读盘
    let release!: () => void
    const gate = new Promise<void>((r) => (release = r))
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      if (!init?.method || init.method === 'GET') await gate
      return baseFetchImpl(url as string, init)
    }) as typeof fetch
    try {
      const restoring = restoreSession()
      // 读盘还在路上，用户已经在当前（占位）文档上动手了——旧设计里这一笔会让恢复让位、旧文档的入口跟着丢（R1）
      s().commit(literal('用户的编辑'), (d) => {
        d.objects.push(text('mine', 'z'))
      })
      expect(s().doc.objects).toEqual([])
      release()
      expect(await restoring).toBe(true)
    } finally {
      globalThis.fetch = baseFetchImpl
    }
    expect(s().documentId).toBe(docId)
    expect(s().doc.objects.map((o) => o.id)).toEqual(['t1'])
  })

  it('读盘在路上时占位文档被**绕过恢复门**改过（直接 setState）：恢复让位，不把旧的盖回来（persistedIdentity 守卫还在）', async () => {
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    expect(flushAutosave()).toBe('saved')
    await tick()
    const docId = s().documentId
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_other')
    localStorage.setItem('tavotto.currentDoc', docId)
    let release!: () => void
    const gate = new Promise<void>((r) => (release = r))
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      if (!init?.method || init.method === 'GET') await gate
      return baseFetchImpl(url as string, init)
    }) as typeof fetch
    try {
      const restoring = restoreSession()
      useDocumentStore.setState((st) => ({ doc: { ...st.doc, objects: [text('mine', 'z')] } }))
      release()
      expect(await restoring).toBe(false)
    } finally {
      globalThis.fetch = baseFetchImpl
    }
    expect(s().documentId).toBe('d_other')
    expect(s().doc.objects.map((o) => o.id)).toEqual(['mine'])
  })

  // 身份（`persistedIdentity`）覆盖 `buildProject()` 读的每一片。写入口都看门之后，这几片的改动只能绕过门才发生；
  // 守卫仍要认得出每一片（守卫是纵深，不是摆设）
  it.each([
    [
      '项目名',
      () =>
        useDocumentStore.setState((st) => ({ projectMeta: { ...st.projectMeta, name: '用户刚改的名字' } })),
    ],
    [
      '非激活画布的顺序',
      () => useDocumentStore.setState((st) => ({ canvases: [...st.canvases].reverse() })),
    ],
    [
      '非激活画布的名字',
      () =>
        useDocumentStore.setState((st) => ({
          canvases: st.canvases.map((c) => (c.id === st.activeCanvasId ? c : { ...c, name: '用户刚改的画布名' })),
        })),
    ],
  ])('读盘在路上时绕过门改了%s（不动激活画布的 doc）：恢复同样让位', async (_label, edit) => {
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    expect(flushAutosave()).toBe('saved')
    await tick()
    const docId = s().documentId
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_other')
    s().addCanvas() // 两张画布：第二张激活，第一张是「非激活」的那张
    localStorage.setItem('tavotto.currentDoc', docId)
    let release!: () => void
    const gate = new Promise<void>((r) => (release = r))
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      if (!init?.method || init.method === 'GET') await gate
      return baseFetchImpl(url as string, init)
    }) as typeof fetch
    try {
      const restoring = restoreSession()
      const docRef = s().doc
      edit()
      expect(s().doc).toBe(docRef) // 这些编辑确实没碰激活画布的 doc——量的是另外几片
      const after = { name: s().projectMeta.name, canvases: s().canvases }
      release()
      expect(await restoring).toBe(false)
      expect(s().documentId).toBe('d_other')
      expect(s().projectMeta.name).toBe(after.name)
      expect(s().canvases).toBe(after.canvases)
    } finally {
      globalThis.fetch = baseFetchImpl
    }
  })

  it('自动保存：磁盘落 schema 3，成功后本机副本清空', async () => {
    const s = () => useDocumentStore.getState()
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    expect(flushAutosave()).toBe('saved')
    await tick()
    const disk = JSON.parse(diskSlots.get(s().documentId)!)
    expect(disk.schema).toBe(3)
    expect(disk.canvases[0].objects[0].id).toBe('t1')
    // 磁盘写成功 → localStorage 不再保存文档主体
    expect(localStorage.getItem(`tavotto.autosave.${s().documentId}`)).toBeNull()
  })

  it('schema 2 旧本机槽位读取时自动迁移并转正到磁盘', async () => {
    localStorage.setItem(
      'tavotto.autosave.d_old',
      JSON.stringify({ schema: 2, name: 'old', page: { w: 80, h: 60 },
                       objects: [text('t9', 'legacy')], guides: [] }),
    )
    const pd = (await readAutosaveDoc('d_old')).doc!
    expect(pd.schema).toBe(3)
    expect(pd.canvases[0].objects[0].id).toBe('t9')
    expect(pd.canvases[0].page).toEqual({ w: 80, h: 60 })
    await tick()
    expect(JSON.parse(diskSlots.get('d_old')!).schema).toBe(3)
  })

  it('本机副本更新时**打开磁盘那份**，副本挪进恢复槽位等用户裁决', async () => {
    const older = { ...emptyProject(), updatedAt: 100 }
    const newer = { ...emptyProject(), updatedAt: 200 }
    diskSlots.set('d_x', JSON.stringify(older))
    localStorage.setItem('tavotto.autosave.d_x', JSON.stringify(newer))
    const { doc, notice } = await readAutosaveDoc('d_x')
    // 主文档照常打开（磁盘那份），**不再让本机副本静默取胜**
    expect(doc!.updatedAt).toBe(100)
    expect(notice).toMatchObject({ kind: 'recovery', docId: 'd_x' })
    expect(notice?.kind === 'recovery' ? notice.summary.savedAt : null).toBe(200)
    // 副本挪走了：原槽位空出来给正常自动保存用，恢复槽位留着
    expect(localStorage.getItem('tavotto.autosave.d_x')).toBeNull()
    expect(localStorage.getItem('tavotto.recovery.d_x')).not.toBeNull()
    // 磁盘一个字节没动：恢复前主文件必须原样
    expect(JSON.parse(diskSlots.get('d_x')!).updatedAt).toBe(100)
  })

  it('本机副本内容相同 = 冗余残留，直接清掉，不打扰用户', async () => {
    const disk = { ...emptyProject(), updatedAt: 300 }
    const stale = { ...disk, updatedAt: 300 }
    diskSlots.set('d_y', JSON.stringify(disk))
    localStorage.setItem('tavotto.autosave.d_y', JSON.stringify(stale))
    const { doc, notice } = await readAutosaveDoc('d_y')
    expect(doc!.updatedAt).toBe(300)
    expect(notice).toBeNull()
    expect(localStorage.getItem('tavotto.autosave.d_y')).toBeNull()
    expect(localStorage.getItem('tavotto.recovery.d_y')).toBeNull()
  })
})

describe('文字编辑事务', () => {
  beforeEach(reset)

  const s = () => useDocumentStore.getState()

  /** 复刻 TextSection 的 textarea：逐字符 onChange → updateObjects → commit */
  const type = (chars: string) => {
    for (let i = 1; i <= chars.length; i++) {
      s().commit(literal('编辑文字'), (d) => {
        const o = d.objects.find((x) => x.id === 't1')
        if (o?.type === 'text') o.text = chars.slice(0, i)
      })
    }
  }

  const currentText = () => (s().doc.objects[0] as TextObject).text

  it('事务期间连打 5 个字只留一条历史，撤销一次整段回到编辑前', () => {
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', '原'))
    })
    const before = s().past.length

    s().beginTxn(literal('编辑文字'))
    type('ABCDE')
    expect(s().past).toHaveLength(before) // 事务未提交前一条都不进历史
    expect(currentText()).toBe('ABCDE') // 但文档已即时更新
    s().endTxn()

    expect(s().past).toHaveLength(before + 1)
    expect(formatMessage(s().past.at(-1)!.label)).toBe('编辑文字')
    expect(formatMessage(s().undo())).toBe('编辑文字')
    expect(currentText()).toBe('原') // 退到编辑前，不是倒数第二个字
  })

  it('对照：不开事务逐字符 commit 就是 5 条历史，撤销一次只退一个字', () => {
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', '原'))
    })
    const before = s().past.length

    type('ABCDE')

    expect(s().past).toHaveLength(before + 5)
    expect(formatMessage(s().undo())).toBe('编辑文字')
    expect(currentText()).toBe('ABCD')
  })
})

/**
 * 事务的反向补丁是**前插**累积的（数组末尾才是最早那条），compress() 一度按数组
 * 顺序取第一条 = 最新那条，于是所有事务撤销都只退到倒数第二次更新：拖动松手后
 * ⌘Z 只回退最后一帧（离落点常常就一两个像素，看着像「撤销没反应」）。
 */
describe('事务压缩：撤销回到事务开始前', () => {
  beforeEach(reset)

  const s = () => useDocumentStore.getState()
  const at = () => s().doc.objects[0]

  const seed = () =>
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })

  it('拖动：连续 5 次 txnUpdate 后撤销回到起点，不是最后一帧', () => {
    seed()
    s().beginTxn(literal('移动对象'))
    for (const x of [10, 20, 30, 40, 50]) {
      s().txnUpdate((d) => {
        d.objects[0].x = x
      })
    }
    s().endTxn()
    expect(at().x).toBe(50)

    expect(formatMessage(s().undo())).toBe('移动对象')
    expect(at().x).toBe(0)
    // 压缩不该弄丢重做：正向仍是最后一次的值
    s().redo()
    expect(at().x).toBe(50)
  })

  it('同时改 x/y：两个 key 各自回到起点', () => {
    seed()
    s().beginTxn(literal('移动对象'))
    for (const v of [10, 20, 30]) {
      s().txnUpdate((d) => {
        d.objects[0].x = v
        d.objects[0].y = v * 2
      })
    }
    s().endTxn()
    expect([at().x, at().y]).toEqual([30, 60])

    s().undo()
    expect([at().x, at().y]).toEqual([0, 0])
  })

  it('含增删的事务不压缩，全量反向补丁照样退回事务开始前', () => {
    seed()
    const before = s().past.length
    s().beginTxn(literal('移动并加字'))
    s().txnUpdate((d) => {
      d.objects[0].x = 10
    })
    s().txnUpdate((d) => {
      d.objects.push(text('t2', 'y')) // 有 add，compress 直接放弃压缩
    })
    s().txnUpdate((d) => {
      d.objects[0].x = 20
    })
    s().endTxn()
    expect(s().past).toHaveLength(before + 1)

    s().undo()
    expect(at().x).toBe(0)
    expect(s().doc.objects).toHaveLength(1)
  })

  it('discard 路径：不进历史，文档立刻回到事务开始前', () => {
    seed()
    const before = s().past.length
    s().beginTxn(literal('移动对象'))
    for (const x of [10, 20, 30]) {
      s().txnUpdate((d) => {
        d.objects[0].x = x
      })
    }
    s().endTxn({ discard: true })

    expect(at().x).toBe(0) // 全量按序应用，最早那条最后落地
    expect(s().past).toHaveLength(before)
    expect(s().txn).toBeNull()
  })
})

/** 上面那套即答即回的 fetch mock；下面按需换成可控延迟的版本再换回来 */
const baseFetch = globalThis.fetch

describe('commit 的 undoAlso：撤销落在「操作之前 + 这几处」上', () => {
  beforeEach(reset)
  const s = () => useDocumentStore.getState()

  it('撤销 / 重做 / 再撤销都一致，只占一条历史', () => {
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    const before = s().past.length
    s().commit(
      literal('改字'),
      (d) => {
        ;(d.objects[0] as TextObject).text = 'y'
      },
      { undoAlso: (d) => void ((d.objects[0] as TextObject).color = '#f00') },
    )
    expect(s().past.length - before).toBe(1)
    const t = () => s().doc.objects[0] as TextObject
    expect([t().text, t().color]).toEqual(['y', '#000'])
    s().undo()
    expect([t().text, t().color]).toEqual(['x', '#f00'])
    s().redo()
    expect([t().text, t().color]).toEqual(['y', '#000'])
    s().undo()
    expect([t().text, t().color]).toEqual(['x', '#f00'])
    // 再往前撤：回到加字之前，不留残渣
    s().undo()
    expect(s().doc.objects).toEqual([])
  })

  it('事务开着时先收尾：undoAlso 的这一条是独立的一条历史', () => {
    s().commit(literal('加字'), (d) => {
      d.objects.push(text('t1', 'x'))
    })
    s().beginTxn(literal('移动对象'))
    s().txnUpdate((d) => {
      d.objects[0].x = 10
    })
    s().commit(literal('改字'), (d) => void ((d.objects[0] as TextObject).text = 'y'), {
      undoAlso: (d) => void ((d.objects[0] as TextObject).color = '#f00'),
    })
    expect(s().txn).toBeNull()
    expect(formatMessage(s().undo())).toBe('改字')
    expect(formatMessage(s().undo())).toBe('移动对象')
  })
})

describe('自动保存磁盘写入队列', () => {
  /** 每个 PUT 一发出就挂起，等 releaseNext() 逐个放行——用来制造「在途」窗口 */
  const putLog: { id: string; body: string }[] = []
  /** 挂起中的 PUT resolver，只能逐个放行——直接丢弃会让 diskBusy 永远卡住 */
  const gate: (() => void)[] = []

  const gatedFetch = (async (url: unknown, init?: RequestInit) => {
    const m = String(url).match(/\/api\/autosave\/([^/?]+)/)
    if (m && init?.method === 'PUT') {
      const id = decodeURIComponent(m[1])
      const body = String(init.body)
      putLog.push({ id, body }) // 发出即记，与是否放行无关
      await new Promise<void>((r) => gate.push(r))
      diskSlots.set(id, body)
      return new Response('{"ok":true}', { status: 200 })
    }
    return baseFetch(url as RequestInfo, init)
  }) as typeof fetch

  /** 放行最早挂起的那个 PUT，并等队列推进到下一个 */
  const releaseNext = async () => {
    gate.shift()?.()
    await tick()
  }

  const slot = (id: string) => localStorage.getItem(`tavotto.autosave.${id}`)

  beforeEach(async () => {
    globalThis.fetch = gatedFetch
    await reset()
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_a')
    // switchDocument 会替上一个用例的文档再落一次盘，先排干净再开始记账
    while (gate.length) await releaseNext()
    putLog.length = 0
    diskSlots.clear()
    localStorage.clear()
  })

  afterEach(async () => {
    // 排空，别把在途请求漏给下一个用例（diskBusy 是模块级的）
    while (gate.length) await releaseNext()
    globalThis.fetch = baseFetch
  })

  it('不同文档背靠背排队时都能落盘，兜底副本只清写成功的那个', async () => {
    const s = () => useDocumentStore.getState()

    s().commit(literal('A1'), (d) => {
      d.objects.push(text('t1', 'A1'))
    })
    expect(flushAutosave()).toBe('saved') // d_a 第一次 PUT：在途
    await tick()
    expect(putLog).toHaveLength(1)

    s().commit(literal('A2'), (d) => {
      d.objects.push(text('t2', 'A2'))
    })
    expect(flushAutosave()).toBe('saved') // d_a 最新一份：排队
    await tick()
    expect(putLog).toHaveLength(1)

    // 切文档：旧实现在这里把 d_a 排队的那份整个顶掉
    await s().switchDocument(emptyProject(), 'd_b')
    s().commit(literal('B1'), (d) => {
      d.objects.push(text('t3', 'B1'))
    })
    expect(flushAutosave()).toBe('saved') // d_b：排在 d_a 后面
    await tick()
    expect(putLog).toHaveLength(1)
    expect(slot('d_a')).not.toBeNull()
    expect(slot('d_b')).not.toBeNull()

    await releaseNext() // d_a 第一次写成功 → 推进到 d_a 的最新一份
    expect(putLog.map((e) => e.id)).toEqual(['d_a', 'd_a'])
    expect(slot('d_a')).not.toBeNull() // 最新一份还未落盘，旧成功不能删掉它（#646）
    expect(slot('d_b')).not.toBeNull()

    await releaseNext() // d_a 最新一份写成功 → 推进到 d_b
    expect(putLog.map((e) => e.id)).toEqual(['d_a', 'd_a', 'd_b'])
    expect(slot('d_a')).toBeNull() // 与本机副本相同的快照落盘后才清
    expect(slot('d_b')).not.toBeNull() // d_b 还没写成功，兜底副本必须留着

    await releaseNext() // d_b 写成功
    expect(slot('d_b')).toBeNull()

    // 两个文档的最终版本都真的落了盘（旧实现里 d_a 的 t2 从此消失）
    const diskA = JSON.parse(diskSlots.get('d_a')!)
    expect(diskA.canvases[0].objects.map((o: { id: string }) => o.id)).toEqual(['t1', 't2'])
    const diskB = JSON.parse(diskSlots.get('d_b')!)
    expect(diskB.canvases[0].objects.map((o: { id: string }) => o.id)).toEqual(['t3'])
  })

  it('同一文档连续排队只合并成最新一份，不会重复入队', async () => {
    const s = () => useDocumentStore.getState()

    s().commit(literal('A1'), (d) => {
      d.objects.push(text('t1', 'A1'))
    })
    flushAutosave() // 在途
    for (const label of ['A2', 'A3', 'A4']) {
      s().commit(literal(label), (d) => {
        d.objects.push(text(`t_${label}`, label))
      })
      flushAutosave() // 三次都排进同一个 id 的槽位
    }
    await tick()
    expect(putLog).toHaveLength(1)

    await releaseNext()
    expect(putLog.map((e) => e.id)).toEqual(['d_a', 'd_a'])

    await releaseNext() // 队列已空，不该再冒出第三次
    expect(putLog).toHaveLength(2)
    expect(gate).toHaveLength(0)
    const disk = JSON.parse(diskSlots.get('d_a')!)
    expect(disk.canvases[0].objects).toHaveLength(4)
  })
})

/**
 * 同一 documentId 被两个标签页同时开着：后保存的整份覆盖先保存的。
 * 前端带「上次成功落盘时的 updatedAt」当基线，后端发现磁盘更新就回 409
 * stale_write——本窗口这次改动只留在本机兜底副本里，绝不清、绝不静默重试。
 */
describe('自动保存的跨标签页写覆盖', () => {
  const puts: { id: string; base: string | null; rev: string | null }[] = []
  const errors: { id: string; reason: string }[] = []
  const gate: (() => void)[] = []
  /** 下一批 PUT 是否被后端当作过期写挡下 */
  let stale = false

  const conflictFetch = (async (url: unknown, init?: RequestInit) => {
    const m = String(url).match(/\/api\/autosave\/([^/?]+)/)
    if (m && init?.method === 'PUT') {
      const id = decodeURIComponent(m[1])
      const q = new URL(String(url), 'http://t').searchParams
      puts.push({ id, base: q.get('base'), rev: q.get('base_revision') })
      await new Promise<void>((r) => gate.push(r))
      if (stale) {
        return new Response(JSON.stringify({ code: 'stale_write', theirs: 999 }), {
          status: 409,
        })
      }
      diskSlots.set(id, String(init.body))
      return new Response('{"ok":true,"saved_at":1,"revision":"rNEW"}', { status: 200 })
    }
    return baseFetch(url as RequestInfo, init)
  }) as typeof fetch

  const releaseNext = async () => {
    gate.shift()?.()
    await tick()
  }
  const drain = async () => {
    // 先让在途的微任务跑完：每份文档第一次落盘前会先 GET 一次确认磁盘状况
    // （ensureDiskKnown），那一下不经 gate，PUT 要等它回来才发出去。
    await tick()
    while (gate.length) await releaseNext()
  }
  const slot = (id: string) => localStorage.getItem(`tavotto.autosave.${id}`)
  const onError = (ev: Event) => {
    errors.push((ev as CustomEvent<{ id: string; reason: string }>).detail)
  }

  beforeEach(async () => {
    globalThis.fetch = conflictFetch
    stale = false
    localStorage.clear()
    diskSlots.clear()
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_cc_setup')
    await drain()
    puts.length = 0
    errors.length = 0
    diskSlots.clear()
    localStorage.clear()
    window.addEventListener('tavotto:autosave-error', onError)
  })

  afterEach(async () => {
    stale = false
    await drain() // 别把在途请求漏给下一个用例（diskBusy 是模块级的）
    window.removeEventListener('tavotto:autosave-error', onError)
    globalThis.fetch = baseFetch
  })

  /** 空文档不触发落盘（flushAutosave 判 'empty'），要落盘就得有内容 */
  const seeded = (updatedAt: number) => {
    const pd = emptyProject()
    pd.canvases[0].objects = [text('t0', 'seed')]
    pd.updatedAt = updatedAt
    return pd
  }

  it('读档时以磁盘那份的 updatedAt 为基线，写成功后推进', async () => {
    const s = () => useDocumentStore.getState()
    // 磁盘上已有一份（另一个标签页存的），updatedAt = 4242
    diskSlots.set('d_base', JSON.stringify(seeded(4242)))

    const pd = (await readAutosaveDoc('d_base')).doc!
    expect(pd.updatedAt).toBe(4242)
    await s().switchDocument(pd, 'd_base') // 切进去会立刻落一次盘
    await drain()
    // 两个基线都带上：updatedAt 管跨标签页，内容 hash 管编辑器外的改动
    expect(puts[0]).toMatchObject({ id: 'd_base', base: '4242' })
    expect(puts[0].rev).toBeTruthy()

    const firstWritten = JSON.parse(diskSlots.get('d_base')!).updatedAt as number
    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    flushAutosave()
    await drain()
    // 写成功后基线推进到刚落盘的那一版，下一次带的就是它
    expect(puts[1]).toMatchObject({ id: 'd_base', base: String(firstWritten), rev: 'rNEW' })
  })

  it('首次写不带基线：后端无从校验，兼容旧路径', async () => {
    const s = () => useDocumentStore.getState()
    await s().switchDocument(emptyProject(), 'd_fresh')
    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    flushAutosave()
    await drain()
    // 没有 updatedAt 基线，但**有**修订号基线：`absent` = 「我读过，磁盘上没有」。
    // 少了它，两个标签页同时新建同一份文档时后写的那个会整份盖掉先写的。
    expect(puts[0]).toEqual({ id: 'd_fresh', base: null, rev: 'absent' })
  })

  it('409 stale_write：兜底副本留着、报 stale、队列不死锁', async () => {
    const s = () => useDocumentStore.getState()
    await s().switchDocument(emptyProject(), 'd_stale')
    await drain()
    puts.length = 0
    errors.length = 0

    stale = true
    s().commit(literal('本窗口改一笔'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    expect(flushAutosave()).toBe('saved') // 在途
    s().commit(literal('再改一笔'), (d) => {
      d.objects.push(text('t2', 'B'))
    })
    flushAutosave() // 排队
    await tick()
    expect(puts).toHaveLength(1)

    await releaseNext() // 第一次被 409 挡下
    expect(errors).toEqual([{ id: 'd_stale', reason: 'stale' }])
    // 本机兜底副本绝不能清：磁盘上没有这份改动，清了就真丢了
    expect(slot('d_stale')).not.toBeNull()
    // 冲突未决 → 排在队列里的那一份**不再往磁盘上撞**。撞也只会再 409 一次，
    // 而每撞一次就多一条"保存失败"，用户以为自己遇到了四个问题。
    // 内容一个字节没丢：它在本机副本里等裁决。
    expect(puts).toHaveLength(1)
    expect(s().saveState).toBe('conflict')
    expect(s().saveIssue).toMatchObject({ kind: 'stale', docId: 'd_stale' })
    expect(diskSlots.has('d_stale')).toBe(false) // 磁盘上对方那份没被覆盖

    // 冲突期间继续编辑：状态不被顶掉，本机副本继续更新，磁盘一次都不碰
    s().commit(literal('冲突期间还在改'), (d) => {
      d.objects.push(text('t3', 'C'))
    })
    flushAutosave()
    await tick()
    expect(s().saveState).toBe('conflict')
    expect(puts).toHaveLength(1)
    expect(JSON.parse(slot('d_stale')!).canvases[0].objects).toHaveLength(3)

    // 写盘链路没被这次冲突堵死：换个文档照样落盘
    stale = false
    await s().switchDocument(emptyProject(), 'd_after')
    s().commit(literal('新文档改一笔'), (d) => {
      d.objects.push(text('t3', 'C'))
    })
    flushAutosave()
    await drain()
    expect(diskSlots.has('d_after')).toBe(true)
  })

  it('普通写盘失败仍报 io，与 stale 分开', async () => {
    const s = () => useDocumentStore.getState()
    await s().switchDocument(emptyProject(), 'd_io')
    await drain()
    errors.length = 0

    const prev = globalThis.fetch
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      if (String(url).includes('/api/autosave/') && init?.method === 'PUT') {
        return new Response('{"error":"磁盘满了"}', { status: 500 })
      }
      return baseFetch(url as RequestInfo, init)
    }) as typeof fetch
    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    flushAutosave()
    await tick()
    globalThis.fetch = prev

    expect(errors).toEqual([{ id: 'd_io', reason: 'io' }])
    expect(slot('d_io')).not.toBeNull()
  })
})

describe('遥测 document_saved / recovery_action（ADR 0041）', () => {
  const telemetry: { event: string; properties: Record<string, unknown> }[] = []
  let putStatus = 200

  const recordingFetch = (async (url: unknown, init?: RequestInit) => {
    if (String(url).includes('/api/telemetry/event') && init?.method === 'POST') {
      telemetry.push(JSON.parse(String(init.body)))
      return new Response('{"accepted":true}', { status: 200 })
    }
    if (putStatus !== 200 && /\/api\/autosave\//.test(String(url)) && init?.method === 'PUT') {
      return new Response(JSON.stringify({ error: 'x', code: 'stale_write', revision: 'r-other' }), {
        status: putStatus,
      })
    }
    return baseFetchImpl(url as RequestInfo, init)
  }) as typeof fetch

  beforeEach(async () => {
    globalThis.fetch = recordingFetch
    putStatus = 200
    await reset()
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_tel')
    await tick()
    telemetry.length = 0
    setTelemetryEnabled(true)
  })
  afterEach(() => {
    setTelemetryEnabled(false)
    globalThis.fetch = baseFetchImpl
  })

  const saved = () => telemetry.filter((t) => t.event === 'document_saved').map((t) => t.properties)

  it('自动保存写盘成功：trigger=autosave outcome=ok，没有文档名与修订号', async () => {
    useDocumentStore.getState().commit(literal('A'), (d) => {
      d.objects.push(text('t1', 'A'))
    })
    expect(flushAutosave()).toBe('saved')
    await tick()
    expect(saved()).toEqual([{ trigger: 'autosave', outcome: 'ok' }])
    expect(JSON.stringify(telemetry)).not.toContain('d_tel')
  })

  it('手动保存：trigger=manual', async () => {
    useDocumentStore.getState().commit(literal('B'), (d) => {
      d.objects.push(text('t2', 'B'))
    })
    await saveNow()
    await tick()
    expect(saved()).toEqual([{ trigger: 'manual', outcome: 'ok' }])
  })

  it('409 过期写：outcome=conflict（不是 failed）', async () => {
    putStatus = 409
    useDocumentStore.getState().commit(literal('C'), (d) => {
      d.objects.push(text('t3', 'C'))
    })
    flushAutosave()
    await tick()
    expect(saved()).toEqual([{ trigger: 'autosave', outcome: 'conflict' }])
  })

  it('恢复横幅：恢复 → restore；保留主版本 → keep_main', async () => {
    const pd = { ...emptyProject(), updatedAt: 5 }
    diskSlots.set('d_tel', JSON.stringify(emptyProject()))
    localStorage.setItem('tavotto.recovery.d_tel', JSON.stringify(pd))
    const { notice } = await readAutosaveDoc('d_tel')
    expect(notice?.kind).toBe('recovery')
    useDocumentStore.setState({ docNotice: notice })
    expect(recoverLocalCopy()).toBe(true)
    localStorage.setItem('tavotto.recovery.d_tel', JSON.stringify(pd))
    useDocumentStore.setState({ docNotice: notice })
    discardLocalCopy()
    await tick()
    expect(telemetry.filter((t) => t.event === 'recovery_action').map((t) => t.properties)).toEqual([
      { action: 'restore' },
      { action: 'keep_main' },
    ])
  })

  it('没同意：写盘照样成功，一个字节不发', async () => {
    setTelemetryEnabled(false)
    useDocumentStore.getState().commit(literal('D'), (d) => {
      d.objects.push(text('t4', 'D'))
    })
    expect(flushAutosave()).toBe('saved')
    await tick()
    expect(telemetry).toEqual([])
  })
})


describe('Autosave SVG snapshot gaps stay silent', () => {
  beforeEach(reset)
  afterEach(() => { globalThis.fetch = baseFetchImpl })

  it('records nothing in the store and never emits a save-error event', async () => {
    let warnings = ['source.pdf']
    globalThis.fetch = (async (url, init) => {
      const res = await baseFetchImpl(url, init)
      if (init?.method === 'PUT' && res.ok) {
        return new Response(JSON.stringify({ ...await res.json(), svg_snapshot_warnings: warnings }))
      }
      return res
    }) as typeof fetch
    const errors: Event[] = []
    const onError = (event: Event) => errors.push(event)
    window.addEventListener('tavotto:autosave-error', onError)
    try {
      useDocumentStore.getState().commit(literal('text'), (d) => { d.objects.push(text('svg', 'SVG')) })
      await saveNow()
      expect(useDocumentStore.getState().saveState).toBe('saved')
      expect('svgSnapshotWarnings' in useDocumentStore.getState()).toBe(false)
      warnings = []
      await saveNow()
      expect(useDocumentStore.getState().saveState).toBe('saved')
      expect(errors).toEqual([])
    } finally {
      window.removeEventListener('tavotto:autosave-error', onError)
    }
  })
})
