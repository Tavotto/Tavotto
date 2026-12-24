/** 配色库（ADR 0210 修订 2026-12-24）：从现在的颜色起步 → 改 / 粘贴 → 保存并用上；失败留在原处；库里点一下就用、能改能删能撤销 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { ProfileRecord } from '@/lib/api'
import { usePaletteLibrary, type PaletteLibraryRequest } from '@/store/paletteLibraryStore'
import { useProfileStore } from '@/store/profileStore'
import { queryAtMostOne, requireOne } from '@/test/requireOne'
import { PaletteLibraryDialog } from './PaletteLibraryDialog'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const record = (over: Partial<ProfileRecord> = {}): ProfileRecord =>
  ({ id: 'p1', kind: 'palette', revision: 1, display_name: '旧名', data: { use: 'colormap', colors: ['#000000', '#ffffff'], discrete: false }, ...over }) as ProfileRecord

let root: Root
const one = <T extends Element = HTMLElement>(sel: string) => requireOne<T>(document.body, sel)
const codeBox = () => one<HTMLInputElement>('[data-palette-colors]')
const dots = () => [...document.querySelectorAll<HTMLInputElement>('[data-palette-dot-edit] input')]
const dotColors = () => dots().map((d) => d.value)
const saveButton = () => one<HTMLButtonElement>('[data-palette-save]')
const show = (over: Partial<PaletteLibraryRequest> = {}) =>
  act(async () => usePaletteLibrary.getState().show({ use: 'colormap', view: 'new', groups: [], current: null, onPick: vi.fn(), ...over }))
const paste = (el: HTMLElement, text: string) =>
  act(async () => {
    const e = new Event('paste', { bubbles: true, cancelable: true })
    Object.assign(e, { clipboardData: { getData: () => text } })
    el.dispatchEvent(e)
  })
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
  it('从图上现在的颜色起步；粘贴整套换掉；保存后交回去用上，对话框关掉', async () => {
    const create = vi.fn(async (_k: string, name: string, data: unknown) => record({ display_name: name, data: data as ProfileRecord['data'] }))
    useProfileStore.setState({ create: create as never, palettes: [record({ display_name: '我的配色' })] })
    const onPick = vi.fn()
    await show({ seed: { colors: ['#000000', '#444444', '#888888'] }, onPick })
    expect(dotColors()).toEqual(['#000000', '#444444', '#888888'])
    // 一行一个颜色：单行框会吃掉换行，读的是剪贴板原文
    await paste(codeBox(), '0 0 0\n255 0 0\n255 255 255')
    expect(dotColors()).toEqual(['#000000', '#ff0000', '#ffffff'])
    await click(saveButton())
    expect(create).toHaveBeenCalledWith('palette', '我的配色 2', { use: 'colormap', colors: ['#000000', '#ff0000', '#ffffff'], discrete: false })
    expect(onPick).toHaveBeenCalledOnce()
    expect(usePaletteLibrary.getState().open).toBe(false)
  })

  it('粘进来的配色写明了分段：粘贴与直接保存两条路都按分段存', async () => {
    const create = vi.fn(async (_k: string, _n: string, _d: unknown) => record())
    useProfileStore.setState({ create: create as never })
    const json = JSON.stringify({ data: { colors: ['#000000', '#ffffff'], discrete: true } })
    const want = { use: 'colormap', colors: ['#000000', '#ffffff'], discrete: true }
    await show()
    await paste(codeBox(), json)
    await click(saveButton())
    expect(create).toHaveBeenLastCalledWith('palette', '我的配色', want)
    await show()
    await type(codeBox(), json)
    await click(saveButton())
    expect(create).toHaveBeenLastCalledWith('palette', '我的配色', want)
  })

  it('256 级的色图起步只取五个颜色；改一颗、去掉一颗、反转都进保存的内容', async () => {
    const create = vi.fn(async () => record())
    useProfileStore.setState({ create: create as never })
    await show({ seed: { colors: Array.from({ length: 256 }, (_, i) => `#0000${i.toString(16).padStart(2, '0')}`) } })
    expect(dotColors()).toEqual(['#000000', '#000040', '#000080', '#0000bf', '#0000ff'])
    await type(dots()[1], '#ff0000')
    await act(async () => dots()[4].dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true })))
    await click(one('[data-palette-reverse]'))
    await click(saveButton())
    expect(create).toHaveBeenCalledWith('palette', '我的配色', { use: 'colormap', colors: ['#0000bf', '#000080', '#ff0000', '#000000'], discrete: false })
  })

  it('加号里就是将要加上的颜色：停上去色带先演给看，点了加的正是它', async () => {
    await show({ use: 'categorical', seed: { colors: ['#33658a', '#e07a5f'] } })
    const add = () => one('[data-palette-add]')
    const promised = add().dataset.paletteAdd
    await act(async () => add().dispatchEvent(new MouseEvent('pointerover', { bubbles: true })))
    expect(queryAtMostOne(document.body, '[data-palette-preview]')).not.toBeNull()
    expect(dotColors()).toHaveLength(2)
    await click(add())
    expect(dotColors()).toEqual(['#33658a', '#e07a5f', promised])
    expect(queryAtMostOne(document.body, '[data-palette-preview]')).toBeNull()
    expect(add().dataset.paletteAdd).not.toBe(promised)
  })

  it('色号敲在框里没按回车就保存：一起存；认不出的停下说明，不悄悄丢掉', async () => {
    const create = vi.fn(async () => record())
    useProfileStore.setState({ create: create as never })
    await show({ use: 'categorical', seed: { colors: ['#000000', '#111111'] } })
    await type(codeBox(), 'hello')
    await click(saveButton())
    expect(one('[data-palette-status]').textContent).toContain('未能识别')
    expect(create).not.toHaveBeenCalled()
    await type(codeBox(), '#222222')
    await click(saveButton())
    expect(create).toHaveBeenCalledWith('palette', '我的配色', { use: 'categorical', colors: ['#000000', '#111111', '#222222'], discrete: false })
  })

  it('存不进去：对话框留着、说原因、颜色还在', async () => {
    useProfileStore.setState({
      create: (async () => {
        useProfileStore.setState({ error: { code: 'x', message: '磁盘已满' } })
        return null
      }) as never,
    })
    const onPick = vi.fn()
    await show({ use: 'categorical', seed: { colors: ['#000000', '#ffffff'] }, onPick })
    await click(saveButton())
    expect(document.body.textContent).toContain('磁盘已满')
    expect(dotColors()).toEqual(['#000000', '#ffffff'])
    expect(onPick).not.toHaveBeenCalled()
  })

  it('读不出颜色的文件：说出文件名，不动已有的颜色', async () => {
    await show({ seed: { colors: ['#000000', '#ffffff'] } })
    const input = one<HTMLInputElement>('input[type="file"]')
    Object.defineProperty(input, 'files', { value: [new File(['hello'], 'notes.txt')], configurable: true })
    await act(async () => {
      input.dispatchEvent(new Event('change', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 20))
    })
    expect(one('[data-palette-status]').textContent).toContain('notes.txt')
    expect(dotColors()).toEqual(['#000000', '#ffffff'])
  })
})

describe('配色库', () => {
  const buttons = (id: string) => [...one(`[data-palette-record="${id}"]`).querySelectorAll('button')]

  it('点一张现成的就用上并关掉；现在用着的那张标着', async () => {
    const onPick = vi.fn()
    const items = [{ key: 'a', name: 'A', colors: ['#000000', '#ffffff'] }, { key: 'b', name: 'B', colors: ['#111111', '#222222'] }]
    await show({ view: 'browse', groups: [{ label: '连续', items }], current: 'a', onPick })
    expect(one('[data-palette-card="A"] button').getAttribute('aria-pressed')).toBe('true')
    expect(one('[data-palette-card="B"] button').getAttribute('aria-pressed')).toBe('false')
    await click(one('[data-palette-card="B"] button'))
    expect(onPick).toHaveBeenCalledWith(items[1])
    expect(usePaletteLibrary.getState().open).toBe(false)
  })

  it('只列这一种用途的；改颜色与改名都存，存完回到库里', async () => {
    const save = vi.fn(async () => record({ revision: 2 }))
    const rename = vi.fn(async () => record({ revision: 3, display_name: '新名' }))
    useProfileStore.setState({
      palettes: [record(), record({ id: 'p2', data: { use: 'categorical', colors: ['#000000', '#111111'], discrete: false } })],
      save: save as never, rename: rename as never,
    })
    await show({ view: 'browse' })
    expect(queryAtMostOne(document.body, '[data-palette-record="p2"]')).toBeNull()
    await click(buttons('p1')[1])
    await type(one<HTMLInputElement>('[data-palette-name-input]'), '新名')
    await click(saveButton())
    expect(save).toHaveBeenCalledWith('palette', 'p1', { use: 'colormap', colors: ['#000000', '#ffffff'], discrete: false })
    expect(rename).toHaveBeenCalledWith('palette', 'p1', '新名')
    one('[data-palette-record="p1"]')
  })

  it('删除后可以撤销：原来的名字与颜色一起回来', async () => {
    const remove = vi.fn(async () => true)
    const create = vi.fn(async () => record())
    useProfileStore.setState({ palettes: [record()], remove: remove as never, create: create as never })
    await show({ view: 'browse' })
    await click(buttons('p1')[2])
    expect(remove).toHaveBeenCalledWith('palette', 'p1')
    await click(one('[data-palette-restore]'))
    expect(create).toHaveBeenCalledWith('palette', '旧名', record().data)
    expect(queryAtMostOne(document.body, '[data-palette-restore]')).toBeNull()
  })
})
