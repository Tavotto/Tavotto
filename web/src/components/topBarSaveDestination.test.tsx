/**
 * 顶栏说清「存到哪」（ADR 0096）：保存状态的 tooltip 写明去向，绑定的项目文件落后
 * 时排版名旁边亮一颗圆点。
 *
 * 2026-11-27（ADR 0211 第二期 PR 3）起分两档：后端开着「自动保存写进项目」（`autosave_into_project: true`，默认）= **始终保存**，
 * 状态里没有「未存进项目」、没有空心环，⌘S 是起名字；后端关了它（应急回退，`project.autosave_into_project` 缺省 / false）
 * 且开着项目时，仍是改造前的几句——下面凡 `project: { open: true, id }` 不带开关的用例钉的是这一档。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/store/actions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/actions')>()),
  runStatusSave: vi.fn(async () => {}),
}))
import { runStatusSave } from '@/store/actions'
import { literal } from '@/i18n'
import { setCurrentProjectId } from '@/lib/session'
import { emptyProject, type TextObject } from '@/types/document'
import { setProjectFile, startAutosave, useDocumentStore } from '@/store/documentStore'
import { useProjectStore } from '@/store/projectStore'
import { DocumentMenu, SaveStateLabel } from './TopBar'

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
let stopAutosave: () => void
let host: HTMLDivElement

async function render() {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <>
        <DocumentMenu />
        <SaveStateLabel />
      </>,
    )
  })
}

const label = () => host.querySelector<HTMLElement>('[data-save-destination]')!
/** 当前那句话（同一格里还叠着给宽度占位的几句，不可见，见 topBarSaveLabel.test） */
const saveText = () => host.querySelector<HTMLElement>('[data-save-text]')!
const dot = () => host.querySelector('[data-project-file-dirty]')

beforeEach(async () => {
  localStorage.clear()
  // 自动保存槽位一律写成功：这里量的是顶栏怎么说，不是写盘本身
  globalThis.fetch = (async (_u: unknown, init?: RequestInit) =>
    init?.method === 'PUT'
      ? new Response('{"ok":true,"saved_at":1,"revision":"r0"}')
      : new Response('{}', { status: 404 })) as typeof fetch
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_topbar')
  await new Promise((r) => setTimeout(r, 10))
  stopAutosave = startAutosave()
  useDocumentStore.getState().silent((d) => {
    d.objects.push(text)
  })
  useDocumentStore.setState({ saveState: 'clean' })
})

afterEach(async () => {
  stopAutosave()
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  setCurrentProjectId(null)
  useProjectStore.setState({ project: null })
  useDocumentStore.setState({ projectFolderMissingFor: null, projectWriteFailedDoc: null })
  vi.mocked(runStatusSave).mockClear()
})

describe('保存去向', () => {
  it('没开项目：字只说「已保存」，「在本机」交给 data-save-destination 与 tooltip', async () => {
    await render()
    expect(label().dataset.saveDestination).toBe('local')
    expect(saveText().textContent).toBe('已保存')
    expect(label().title).toContain('已保存在本机')
    // 读屏也要知道在本机：按钮带上整句 tooltip
    expect(host.querySelector('[data-save-button]')!.getAttribute('aria-description')).toContain('已保存在本机')
    expect(label().title).toContain('命名当前排版')
    expect(dot()).toBeNull()
  })

  it('开着项目但没绑定：tooltip 说只在本机、⌘S 存进项目', async () => {
    setCurrentProjectId('p1')
    useProjectStore.setState({ project: { open: true, id: 'p1' } })
    await render()
    expect(label().dataset.saveDestination).toBe('local')
    expect(label().title).toContain('还没有存进项目')
  })

  it('绑定且最新：「已保存到项目」，tooltip 给出 tavottofile 里的相对路径', async () => {
    setCurrentProjectId('p1')
    useProjectStore.setState({ project: { open: true, id: 'p1' } })
    setProjectFile({ projectId: 'p1', name: 'A', file: 'tavottofile/A.json', revision: 'r', dirty: false })
    await render()
    expect(label().dataset.saveDestination).toBe('project')
    expect(saveText().textContent).toBe('已保存到项目')
    expect(label().title).toContain('已保存到项目：tavottofile/A.json')
    expect(dot()).toBeNull()
  })

  it('绑定且有改动没存进项目：圆点亮、文字与 tooltip 都说项目里那份落后', async () => {
    setCurrentProjectId('p1')
    useProjectStore.setState({ project: { open: true, id: 'p1' } })
    setProjectFile({ projectId: 'p1', name: 'A', file: 'tavottofile/A.json', revision: 'r', dirty: false })
    await render()
    await act(async () => {
      useDocumentStore.getState().commit(literal('改'), (d) => {
        d.objects[0].x = 5
      })
    })
    expect(dot()).not.toBeNull()
    expect(dot()!.getAttribute('aria-label')).toContain('tavottofile/A.json')
    expect(label().title).toContain('有未保存的改动')
  })

  it('别的项目的绑定在这里不显示成「已保存到项目」', async () => {
    setCurrentProjectId('p2')
    useProjectStore.setState({ project: { open: true, id: 'p2' } })
    setProjectFile({ projectId: 'p1', name: 'A', file: 'tavottofile/A.json', revision: 'r', dirty: true })
    await render()
    expect(label().dataset.saveDestination).toBe('local')
    expect(dot()).toBeNull()
  })
})

describe('项目文件夹不在原位（B4）', () => {
  it('绑定且最新也不说「已保存到项目」：顶栏落到「项目文件夹不在原位」，自动展开说明与「重新选择文件夹」', async () => {
    setCurrentProjectId('p1')
    useProjectStore.setState({ project: { open: true, id: 'p1', autosave_into_project: true, writable: true } })
    setProjectFile({ projectId: 'p1', name: 'A', file: 'tavottofile/A.json', revision: 'r', dirty: false })
    useDocumentStore.setState({ projectFolderMissingFor: 'p1' })
    await render()
    expect(label().dataset.docIssue).toBe('folder_missing')
    expect(label().textContent).toContain('项目文件夹不在原位')
    expect(label().textContent).not.toContain('已保存到项目')
    // 说明块自动展开（会丢编辑的那一档，与「保存失败」同级）：一句话 + 一个动作
    const action = document.body.querySelector<HTMLButtonElement>('[data-folder-missing-action]')
    expect(action?.textContent).toBe('重新选择文件夹')
  })

  it('别的项目的标记不算数；换到别的项目后自己熄灭', async () => {
    setCurrentProjectId('p2')
    useProjectStore.setState({ project: { open: true, id: 'p2', autosave_into_project: true, writable: true } })
    useDocumentStore.setState({ projectFolderMissingFor: 'p1' })
    await render()
    expect(label().dataset.docIssue).toBeUndefined()
    useDocumentStore.setState({ projectFolderMissingFor: null })
  })
})

describe('始终保存：状态里没有「未存进项目」（PR 3）', () => {
  const on = (id = 'p1') => useProjectStore.setState({ project: { open: true, id, autosave_into_project: true, writable: true } })
  const button = () => host.querySelector<HTMLButtonElement>('[data-save-button]')!

  it('开着项目、还没写成过项目文件：落定在本机，不说「未存进项目」；tooltip 说 ⌘S 起名字', async () => {
    setCurrentProjectId('p1')
    on()
    await render()
    expect(label().dataset.saveDestination).toBe('local')
    expect(saveText().textContent).toMatch(/^已(于 .+ )?保存$/)
    expect(label().title).toContain('已保存在本机')
    expect(label().title).toContain('命名当前排版')
    expect(label().title).not.toContain('存进项目')
  })

  it('绑定了：落定永远是「已保存到项目」，途中编辑不再变「未存进项目」、没有空心环；芯片可点（= 冲刷，不弹命名框）', async () => {
    setCurrentProjectId('p1')
    on()
    setProjectFile({ projectId: 'p1', name: 'A', file: 'tavottofile/A.json', revision: 'r', dirty: false })
    await render()
    await act(async () => {
      useDocumentStore.getState().commit(literal('改'), (d) => {
        d.objects[0].x = 5
      })
    })
    expect(saveText().textContent).not.toBe('未存进项目')
    expect(dot()).toBeNull()
    expect(label().title).toContain('命名当前排版')
    expect(button().getAttribute('aria-disabled')).toBeNull()
    await act(async () => button().click())
    expect(runStatusSave).toHaveBeenCalledTimes(1)
  })

  it('写进项目连着失败：落到现有的「保存失败」档（带重试）；写成就恢复', async () => {
    setCurrentProjectId('p1')
    on()
    await render()
    await act(async () => useDocumentStore.setState({ projectWriteFailedDoc: { docId: 'd_topbar', projectId: 'p1', file: null, base: '' } }))
    const pill = host.querySelector<HTMLElement>('[data-doc-status-pill="save_error"]')
    expect(pill?.textContent).toBe('保存失败')
    await act(async () => {
      setCurrentProjectId('p2')
      on('p2')
      setProjectFile({ projectId: 'p2', name: 'A', file: 'tavottofile/A.json', revision: 'v1', dirty: false })
    })
    expect(host.querySelector('[data-doc-status-pill]')).toBeNull()
    await act(async () => {
      setCurrentProjectId('p1')
      on()
      setProjectFile(null)
      useDocumentStore.setState({ projectWriteFailedDoc: null })
    })
    expect(host.querySelector('[data-doc-status-pill]')).toBeNull()
    expect(label().dataset.saveDestination).toBe('local')
    expect(saveText().textContent).toMatch(/^已(于 .+ )?保存$/)
  })
})

describe('保存芯片是按钮：点击 = ⌘S（2026-10-22）', () => {
  const button = () => host.querySelector<HTMLButtonElement>('[data-save-button]')!

  it('开着项目但没绑定：字说「未存进项目」，点击走 runStatusSave（那里弹「存进项目」）', async () => {
    setCurrentProjectId('p1')
    useProjectStore.setState({ project: { open: true, id: 'p1' } })
    await render()
    expect(saveText().textContent).toBe('未存进项目')
    expect(button().getAttribute('aria-disabled')).toBeNull()
    await act(async () => button().click())
    expect(runStatusSave).toHaveBeenCalledTimes(1)
  })

  it('没开项目、已落定：字说「已保存」，状态只报告、没有事可做（aria-disabled）', async () => {
    await render()
    expect(button().getAttribute('aria-disabled')).toBe('true')
    await act(async () => button().click())
    expect(runStatusSave).not.toHaveBeenCalled()
  })

  it('绑定且最新：aria-disabled，点击无副作用', async () => {
    setCurrentProjectId('p1')
    useProjectStore.setState({ project: { open: true, id: 'p1' } })
    setProjectFile({ projectId: 'p1', name: 'A', file: 'tavottofile/A.json', revision: 'r', dirty: false })
    await render()
    expect(button().getAttribute('aria-disabled')).toBe('true')
    await act(async () => button().click())
    expect(runStatusSave).not.toHaveBeenCalled()
  })

  it('绑定且有改动：可点，点击写回项目文件', async () => {
    setCurrentProjectId('p1')
    useProjectStore.setState({ project: { open: true, id: 'p1' } })
    setProjectFile({ projectId: 'p1', name: 'A', file: 'tavottofile/A.json', revision: 'r', dirty: true })
    await render()
    expect(saveText().textContent).toBe('未存进项目')
    await act(async () => button().click())
    expect(runStatusSave).toHaveBeenCalledTimes(1)
  })
})
