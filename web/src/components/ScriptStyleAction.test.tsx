/**
 * 「将样式写入 R 脚本」：排版有没存进项目的改动时，点击先由软件替用户存（与 ⌘S 同一条路），
 * 存成了才取预览；没存成才在对话框里报错；没有项目文件的新排版不静默起名（按钮仍置灰）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const binding = vi.hoisted(() => ({
  current: { name: 'fig', file: 'fig.json', revision: 'r1', dirty: true } as
    | { name: string; file: string; revision: string | null; dirty: boolean } | null,
}))
const saveLayout = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  previewFigureStyle: vi.fn(),
}))
vi.mock('@/store/actions', () => ({
  reloadEditedProjectLayout: vi.fn(),
  saveLayoutForScriptWrite: saveLayout,
}))
vi.mock('@/store/documentStore', () => ({
  activeProjectFile: () => binding.current,
  getWindowHold: () => false,
  saveNowWithResult: vi.fn(async () => ({ state: 'saved', wrote: true })),
  useDocumentStore: (select: (s: unknown) => unknown) => select({ projectFile: binding.current }),
}))
vi.mock('@/store/saveContext', () => ({
  captureSaveContext: () => ({ documentId: 'd', loadSeq: 1, pj: 'p', file: 'fig.json', moment: null }),
  stillCurrent: () => true,
}))

import { previewFigureStyle } from '@/lib/api'
import { ScriptStyleAction } from '@/components/ScriptStyleAction'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { i18n, t } from '@/i18n'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const preview = vi.mocked(previewFigureStyle)
const msg = (key: string) => t(`export.sourceStyle.${key}`, { ns: 'dialogs' })

let host: HTMLDivElement
let root: Root
const button = () => document.querySelector('[data-r-source-style]') as HTMLButtonElement
async function mount() {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<TooltipProvider><ScriptStyleAction visible available canvas="c" panel="p" /></TooltipProvider>)
  })
}

beforeEach(() => {
  binding.current = { name: 'fig', file: 'fig.json', revision: 'r1', dirty: true }
  saveLayout.mockReset()
  preview.mockReset()
  preview.mockResolvedValue({ token: 't', written: 1, skipped: [], diff: [], backups: [], checksums: [], script_abs: '/a.R', git: null } as never)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  await i18n.changeLanguage('zh-CN')
})

describe('写入脚本前自动保存排版', () => {
  it('有未保存改动时按钮可点；点击先保存，保存成功再取预览', async () => {
    saveLayout.mockImplementation(async () => {
      binding.current = { ...binding.current!, dirty: false }
      return true
    })
    await mount()
    expect(button().disabled).toBe(false)
    await act(async () => button().click())
    await act(async () => {})
    expect(saveLayout).toHaveBeenCalledTimes(1)
    expect(preview).toHaveBeenCalledTimes(1)
    expect(saveLayout.mock.invocationCallOrder[0]).toBeLessThan(preview.mock.invocationCallOrder[0])
  })

  it('保存失败：不取预览，对话框里显示错误', async () => {
    saveLayout.mockResolvedValue(false)
    await mount()
    await act(async () => button().click())
    await act(async () => {})
    expect(preview).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain(msg('saveFailed'))
  })

  it('没有改动时不再多存一次', async () => {
    binding.current = { ...binding.current!, dirty: false }
    await mount()
    await act(async () => button().click())
    await act(async () => {})
    expect(saveLayout).not.toHaveBeenCalled()
    expect(preview).toHaveBeenCalledTimes(1)
  })

  it('还没有项目文件的新排版：按钮置灰，不静默起名保存', async () => {
    binding.current = null
    await mount()
    expect(button().disabled).toBe(true)
    await act(async () => button().click())
    expect(saveLayout).not.toHaveBeenCalled()
    expect(preview).not.toHaveBeenCalled()
  })
})
