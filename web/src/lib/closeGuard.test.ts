/**
 * 关窗询问闸的前端一半（issue #223）。
 *
 * 这里量的是**答复**：壳问一句「能关吗」，六个保存状态各该答什么，用户点了
 * 三选一里的哪个之后窗口该不该关。壳那一半（拦 / 看门狗 / 代号）在
 * `src-tauri/src/main.rs` 的 `CloseGate` 单测里，两侧的词汇表由
 * `tests/test_desktop_close_guard.py` 比对。
 *
 * **jsdom 里 `isDesktop()` 恒假**，所以 `resolveDesktopCloseRequest` 必须换成
 * 假的——不换的话它会一路 return false，而这些用例断言的正是「答了什么」，
 * 换句话说不换就全是恒真的。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emptyProject } from '@/types/document'
import { oldProject } from '@/test/oldProject'
import { PROJECT_CENTERING_OVERRIDE } from '@/lib/textBoxCentering'
import type { PanelObject, ProjectDocument, TextObject } from '@/types/document'
import { literal } from '@/i18n'
import type { PanelInfo } from '@/lib/api'
import { REDRAW_FRAME_OVERRIDE } from '@/lib/scriptedBitmaps'
import * as api from '@/lib/api'
import { autoRedrawPdfOriginals, redrawPdfOriginalsWithScript } from '@/store/actions'
import { useRenderStore } from '@/store/renderStore'
import { useAssetStore } from '@/store/assetStore'
import { registerGesture } from '@/store/gestureCoordinator'
import { ENSURE_TIMEOUT_MS, pdfFactsKey, usePdfFontFacts } from '@/store/pdfFontFacts'
import { applyDerivedUpdate, resumeAutosave, saveNow, startAutosave, suspendAutosaveFor, useDocumentStore } from '@/store/documentStore'
import { answerCloseRequest, beginCloseRedraw, beginCloseRequest } from './closeGuard'

/** 前端答给壳的每一句都记在这里 */
const said: string[] = []

vi.mock('@/lib/desktop', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./desktop')>()),
  resolveDesktopCloseRequest: (d: string) => {
    said.push(d)
    return Promise.resolve(true)
  },
}))

const text = (id: string): TextObject => ({
  id, type: 'text', text: 'x', sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
})

const seeded = (make = emptyProject): ProjectDocument => {
  const pd = make()
  pd.canvases[0].objects = [text('t0')]
  pd.updatedAt = 1
  return pd
}

const s = () => useDocumentStore.getState()
const tick = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve()
}

/**
 * 等换文档那一次快照**真的落完**（含它回来的 `afterWriteOk`）。
 *
 * `switchDocument` 换进来就 `flushAutosave()` 一次，那次 PUT 没回来之前往下走的话，
 * 它会在**后面某个用例的断言窗口里**才落地：`puts` 多出一条 `d_close`，`afterWriteOk`
 * 还会把用例刚设的 `saveState` 推成 `saved`（冲突那条因此被判成「没有未保存的工作」而放行关窗）。
 * 本机靠固定 12 次微任务轮询碰巧躲过去——轮询次数不是屏障。
 */
const settleInitialSnapshot = async () => {
  await vi.waitFor(() => expect(s().saveState).toBe('saved'))
  await tick()
}

/* 假磁盘：只需要「写得进 / 写不进」两档 */
let putOk = true
const puts: string[] = []
const fakeFetch = (async (url: unknown, init?: RequestInit) => {
  const raw = String(url)
  const m = raw.match(/\/api\/autosave\/([^/?]+)/)
  if (!m) return new Response('{}', { status: 404 })
  if (init?.method === 'PUT') {
    puts.push(decodeURIComponent(m[1]))
    return putOk
      ? new Response('{"ok":true,"saved_at":1,"revision":"r1"}', { status: 200 })
      : new Response('{"error":"disk full"}', { status: 500 })
  }
  if (init?.method === 'DELETE') return new Response('{"ok":true}', { status: 200 })
  return new Response('{}', { status: 404 })
}) as typeof fetch

beforeEach(async () => {
  globalThis.fetch = fakeFetch
  said.length = 0
  puts.length = 0
  putOk = true
  localStorage.clear()
  await s().switchDocument(seeded(), 'd_close')
  await settleInitialSnapshot()
  puts.length = 0
})

afterEach(async () => {
  await tick()
  localStorage.clear()
})

describe('壳问「能关吗」', () => {
  it.each(['clean', 'saved'] as const)('%s：不弹框，直接答「关」', async (state) => {
    useDocumentStore.setState({ saveState: state })
    expect(await beginCloseRequest()).toBe(false)
    expect(said).toEqual(['close'])
  })

  // ADR 0024 的关闭保护正是这四档；与 `beforeunload` 共用 `hasUnsavedWork`，
  // 两处各写一份判据的结果会是「刷新会拦、关窗不拦」。
  it.each(['dirty', 'saving', 'save_error', 'conflict'] as const)(
    '%s：先接手（hold），再让调用方弹三选一',
    async (state) => {
      useDocumentStore.setState({ saveState: state })
      expect(await beginCloseRequest()).toBe(true)
      expect(said).toEqual(['hold'])
    },
  )
})

describe('关窗期间的输入和异步工作', () => {
  it.each(['rich-text', 'rich-source', 'gesture'] as const)('先接住尚未提交的 %s，再判断能不能关窗', async mode => {
    const stop = startAutosave()
    const field = document.createElement('textarea')
    const finalize = vi.fn(() => s().commit(literal('finish'), d => { d.name = '最后一个输入' }))
    const unregister = mode === 'gesture' ? registerGesture(finalize) : undefined
    if (mode !== 'gesture') {
      field.setAttribute('data-' + mode, '')
      document.body.append(field)
      field.addEventListener('blur', finalize)
      field.focus()
    }
    try {
      expect(s().saveState).toBe('saved')
      const asked = await beginCloseRequest()
      expect.soft(said).toEqual(['hold'])
      expect.soft(asked).toBe(true)
      expect(finalize).toHaveBeenCalledTimes(1)
      expect(await answerCloseRequest('save')).toBe('closing')
      expect(said).toEqual(['hold', 'close'])
      expect(s().doc.name).toBe('最后一个输入')
      expect(puts).toEqual(['d_close'])
    } finally {
      unregister?.()
      field.removeEventListener('blur', finalize)
      field.remove()
      stop()
    }
  })

  it.each(['timeout', 'firstError', 'anotherLoad', 'transaction', 'cancel', 'discard', 'stale', 'two'] as const)(
    '等待只属于点击保存时的本次重画，结束释放订阅（%s）',
    async mode => {
      useDocumentStore.setState({ saveState: 'dirty' })
      vi.useFakeTimers()
      const one = beginCloseRedraw(() => mode !== 'stale')
      const two = beginCloseRedraw(() => mode === 'two')
      try {
        const initial = vi.getTimerCount()
        if (mode === 'firstError') putOk = false
        const start = performance.now()
        const closing = answerCloseRequest(mode === 'discard' || mode === 'cancel' ? mode : 'save')
        const wait = ['timeout', 'anotherLoad', 'transaction', 'two'].includes(mode)
        await vi.waitFor(() => {
          if (wait) expect(one.job.listeners.size).toBe(1)
          else expect(said).toHaveLength(1)
        })
        if (wait) expect(said).toEqual([])
        expect(two.job.listeners.size).toBe(mode === 'two' ? 1 : 0)
        if (mode === 'timeout') {
          await vi.advanceTimersByTimeAsync(ENSURE_TIMEOUT_MS - (performance.now() - start) - 1)
          expect(said).toEqual([])
          await vi.advanceTimersByTimeAsync(1)
        }
        if (mode === 'anotherLoad') useDocumentStore.setState({ loadSeq: s().loadSeq + 1 })
        if (mode === 'transaction') {
          s().beginTxn(literal('edit'))
          one.finish()
        }
        if (mode === 'two') {
          one.finish()
          await tick()
          expect(said).toEqual([])
          two.finish()
        }
        const close = mode === 'discard' || mode === 'stale' || mode === 'two'
        expect(await closing).toBe(close ? 'closing' : 'stay')
        expect(one.job.listeners.size + two.job.listeners.size).toBe(0)
        one.finish()
        two.finish()
        await tick()
        expect(said).toEqual([close ? 'close' : 'cancel'])
        expect(puts).toEqual(mode === 'discard' || mode === 'cancel' ? [] : ['d_close'])
        if (mode === 'timeout') expect(vi.getTimerCount()).toBe(initial)
      } finally {
        one.finish()
        two.finish()
        if (s().txn) s().endTxn({ discard: true })
        vi.useRealTimers()
      }
    },
  )
})

describe('三选一的答复', () => {
  it('取消：窗口留着，壳收到 cancel', async () => {
    useDocumentStore.setState({ saveState: 'dirty' })
    expect(await answerCloseRequest('cancel')).toBe('stay')
    expect(said).toEqual(['cancel'])
    expect(puts).toEqual([])
  })

  it('保存框打开后写入被挂起，不借上一次的 saved 放行', async () => {
    const stop = startAutosave()
    try {
      s().commit(literal('edit'), d => { d.name = '保存前' })
      expect(await beginCloseRequest()).toBe(true)
      // 用户还没回答时，先前的普通自动保存已完成，之后分叉暂时挂起了原稿写入。
      await saveNow()
      expect(puts).toEqual(['d_close'])
      suspendAutosaveFor(s().documentId)
      s().commit(literal('edit'), d => { d.name = '挂起中收到的修改' })
      expect(s().doc.name).toBe('挂起中收到的修改')
      expect(s().saveState).toBe('saved')
      expect(await answerCloseRequest('save')).toBe('stay')
      expect(said).toEqual(['hold', 'cancel'])
      expect(puts).toEqual(['d_close'])
      resumeAutosave()
      expect(await answerCloseRequest('save')).toBe('closing')
      expect(puts).toEqual(['d_close', 'd_close'])
    } finally {
      resumeAutosave()
      stop()
    }
  })

  it('不保存：直接关，一次磁盘都不碰', async () => {
    useDocumentStore.setState({ saveState: 'dirty' })
    expect(await answerCloseRequest('discard')).toBe('closing')
    expect(said).toEqual(['close'])
    expect(puts).toEqual([])
  })

  it.each(['receipt', 'changed-again', 'derived', 'second-canvas'] as const)(
    '关窗等待期间合并已落盘的图形快照（%s）',
    async mode => {
      const panel: PanelObject = {
        id: 'source', type: 'panel', fileId: 'one.pdf', fileKind: 'pdf', figureFrame: 1,
        nativeW: 80, nativeH: 60, x: 0, y: 0, w: 80, h: 60,
        overrides: [{ gid: 'axes_0.title', prop: 'fontsize', value: 14 }, PROJECT_CENTERING_OVERRIDE],
      }
      const snapshot = {
        version: 1, sourceId: panel.fileId, patchHash: 'hash', receiptId: 'receipt', snapshotId: 'saved',
      }
      const stop = startAutosave()
      let calls = 0
      let anotherSave: ReturnType<typeof saveNow> | undefined
      s().commit(literal('title'), d => { d.objects.push(panel) })
      const original = s()
      globalThis.fetch = (async (url, init) => {
        if (init?.method !== 'PUT') return fakeFetch(url, init)
        calls++
        if (calls === 1 && mode !== 'receipt') {
          if (mode === 'changed-again') s().commit(literal('later input'), d => { d.name = 'changed' })
          if (mode === 'derived') applyDerivedUpdate({ doc: { ...s().doc, name: 'derived' } })
          if (mode === 'second-canvas') s().addCanvas()
          // 即使后来的普通写入也报 saved，先前那次选择仍不能替新编辑关窗。
          anotherSave = saveNow()
        }
        return new Response(JSON.stringify({
          ok: true, saved_at: calls, revision: 'r' + calls, figure_snapshots: { source: snapshot },
        }))
      }) as typeof fetch
      try {
        const outcome = await answerCloseRequest('save')
        await anotherSave
        expect(s().saveState).toBe('saved')
        expect(calls).toBe(mode === 'receipt' ? 1 : 2)
        expect(s().snapshotSeq).toBeGreaterThan(original.snapshotSeq)
        const saved = s().buildProject().canvases[0].objects.find(o => o.id === panel.id) as PanelObject
        expect(saved.figureSnapshot).toEqual(snapshot)
        expect(saved.overrides).toEqual(panel.overrides)
        expect(outcome).toBe(mode === 'receipt' ? 'closing' : 'stay')
        expect(said).toEqual(mode === 'receipt' ? ['close'] : ['cancel'])
      } finally {
        stop()
        globalThis.fetch = fakeFetch
      }
    },
  )

  it('一笔保存依次补入 PDF 快照和图表来源，两个回执都不算新编辑', async () => {
    const source = {
      schema: 1, sourceId: 'plot.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 20, sceneDigest: 'b'.repeat(64),
    }
    const pdf: PanelObject = {
      id: 'p', type: 'panel', fileId: 'one.pdf', fileKind: 'pdf', figureFrame: 1,
      nativeW: 20, nativeH: 10, x: 0, y: 0, w: 20, h: 10, overrides: [],
    }
    const chart: PanelObject = {
      ...pdf, id: 'chart', fileId: source.sourceId, fileKind: 'svg', x: 30,
      chart: { model: { scene_digest: source.sceneDigest }, binding: {} } as PanelObject['chart'],
    }
    const stop = startAutosave()
    s().commit(literal('panels'), d => { d.objects.push(pdf, chart) })
    const original = s()
    const snapshot = { version: 1, sourceId: pdf.fileId, patchHash: 'hash', receiptId: 'receipt', snapshotId: 'saved' }
    globalThis.fetch = (async (url, init) => {
      if (init?.method !== 'PUT') return fakeFetch(url, init)
      return new Response(JSON.stringify({
        ok: true, saved_at: 2, revision: 'r2', figure_snapshots: { p: snapshot },
        chart_sources: [{
          canvas_index: 0, object_index: 2, canvas_id: original.activeCanvasId, panel_id: chart.id, chart_source: source,
        }],
      }))
    }) as typeof fetch
    try {
      const outcome = await answerCloseRequest('save')
      expect(s().snapshotSeq).toBe(original.snapshotSeq + 2)
      expect((s().doc.objects[1] as PanelObject).figureSnapshot).toEqual(snapshot)
      expect((s().doc.objects[2] as PanelObject).chartSource).toEqual(source)
      expect(s().past).toBe(original.past)
      expect(outcome).toBe('closing')
      expect(said).toEqual(['close'])
    } finally {
      stop()
      globalThis.fetch = fakeFetch
    }
  })

  it('保存：真写进磁盘之后才关', async () => {
    useDocumentStore.setState({ saveState: 'dirty' })
    expect(await answerCloseRequest('save')).toBe('closing')
    expect(puts).toEqual(['d_close'])
    expect(said).toEqual(['close'])
  })

  /**
   * 这条是整扇闸最要紧的一位：**存不成就不能关**。
   * 存不成还照关，用户按下的那个「保存」就成了一句谎话——他以为存好了，
   * 磁盘上留着的是旧的那份，而窗口已经没了。
   */
  it('保存失败（写盘 500）：窗口留着，壳收到 cancel', async () => {
    putOk = false
    useDocumentStore.setState({ saveState: 'dirty' })
    expect(await answerCloseRequest('save')).toBe('stay')
    expect(puts).toEqual(['d_close'])
    expect(s().saveState).toBe('save_error')
    expect(said).toEqual(['cancel'])
  })

  /**
   * 冲突未决时 `flushAutosave` **根本不往磁盘上写**（磁盘那份已经不是我以为
   * 的那份）。所以「保存」在这一档是个不可能成功的动作，绝不能因为它「没报错」
   * 就把窗口关掉。
   */
  it('冲突未决时点保存：不写磁盘，也不关窗', async () => {
    useDocumentStore.setState({ saveState: 'conflict' })
    expect(await answerCloseRequest('save')).toBe('stay')
    expect(puts).toEqual([])
    expect(said).toEqual(['cancel'])
  })
})

describe.each([
  { kind: '新项目', make: emptyProject, expected: [REDRAW_FRAME_OVERRIDE, PROJECT_CENTERING_OVERRIDE] },
  { kind: '旧项目', make: oldProject, expected: [REDRAW_FRAME_OVERRIDE] },
])('$kind 保存并关闭遇到后台 PDF 重画', ({ make, expected }) => {
  beforeEach(async () => {
    await s().switchDocument(seeded(make), 'd_close_redraw')
    await settleInitialSnapshot()
    puts.length = 0
  })

  it.each(['amend', 'commit', 'secondError', 'edit', 'duringSecond', 'trialFailed', 'cancelTrial'] as const)(
    '先收到原件写入回执，再收到后台自动重画（%s）',
    async mode => {
      const fileId = 'late.pdf'
      const panel: PanelObject = {
        id: 'late', fileId, fileKind: 'pdf', script: 'figure.py', type: 'panel', figureFrame: 1,
        nativeW: 120, nativeH: 80, x: 10, y: 10, w: 60, h: 40, overrides: [],
      }
      useRenderStore.getState().clear()
      usePdfFontFacts.getState().clear()
      useAssetStore.setState({ byId: { [fileId]: { id: fileId, kind: 'pdf', mtime: 1, script: 'figure.py' } as PanelInfo } })
      const key = pdfFactsKey(fileId)!
      usePdfFontFacts.setState({ byKey: { [key]: { id: fileId, readable: true, type3: true, missing_glyphs: false, not_embedded: false } } })
      const stop = startAutosave()
      const payloads: PanelObject[] = []
      const edit = () => s().commit(literal('edit'), d => { d.name = 'later user edit' })
      s().commit(literal('panel'), d => { d.objects.push(panel) })
      const openedEntry = mode === 'commit' ? undefined : s().past.at(-1)
      const response = {
        rev: 1, svg: '<svg/>', manifest: { size_mm: [120, 80], elements: [{ gid: 't', glyphs_missing: [] }] },
      } as unknown as api.EngineRenderResponse
      let release!: () => void
      const gate = new Promise<void>(resolve => { release = resolve })
      const render = vi.spyOn(api, 'engineRender').mockResolvedValueOnce(response).mockImplementationOnce(async () => {
        await gate
        if (mode === 'trialFailed') throw new Error('controlled trial failure')
        return { ...response, rev: 2 }
      })
      globalThis.fetch = (async (url, init) => {
        if (init?.method === 'PUT' && String(url).includes('/api/autosave/')) {
          const pd: ProjectDocument = JSON.parse(String(init.body))
          payloads.push(pd.canvases[0].objects.find(o => o.id === 'late') as PanelObject)
          if (payloads.length === 2 && mode === 'duringSecond') edit()
          if (payloads.length === 2 && mode === 'secondError') putOk = false
        }
        return fakeFetch(url, init)
      }) as typeof fetch
      try {
        await useRenderStore.getState().render(fileId, [])
        const trial = autoRedrawPdfOriginals([panel.id], { openedEntry })
        await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(2))
        expect(render.mock.calls[1][1]).toEqual(expected)
        expect(render.mock.calls[1][2]?.includeFigureExecution).toBe(true)
        const closing = answerCloseRequest('save')
        await vi.waitFor(() => expect(s().saveState).toBe('saved'))
        await tick()
        const early = [...said]
        expect(payloads.map(p => p.overrides)).toEqual([[]])
        if (mode === 'edit') edit()
        if (mode === 'cancelTrial') useRenderStore.getState().clear()
        release()
        await trial
        const result = await closing
        const followup = !['edit', 'trialFailed', 'cancelTrial'].includes(mode)
        const closes = !['secondError', 'edit', 'duringSecond'].includes(mode)
        expect.soft(early).toEqual([])
        expect.soft(payloads.map(p => p.overrides)).toEqual(followup ? [[], expected] : [[]])
        expect.soft((s().doc.objects.find(o => o.id === 'late') as PanelObject).overrides).toEqual(followup ? expected : [])
        expect.soft(result).toBe(closes ? 'closing' : 'stay')
        expect.soft(said).toEqual([closes ? 'close' : 'cancel'])
        if (mode === 'secondError') expect(s().saveState).toBe('save_error')
        if (mode === 'edit' || mode === 'duringSecond') expect(s().doc.name).toBe('later user edit')
        expect(render).toHaveBeenCalledTimes(2)
      } finally {
        release()
        stop()
        render.mockRestore()
        globalThis.fetch = fakeFetch
        useRenderStore.getState().clear()
      }
    },
  )

  it.each(['amend', 'commit', 'firstError', 'secondError', 'newEdit', 'duringSecond', 'manual'] as const)(
    '原始 PUT 已经发出时重画落地（%s）',
    async (mode) => {
      const fileId = 'late.pdf'
      const panel: PanelObject = {
        id: 'late', fileId, fileKind: 'pdf', script: 'figure.py', type: 'panel', figureFrame: 1,
        nativeW: 120, nativeH: 80, x: 10, y: 10, w: 60, h: 40, overrides: [],
      }
      useAssetStore.setState({ byId: { [fileId]: { id: fileId, kind: 'pdf', mtime: 1, script: 'figure.py' } as PanelInfo } })
      const key = pdfFactsKey(fileId)!
      usePdfFontFacts.setState({ byKey: { [key]: { id: fileId, readable: true, type3: true, missing_glyphs: false, not_embedded: false } } })
      const stop = startAutosave()
      const payloads: PanelObject[] = []
      const name = s().doc.name
      const edit = () => s().commit(literal('edit'), (d) => { d.name = name + ' edited' })
      s().commit(literal('panel'), (d) => { d.objects.push(panel) })
      const openedEntry = mode === 'commit' ? undefined : s().past.at(-1)
      globalThis.fetch = (async (url, init) => {
        if (init?.method !== 'PUT') return fakeFetch(url, init)
        const body: ProjectDocument = JSON.parse(String(init.body))
        payloads.push(body.canvases[0].objects.find(o => o.id === 'late') as PanelObject)
        if (payloads.length === 1) {
          redrawPdfOriginalsWithScript(['late'], { auto: mode !== 'manual', openedEntry })
          if (mode === 'newEdit') edit()
        }
        if (payloads.length === 2 && mode === 'duringSecond') edit()
        putOk = !(mode === 'firstError' && payloads.length === 1 || mode === 'secondError' && payloads.length === 2)
        return fakeFetch(url, init)
      }) as typeof fetch
      try {
        const result = await answerCloseRequest('save')
        const closes = mode === 'amend' || mode === 'commit'
        const followup = closes || mode === 'secondError' || mode === 'duringSecond'
        expect((s().doc.objects.find(o => o.id === 'late') as PanelObject).overrides).toEqual(expected)
        expect(payloads[0].overrides).toEqual([])
        expect(payloads).toHaveLength(followup ? 2 : 1)
        if (followup) expect(payloads[1].overrides).toEqual(expected)
        expect(result).toBe(closes ? 'closing' : 'stay')
        expect(said).toEqual([closes ? 'close' : 'cancel'])
        if (mode.endsWith('Error')) expect(s().saveState).toBe('save_error')
        if (mode === 'newEdit' || mode === 'duringSecond') {
          expect(s().doc.name).toBe(name + ' edited')
          expect(s().saveState).toBe('dirty')
        }
      } finally {
        globalThis.fetch = fakeFetch
        stop()
      }
    },
  )
})
