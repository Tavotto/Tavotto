/**
 * 顶栏保存状态的三条安静纪律（2026-10-07 审计 P0）。自动保存防抖 1 s，此前标签
 * 「有未保存修改 → 正在保存… → 已保存」每秒翻一轮、宽度跟着变（推邻居）、每轮都经
 * aria-live 播报一次。钉：
 *   1. 进行中的那两句持续满 `SAVE_PENDING_REVEAL_MS` 才说；快的一轮里一直是落定那句；
 *   2. 宽度占位：所有会轮到的那几句同格叠放，换状态时这一格里的句子集合不变；
 *   3. 读屏只在进入「保存失败 / 外部冲突」时播报；标签本身不 aria-live。
 *
 * 主语：显示的是哪一档认 `data-save-shown`，文字认 `data-save-text`，播报区认 `data-save-live`
 * ——都是 data 钩子，不认 role / class。像素级的「邻居不动」jsdom 量不到，由 e2e/topbar-narrow 管。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emptyProject, type TextObject } from '@/types/document'
import {
  resumeAutosave,
  suspendAutosaveFor,
  useDocumentStore,
  type SaveState,
} from '@/store/documentStore'
import { useProjectStore } from '@/store/projectStore'
import { setCurrentProjectId } from '@/lib/session'
import { useUiStore } from '@/store/uiStore'
import { SAVE_PENDING_REVEAL_MS, SaveStateLabel } from './TopBar'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const text: TextObject = {
  id: 't1', type: 'text', text: 'a', sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
}

let root: Root
let host: HTMLDivElement

const label = () => host.querySelector<HTMLElement>('[data-save-state]')!
const shown = () => label().dataset.saveShown
const visibleText = () => host.querySelector<HTMLElement>('[data-save-text]')!.textContent
const cell = () =>
  [...host.querySelector<HTMLElement>('[data-save-text]')!.parentElement!.children].map(
    (c) => c.textContent,
  )
const live = () => host.querySelector<HTMLElement>('[data-save-live]')!.textContent
const go = (saveState: SaveState) => act(() => useDocumentStore.setState({ saveState }))
const tick = (ms: number) => act(() => vi.advanceTimersByTime(ms))

beforeEach(async () => {
  localStorage.clear()
  globalThis.fetch = (async () => new Response('{}', { status: 404 })) as typeof fetch
  // 换文档前先挂起：每条用例都是同一个 id，换文档时会先把**上一条用例**留下的那份写盘
  suspendAutosaveFor('d_save_label')
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_save_label')
  useDocumentStore.getState().silent((d) => {
    d.objects.push(text)
  })
  // 这里只测标签怎么随 saveState 变，saveState 由用例手动推。真写盘必须关掉：fetch 一律 404，
  // 换文档后那一次真写盘必然失败，它的 save_error 什么时候回来取决于 Node 版本——
  // Node 22 落在断言之后（碰巧绿），Node 26 落在第一句断言之前，把手动推的 saved 改成 save_error
  suspendAutosaveFor('d_save_label')
  // 真实流程里 saved 总伴随着一次落盘时间（afterWriteOk）；「从没落过盘」另有用例
  useDocumentStore.setState({ saveState: 'saved', lastPersisted: Date.now() })
  vi.useFakeTimers()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  act(() => root.render(<SaveStateLabel />))
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  resumeAutosave()
  setCurrentProjectId(null)
  useDocumentStore.setState({ projectReadOnlyDoc: null })
})

describe('顶栏保存状态', () => {
  it('写不进项目（文件夹只读，ADR 0211 第二期）：落定那句换成一句灰字；别的文档的只读标记不影响这份', () => {
    expect(visibleText()).toBe('已保存')
    setCurrentProjectId('pj1')
    const target = { docId: useDocumentStore.getState().documentId, projectId: 'pj1', file: null, base: '' }
    act(() => useDocumentStore.setState({ projectReadOnlyDoc: { ...target, docId: 'another' } }))
    expect(visibleText()).toBe('已保存')
    act(() => useDocumentStore.setState({ projectReadOnlyDoc: { ...target, projectId: 'elsewhere' } }))
    expect(visibleText()).toBe('已保存')
    act(() => useDocumentStore.setState({ projectReadOnlyDoc: target }))
    expect(visibleText()).toBe('这个文件夹只读 · 修改存在本机')
    expect(label().getAttribute('title')).toContain('这个文件夹只读 · 修改存在本机')
    act(() => useDocumentStore.setState({ projectReadOnlyDoc: null }))
    expect(visibleText()).toBe('已保存')
  })

  it('自动保存撞上外部修改：只亮胶囊「别处有改动」、不弹对话框；点它 = ⌘S（写回绑定的文件，进冲突岔口）；绑定基线变了就熄灭', async () => {
    const urls: string[] = []
    globalThis.fetch = (async (u: unknown) => {
      urls.push(String(u))
      return new Response('{}', { status: 404 })
    }) as typeof fetch
    const id = useDocumentStore.getState().documentId
    const binding = { projectId: 'pj1', name: 'a', file: 'tavottofile/a.json', revision: 'old', dirty: false }
    const { setProjectFile } = await import('@/store/documentStore')
    setCurrentProjectId('pj1')
    act(() => {
      setProjectFile(binding, id)
      useDocumentStore.setState({ projectConflict: { docId: id, projectId: 'pj1', file: binding.file, base: 'old' } })
    })
    const pill = () => host.querySelector<HTMLButtonElement>('[data-doc-status-pill="project_conflict"]')
    expect(pill()?.textContent).toBe('别处有改动')
    expect(useUiStore.getState().layoutOpen, '不弹对话框').toBeFalsy()
    await act(async () => {
      pill()!.click()
    })
    expect(urls.some((u) => u.includes('/api/layouts/a'))).toBe(true)
    act(() => setProjectFile({ ...binding, revision: 'theirs' }, id))
    expect(pill()).toBeNull()
    // 不把绑定 / 项目认领漏给后面的用例
    act(() => {
      setProjectFile(null, id)
      useDocumentStore.setState({ projectConflict: null })
    })
    setCurrentProjectId(null)
  })

  it('整个项目文件夹不可写：同一句；后端没开「写进项目」时界面照旧', () => {
    const set = (project: Record<string, unknown> | null) => act(() => useProjectStore.setState({ project: project as never }))
    set({ open: true, id: 'p', writable: false })
    expect(visibleText()).toBe('已保存')
    set({ open: true, id: 'p', writable: false, autosave_into_project: true })
    expect(visibleText()).toBe('这个文件夹只读 · 修改存在本机')
    set({ open: true, id: 'p', writable: true, autosave_into_project: true })
    expect(visibleText()).toBe('已保存')
    set(null)
  })

  it('从没落过盘的新排版（Codex #821 P2）：第一次改动不等门槛，直接说进行中，不先声称「已保存」', () => {
    act(() => useDocumentStore.setState({ saveState: 'clean', lastPersisted: null }))
    go('dirty')
    expect(shown()).toBe('dirty')
    expect(visibleText()).not.toBe('已保存')
    go('saving')
    expect(shown()).toBe('saving')
    act(() => useDocumentStore.setState({ saveState: 'saved', lastPersisted: Date.now() }))
    expect(shown()).toBe('settled')
  })

  it('快的一轮（dirty → saving → saved 在门槛内走完）：一直是落定那句，不闪', () => {
    expect(shown()).toBe('settled')
    expect(visibleText()).toBe('已保存')
    go('dirty')
    tick(SAVE_PENDING_REVEAL_MS - 200)
    expect(shown()).toBe('settled')
    go('saving')
    tick(150)
    expect(shown(), 'dirty → saving 是连着的一段，计时不重来').toBe('settled')
    go('saved')
    tick(SAVE_PENDING_REVEAL_MS)
    expect(shown()).toBe('settled')
    expect(visibleText()).toBe('已保存')
  })

  it('慢的一轮：进行中满门槛才说，落定立刻回来', () => {
    go('dirty')
    tick(SAVE_PENDING_REVEAL_MS - 1)
    expect(shown()).toBe('settled')
    tick(1)
    expect(shown()).toBe('dirty')
    expect(visibleText()).toBe('有未保存修改')
    go('saving')
    expect(shown()).toBe('saving')
    expect(visibleText()).toBe('正在保存…')
    go('saved')
    expect(shown()).toBe('settled')
    expect(visibleText()).toBe('已保存')
  })

  it('宽度占位：无论哪一档，这一格里叠着的都是同样那几句', () => {
    const settledCell = [...cell()].sort()
    // 本机落定话的两种写法（saved 不带时间 / 快的一轮带上次落盘时间）都在占位里
    expect(settledCell.filter((c) => c != null && /^已(于 .+ )?保存$/.test(c))).toHaveLength(2)
    expect(settledCell).toEqual(expect.arrayContaining(['已保存', '有未保存修改', '正在保存…']))
    go('dirty')
    tick(SAVE_PENDING_REVEAL_MS)
    expect([...cell()].sort()).toEqual(settledCell)
    go('saving')
    expect([...cell()].sort()).toEqual(settledCell)
  })

  it('读屏只在出事时说：平常一轮播报区是空的，进入保存失败 / 冲突才有字', () => {
    expect(label().hasAttribute('aria-live'), '标签本身不再 aria-live').toBe(false)
    go('dirty')
    tick(SAVE_PENDING_REVEAL_MS)
    expect(live()).toBe('')
    go('saving')
    expect(live()).toBe('')
    go('save_error')
    expect(shown()).toBe('save_error')
    expect(live()).toBe('保存失败')
    go('conflict')
    expect(live()).toBe('别处有改动')
    go('saved')
    expect(live()).toBe('')
  })

  it('出错不等门槛：立刻说', () => {
    go('save_error')
    expect(visibleText()).toBe('保存失败')
  })
})
