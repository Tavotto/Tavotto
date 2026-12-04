/**
 * 应用级退出前冲刷的前端一半（2026-12-04）。
 *
 * 量的是**防抖窗口里那最后一笔编辑的去向**与**答给壳的话**：壳那一半（拦 / 两条看门狗 / 代号）
 * 在 `src-tauri/src/main.rs` 的 `QuitGate` 单测里，两侧词汇表由 `tests/test_desktop_close_guard.py` 比对。
 *
 * jsdom 里 `isDesktop()` 恒假，`resolveDesktopQuitRequest` 必须换成假的——不换的话它一路
 * return false，「答了什么」的断言全是恒真的。答每一句时顺手抄一份本机副本，用来钉顺序：
 * 答 `hold` 之前本机副本就必须已经是最新的。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { CanvasData, TextObject } from '@/types/document'
import { canvasToDoc } from '@/types/document'
import { startAutosave, useDocumentStore } from '@/store/documentStore'
import { registerGesture, resetGestureCoordinator } from '@/store/gestureCoordinator'
import { answerQuitRequest } from './quitGuard'

const DOC_ID = 'd_quit'
const slotKey = `tavotto.autosave.${DOC_ID}`

/** 答给壳的每一句，连同答那一刻本机副本里那个文字对象的 x */
const said: { decision: string; localX: number | null }[] = []

const localX = (): number | null => {
  const raw = localStorage.getItem(slotKey)
  if (!raw) return null
  const pd = JSON.parse(raw) as { canvases: { objects: TextObject[] }[] }
  return pd.canvases[0].objects[0].x
}

vi.mock('@/lib/desktop', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./desktop')>()),
  resolveDesktopQuitRequest: (decision: string) => {
    said.push({ decision, localX: localX() })
    return Promise.resolve(true)
  },
}))

/* 假磁盘：写得进 / 写不进 / 挂住不回 */
let putMode: 'ok' | 'fail' | 'hang' = 'ok'
const puts: number[] = []
/** 每笔 PUT 里那个文字对象的正文 */
const putTexts: string[] = []
globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
  const m = String(url).match(/\/api\/autosave\/([^/?]+)/)
  if (!m || init?.method !== 'PUT') return new Response('{}', { status: 404 })
  const pd = JSON.parse(String(init.body)) as { canvases?: { objects: TextObject[] }[] }
  puts.push(pd.canvases?.[0]?.objects[0]?.x ?? -1)
  putTexts.push(pd.canvases?.[0]?.objects[0]?.text ?? '')
  if (putMode === 'hang') return new Promise<Response>(() => {})
  return putMode === 'ok'
    ? new Response('{"ok":true,"saved_at":1,"revision":"r1"}', { status: 200 })
    : new Response('{"error":"disk full"}', { status: 500 })
}) as typeof fetch

const text = (): TextObject => ({
  id: 't0', type: 'text', text: 'x', sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
})

function seed(): void {
  const canvas: CanvasData = {
    id: 'c1', name: 'Fig 1', page: { w: 150, h: 100 }, objects: [text()], guides: [],
  }
  useDocumentStore.setState({
    doc: canvasToDoc(canvas),
    documentId: DOC_ID,
    projectMeta: { id: 'p1', name: 'proj', createdAt: 1 },
    canvases: [canvas],
    activeCanvasId: 'c1',
    openTabs: ['c1'],
    canvasSessions: {},
    past: [],
    future: [],
    txn: null,
    dirty: false,
    saveState: 'clean',
    saveIssue: null,
    // 换一份文档而不是编辑：不升代次的话订阅会把装载当成一次编辑
    loadSeq: useDocumentStore.getState().loadSeq + 1,
  })
}

const s = () => useDocumentStore.getState()

/** 防抖窗口里的最后一笔：改完立刻退出，1 s 的防抖计时器还没到点 */
const editInDebounceWindow = (x: number) =>
  s().commit(literal('挪一下'), (d) => {
    d.objects[0].x = x
  })

let stopAutosave: () => void

beforeEach(() => {
  said.length = 0
  puts.length = 0
  putTexts.length = 0
  putMode = 'ok'
  localStorage.clear()
  seed()
  stopAutosave = startAutosave()
})

afterEach(() => {
  stopAutosave()
  localStorage.clear()
  resetGestureCoordinator()
  document.body.innerHTML = ''
})

/** 与 `canvas/TextView.tsx` 同形：打字只记在暂存里，失焦（onBlur）或手势收尾器才整段提交成一条历史 */
const commitText = (text: string) =>
  s().commit(literal('改文字'), (d) => {
    const o = d.objects[0]
    if (o.type === 'text') o.text = text
  })

describe('⌘Q：防抖窗口里的最后一次编辑', () => {
  it('先同步写本机副本，再答 hold，等磁盘写完，再答 done', async () => {
    editInDebounceWindow(42)
    expect(localX()).toBeNull()
    await answerQuitRequest()
    expect(said.map((x) => x.decision)).toEqual(['hold', 'done'])
    // 答 hold 那一刻本机副本已经是最新的（下次启动能恢复的那一份）
    expect(said[0].localX).toBe(42)
    // 磁盘那笔在答 done 之前写进去了
    expect(puts).toEqual([42])
    expect(s().saveState).toBe('saved')
  })

  it('写盘失败：照样答 done（退出不许卡住），本机副本留着最新的那份', async () => {
    putMode = 'fail'
    editInDebounceWindow(7)
    await answerQuitRequest()
    expect(said.map((x) => x.decision)).toEqual(['hold', 'done'])
    expect(said[0].localX).toBe(7)
    expect(puts).toEqual([7])
    expect(s().saveState).toBe('save_error')
    // 写盘没成，本机副本不会被删掉：下次启动由崩溃恢复接手
    expect(localX()).toBe(7)
  })

  it('没有改动：照样答 hold / done，但一个字节都不写（不改写项目、不留本机副本）', async () => {
    await answerQuitRequest()
    expect(said.map((x) => x.decision)).toEqual(['hold', 'done'])
    expect(puts).toEqual([])
    expect(localX()).toBeNull()
  })

  it('防抖那笔已经存完：退出时一个字节都不写（防抖句柄到点即清，不再算待写）', async () => {
    editInDebounceWindow(5)
    await vi.waitFor(() => expect(s().saveState).toBe('saved'), { timeout: 3000 })
    const before = puts.length
    const local = localStorage.getItem('tavotto.autosave.d_quit')
    await answerQuitRequest()
    expect(said.map((x) => x.decision)).toEqual(['hold', 'done'])
    expect(puts.length).toBe(before)
    expect(localStorage.getItem('tavotto.autosave.d_quit')).toBe(local)
  })

  it('正在画布上打字（焦点还在编辑器里）就退出：落盘的是新文字', async () => {
    let pending: string | null = null
    const editor = document.createElement('div')
    editor.setAttribute('data-rich-text', '')
    editor.contentEditable = 'true'
    editor.tabIndex = 0
    editor.addEventListener('blur', () => {
      if (pending !== null) commitText(pending)
      pending = null
    })
    document.body.appendChild(editor)
    editor.focus()
    expect(document.activeElement).toBe(editor)
    pending = '新文字'
    await answerQuitRequest()
    expect(said.map((x) => x.decision)).toEqual(['hold', 'done'])
    expect(putTexts).toEqual(['新文字'])
  })

  it('编辑器已失焦但手势还开着（收尾器才提交）就退出：落盘的是新文字', async () => {
    let pending: string | null = '收尾器里的字'
    registerGesture(() => {
      if (pending !== null) commitText(pending)
      pending = null
    })
    await answerQuitRequest()
    expect(said.map((x) => x.decision)).toEqual(['hold', 'done'])
    expect(putTexts).toEqual(['收尾器里的字'])
  })

  // 放最后：挂住的那笔留在模块级的写盘队列里，排在它后面的用例的 whenIdle 都会被它拖住
  it('写盘挂住不回：到前端自己的上限就答 done，不等壳的看门狗', async () => {
    putMode = 'hang'
    editInDebounceWindow(9)
    const t0 = Date.now()
    await answerQuitRequest(30)
    expect(Date.now() - t0).toBeLessThan(2000)
    expect(said.map((x) => x.decision)).toEqual(['hold', 'done'])
    expect(said[0].localX).toBe(9)
  })
})
