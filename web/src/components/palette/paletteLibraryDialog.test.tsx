/** 自建配色对话框（ADR 0210 修订 2026-12-24）：识别 → 保存 → 交回选择器；失败留在原处；管理里改与删 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { ProfileRecord } from '@/lib/api'
import { usePaletteLibrary } from '@/store/paletteLibraryStore'
import { useProfileStore } from '@/store/profileStore'
import { queryAtMostOne, requireOne } from '@/test/requireOne'
import { PaletteLibraryDialog } from './PaletteLibraryDialog'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const record = (over: Partial<ProfileRecord> = {}): ProfileRecord =>
  ({ id: 'p1', kind: 'palette', revision: 1, display_name: '旧名', data: { use: 'colormap', colors: ['#000000', '#ffffff'], discrete: false }, ...over }) as ProfileRecord

let root: Root
const one = <T extends Element = HTMLElement>(sel: string) => requireOne<T>(document.body, sel)
const colorsBox = () => one<HTMLTextAreaElement>('[data-palette-colors]')
const status = () => one('[data-palette-status]').textContent
const saveButton = () => one<HTMLButtonElement>('[data-palette-save]')
const type = (el: HTMLInputElement | HTMLTextAreaElement, v: string) =>
  act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, v)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
const click = (el: HTMLElement) => act(async () => el.click())

const original = useProfileStore.getState()
beforeEach(async () => {
  root = createRoot(document.body.appendChild(document.createElement('div')))
  await act(async () => root.render(<TooltipProvider><PaletteLibraryDialog /></TooltipProvider>))
})
afterEach(async () => {
  await act(async () => {
    usePaletteLibrary.getState().close()
    root.unmount()
  })
  document.body.innerHTML = ''
  useProfileStore.setState({ ...original, palettes: [], error: null })
})

describe('新建', () => {
  it('粘贴 → 说出识别到几种 → 保存并用上，对话框关掉', async () => {
    const create = vi.fn(async (_k: string, name: string, data: unknown) => record({ display_name: name, data: data as ProfileRecord['data'] }))
    useProfileStore.setState({ create: create as never })
    const onCreated = vi.fn()
    await act(async () => usePaletteLibrary.getState().open({ use: 'colormap', view: 'new', onCreated }))
    expect(saveButton().disabled).toBe(true)
    expect(one('[role="dialog"]').textContent).toContain('取消')
    await type(colorsBox(), '#000')
    expect(saveButton().disabled).toBe(true)
    await type(colorsBox(), 'c("#000000", "#FF0000", "#FFFFFF")')
    expect(status()).toContain('3')
    await click(saveButton())
    expect(create).toHaveBeenCalledWith('palette', '我的配色', { use: 'colormap', colors: ['#000000', '#ff0000', '#ffffff'], discrete: false })
    expect(onCreated).toHaveBeenCalledOnce()
    expect(queryAtMostOne(document.body, '[data-palette-save]')).toBeNull()
  })

  it('存不进去：对话框留着、说原因、填的内容还在', async () => {
    useProfileStore.setState({
      create: (async () => {
        useProfileStore.setState({ error: { code: 'x', message: '磁盘已满' } })
        return null
      }) as never,
    })
    const onCreated = vi.fn()
    await act(async () => usePaletteLibrary.getState().open({ use: 'categorical', view: 'new', onCreated }))
    await type(colorsBox(), '#000000 #ffffff')
    await click(saveButton())
    expect(document.body.textContent).toContain('磁盘已满')
    expect(colorsBox().value).toBe('#000000 #ffffff')
    expect(onCreated).not.toHaveBeenCalled()
  })

  it('读不出颜色的文件：说出文件名，不清掉已经填的', async () => {
    await act(async () => usePaletteLibrary.getState().open({ use: 'colormap', view: 'new' }))
    await type(colorsBox(), '#000000 #ffffff')
    const input = one<HTMLInputElement>('input[type="file"]')
    Object.defineProperty(input, 'files', { value: [new File(['hello'], 'notes.txt')], configurable: true })
    await act(async () => {
      input.dispatchEvent(new Event('change', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 20))
    })
    expect(status()).toContain('notes.txt')
    expect(colorsBox().value).toBe('#000000 #ffffff')
  })
})

describe('管理', () => {
  it('只列这一种用途的；改颜色与改名都存；删除那一条', async () => {
    const save = vi.fn(async () => record({ revision: 2 }))
    const rename = vi.fn(async () => record({ revision: 3, display_name: '新名' }))
    const remove = vi.fn(async () => true)
    useProfileStore.setState({
      palettes: [record(), record({ id: 'p2', data: { use: 'categorical', colors: ['#000000', '#111111'], discrete: false } })],
      save: save as never, rename: rename as never, remove: remove as never,
    })
    await act(async () => usePaletteLibrary.getState().open({ use: 'colormap', view: 'manage' }))
    const rows = [...document.querySelectorAll<HTMLElement>('[data-palette-record]')]
    expect(rows.map((r) => r.dataset.paletteRecord)).toEqual(['p1'])
    const [edit] = [...rows[0].querySelectorAll('button')]
    await click(edit)
    await type(one<HTMLInputElement>('input:not([type="file"])'), '新名')
    await click(saveButton())
    expect(save).toHaveBeenCalledWith('palette', 'p1', { use: 'colormap', colors: ['#000000', '#ffffff'], discrete: false })
    expect(rename).toHaveBeenCalledWith('palette', 'p1', '新名')
    one('[data-palette-record="p1"]')
    await click([...one('[data-palette-record="p1"]').querySelectorAll('button')][1])
    expect(remove).toHaveBeenCalledWith('palette', 'p1')
  })
})
