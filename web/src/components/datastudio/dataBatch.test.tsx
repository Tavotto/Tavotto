/**
 * 一次选多份：数据抽屉清单里的多选（⌘ / Ctrl / Shift / 键盘 / Esc / 不可选的行）、已选卡片与各状态的行尾、纯平铺的对齐、底部淡出。多选浮层见 `dataBatchMenu.test.tsx`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { msg } from '@/i18n'
import type { AiDataFileEntry } from '@/lib/api'
import { fileRows, tableKey, type TableRef } from '@/lib/dataFigure'
import { DataList, type DataListMulti } from './DataList'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement
async function mount(ui: React.ReactNode) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{ui}</TooltipProvider>))
}
afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  document.body.innerHTML = ''
})
const q = <T extends Element = HTMLElement>(sel: string) => document.querySelector<T>(sel)
const qa = <T extends Element = HTMLElement>(sel: string) => [...document.querySelectorAll<T>(sel)]

const okT = (rows: number) => ({ status: 'ok' as const, code: null, delimiter: 'comma' as const, header_row: 1, columns: 2, rows })
const entries: AiDataFileEntry[] = [
  { path: 'a.csv', size: 1, table: okT(10) },
  { path: 'b.csv', size: 1, table: okT(20) },
  { path: 'bad.dat', size: 1, table: { status: 'unreadable', code: 'data_binary', delimiter: null, header_row: null, columns: null, rows: null, preview: [] } },
  { path: 'sub/d.csv', size: 1, table: okT(5) },
  { path: 'book.xlsx', size: 1, sheets: [{ name: 'P1', hidden: false, rows: 24, columns: 2, status: 'ok', code: null }, { name: 'P2', hidden: false, rows: 8, columns: 2, status: 'ok', code: null }] },
]

describe('数据抽屉：多选', () => {
  const onSelect = vi.fn()
  const m = { onToggle: vi.fn(), onRange: vi.fn(), onClear: vi.fn() }
  const mountList = (over: Partial<DataListMulti> = {}) =>
    mount(<DataList rows={fileRows(entries)} selected={null} overviews={{}} onSelect={onSelect} multi={{ selected: new Set(), rowStates: {}, ...m, ...over }} />)
  const row = (name: string) => qa('[data-studio-nav]').find((r) => r.textContent!.includes(name))!
  beforeEach(() => {
    for (const f of [onSelect, m.onToggle, m.onRange, m.onClear]) f.mockClear()
  })
  const click = (el: Element, init: MouseEventInit = {}) => act(async () => el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, ...init })))
  const key = (el: Element, k: string, init: KeyboardEventInit = {}) => {
    const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...init })
    act(() => void el.dispatchEvent(e))
    return e
  }

  it('⌘ / Ctrl + 点：加进 / 移出多选，不开临时标签；普通单击仍是原来的单击', async () => {
    await mountList()
    await click(row('a.csv'), { metaKey: true })
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'a.csv', sheet: null })
    await click(row('b.csv'), { ctrlKey: true })
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'b.csv', sheet: null })
    expect(onSelect).not.toHaveBeenCalled()
    await click(row('a.csv'))
    expect(onSelect).toHaveBeenCalledWith({ path: 'a.csv', sheet: null })
  })

  it('Shift + 点：选一段，按当前可见的表行顺序（不可选的行不在里面；收起的工作簿里的表不算）', async () => {
    await mountList()
    await click(row('b.csv'), { shiftKey: true })
    const [ref, visible] = m.onRange.mock.calls[0] as [TableRef, TableRef[]]
    expect(ref).toEqual({ path: 'b.csv', sheet: null })
    // 文件夹在前；bad.dat 不是表；book.xlsx 还没展开，它的工作表不算
    expect(visible.map((r) => r.path)).toEqual(['sub/d.csv', 'a.csv', 'b.csv'])
    // 展开工作簿之后，工作表行进入可见顺序，并且工作表行同样能 ⌘ 点
    await click(row('book.xlsx'))
    await click(row('P2'), { shiftKey: true })
    const [, visible2] = m.onRange.mock.calls[1] as [TableRef, TableRef[]]
    expect(visible2.map((r) => `${r.path}|${r.sheet ?? ''}`)).toEqual(['sub/d.csv|', 'a.csv|', 'b.csv|', 'book.xlsx|P1', 'book.xlsx|P2'])
    await click(row('P1'), { metaKey: true })
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'book.xlsx', sheet: 'P1' })
  })

  it('读不了的行不能进多选：⌘ / Shift 点它不加选、不选一段，而是当普通单击（单份流程说清原因），不是悄悄没反应；⌘ + 空格同', async () => {
    await mountList()
    await click(row('bad.dat'), { metaKey: true })
    expect(onSelect).toHaveBeenCalledTimes(1)
    await click(row('bad.dat'), { shiftKey: true })
    expect(onSelect).toHaveBeenCalledTimes(2)
    expect(onSelect).toHaveBeenLastCalledWith({ path: 'bad.dat', sheet: null }, true) // keep：不清已有的多选
    key(row('bad.dat'), ' ', { ctrlKey: true })
    expect(onSelect).toHaveBeenCalledTimes(3)
    expect(m.onToggle).not.toHaveBeenCalled()
    expect(m.onRange).not.toHaveBeenCalled()
    // 整批进行中也一样（不悄悄没反应）
    act(() => root.unmount())
    host.remove()
    await mountList({ running: true })
    await click(row('bad.dat'), { metaKey: true })
    expect(onSelect).toHaveBeenCalledTimes(4)
  })

  it('已选的行是白底卡片（surface 底 + 细描边、medium 字重，不是 selected 灰底 + 粗体），行尾行数换成对勾；没选的行仍是灰字行数；没有「＋」', async () => {
    await mountList({ pickMode: true, selected: new Set([tableKey({ path: 'b.csv', sheet: null })]) })
    const b = row('b.csv')
    expect(b.className).toContain('bg-surface')
    expect(b.className).toContain('inset-ring')
    expect(b.className).toContain('font-medium')
    expect(b.className).not.toContain('bg-selected')
    expect(b.className).not.toContain('font-semibold')
    expect(b.className).not.toContain('shadow')
    expect(b.querySelector('[data-studio-row-state=picked] svg')).not.toBeNull()
    expect(b.textContent).not.toMatch(/行/)
    const a = row('a.csv')
    expect(a.className).not.toContain('inset-ring')
    expect(a.textContent).toMatch(/10 行/)
    expect(qa('[data-studio-pick-toggle]')).toHaveLength(0)
    // 相邻两行都选上：各是各的卡片，行高与行间距（gap-0.5 在列表上）不变
    act(() => root.unmount())
    host.remove()
    await mountList({ pickMode: true, selected: new Set([tableKey({ path: 'a.csv', sheet: null }), tableKey({ path: 'b.csv', sheet: null })]) })
    expect(row('a.csv').className).toContain('h-7')
    expect(row('b.csv').className).toContain('h-7')
    expect(q('[role=tree]')!.className).toContain('gap-0.5')
  })

  it('aria：树是 aria-multiselectable；选中的行 aria-selected', async () => {
    await mountList({ selected: new Set([tableKey({ path: 'a.csv', sheet: null })]) })
    expect(q('[role=tree]')!.getAttribute('aria-multiselectable')).toBe('true')
    expect(row('a.csv').getAttribute('aria-selected')).toBe('true')
    expect(row('b.csv').getAttribute('aria-selected')).toBe('false')
  })

  it('键盘：焦点行上 ⌘ / Ctrl + 空格切换（只有表行）；普通空格仍是打开', async () => {
    await mountList()
    row('a.csv').focus()
    expect(key(row('a.csv'), ' ', { metaKey: true }).defaultPrevented).toBe(true)
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'a.csv', sheet: null })
    key(row('b.csv'), ' ', { ctrlKey: true })
    expect(m.onToggle).toHaveBeenCalledTimes(2)
    key(row('bad.dat'), ' ', { ctrlKey: true })
    expect(m.onToggle).toHaveBeenCalledTimes(2)
    expect(onSelect).toHaveBeenCalledWith({ path: 'bad.dat', sheet: null }, true) // 不能选的行：当普通激活、不悄悄没反应
    onSelect.mockClear()
    key(row('a.csv'), ' ')
    expect(onSelect).toHaveBeenCalledWith({ path: 'a.csv', sheet: null })
  })

  it('Esc 清多选（有多选时这一下归它、不冒出去关临时标签）；没有多选时不拦', async () => {
    await mountList({ selected: new Set(['x']) })
    expect(key(row('a.csv'), 'Escape').defaultPrevented).toBe(true)
    expect(m.onClear).toHaveBeenCalledTimes(1)
    act(() => root.unmount())
    host.remove()
    await mountList()
    expect(key(row('a.csv'), 'Escape').defaultPrevented).toBe(false)
    expect(m.onClear).toHaveBeenCalledTimes(1)
  })

  it('这一份此刻的出图进度在行尾：转圈 / 已画 / 没画出来（原因在 title）；清单重读（rows 对象换了）状态按 tableKey 仍在', async () => {
    const rowStates = {
      [tableKey({ path: 'a.csv', sheet: null })]: { state: 'running' as const },
      [tableKey({ path: 'b.csv', sheet: null })]: { state: 'done' as const },
      [tableKey({ path: 'sub/d.csv', sheet: null })]: { state: 'failed' as const, reason: msg('dataFigureV2.nothing.generic', undefined, 'ai') },
    }
    await mountList({ rowStates })
    expect(row('a.csv').querySelector('[data-studio-row-state=running] svg')).not.toBeNull()
    expect(row('b.csv').querySelector('[data-studio-row-state=done]')!.textContent).toBe('已完成')
    const failed = row('d.csv').querySelector('[data-studio-row-state=failed]')!
    expect(failed.textContent).toBe('失败')
    expect(failed.getAttribute('title')).toBe('这张表没能画出图。')
    // 清单重读：换一份新的 rows
    await act(async () => root.render(<TooltipProvider><DataList rows={fileRows(entries.map((e) => ({ ...e })))} selected={null} overviews={{}} onSelect={onSelect} multi={{ selected: new Set(), rowStates, ...m }} /></TooltipProvider>))
    expect(row('b.csv').querySelector('[data-studio-row-state=done]')).not.toBeNull()
  })

  it('多选态（pickMode）：单击 / Enter = 加选 / 取消、不开临时标签；读不了的行照旧开说明', async () => {
    await mountList({ pickMode: true })
    await click(row('a.csv'))
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'a.csv', sheet: null })
    expect(onSelect).not.toHaveBeenCalled()
    key(row('b.csv'), 'Enter')
    expect(m.onToggle).toHaveBeenCalledTimes(2)
    expect(onSelect).not.toHaveBeenCalled()
    await click(row('bad.dat'))
    expect(m.onToggle).toHaveBeenCalledTimes(2)
    expect(onSelect).toHaveBeenCalledWith({ path: 'bad.dat', sheet: null })
  })

  it('整批进行中（A）：这一批自己的行（等着 / 在画 / 已画）点 = 开它的临时标签看候选，⌘ / Shift / 空格也一样、不悄悄没反应；别的行照常能 ⌘ / Shift / 单击（多选态）加选', async () => {
    const k = (p: string) => tableKey({ path: p, sheet: null })
    const rowStates = { [k('a.csv')]: { state: 'running' as const }, [k('b.csv')]: { state: 'queued' as const }, [k('sub/d.csv')]: { state: 'done' as const } }
    await mountList({ pickMode: true, running: true, rowStates })
    await click(row('a.csv'))
    await click(row('b.csv'), { metaKey: true })
    key(row('d.csv'), ' ', { ctrlKey: true })
    expect(m.onToggle).not.toHaveBeenCalled()
    expect(onSelect).toHaveBeenCalledTimes(3)
    // 不在这一批里的行：照常加选（它们等这一批画完）
    act(() => root.unmount())
    host.remove()
    await mount(<DataList rows={fileRows([...entries, { path: 'e.csv', size: 1, table: okT(3) }])} selected={null} overviews={{}} onSelect={onSelect} multi={{ selected: new Set(), pickMode: true, running: true, rowStates, ...m }} />)
    await click(row('e.csv'), { metaKey: true })
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'e.csv', sheet: null })
    await click(row('e.csv'))
    expect(m.onToggle).toHaveBeenCalledTimes(2)
    await click(row('e.csv'), { shiftKey: true })
    expect(m.onRange).toHaveBeenCalledTimes(1)
  })

  it('开画后的行尾：等着（灰字）/ 转圈 / 已画（普通行，不是卡片）；没画出来 = 深一档的字 + 小感叹号、普通行、原因在 title', async () => {
    const sel = new Set(['a.csv', 'b.csv', 'c.csv', 'sub/d.csv'].map((p) => tableKey({ path: p, sheet: null })))
    const k = (p: string) => tableKey({ path: p, sheet: null })
    const four: AiDataFileEntry[] = [...entries, { path: 'c.csv', size: 1, table: okT(7) }]
    await mount(
      <DataList
        rows={fileRows(four)}
        selected={null}
        overviews={{}}
        onSelect={onSelect}
        multi={{
          ...m,
          pickMode: true,
          running: false,
          selected: sel,
          rowStates: {
            [k('a.csv')]: { state: 'queued' },
            [k('b.csv')]: { state: 'running' },
            [k('c.csv')]: { state: 'done' },
            [k('sub/d.csv')]: { state: 'failed', reason: msg('dataFigureV2.nothing.generic', undefined, 'ai') },
          },
        }}
      />,
    )
    expect(row('a.csv').querySelector('[data-studio-row-state=queued]')!.textContent).toBe('排队中')
    expect(row('a.csv').className).toContain('inset-ring') // 等着仍是选中的卡片
    expect(row('b.csv').querySelector('[data-studio-row-state=running] svg')).not.toBeNull()
    expect(row('b.csv').className).toContain('inset-ring')
    expect(row('c.csv').querySelector('[data-studio-row-state=done]')!.textContent).toBe('已完成')
    expect(row('c.csv').className).not.toContain('inset-ring')
    const failed = row('d.csv')
    expect(failed.className).not.toContain('inset-ring')
    expect(failed.getAttribute('aria-selected')).toBe('false')
    const f = failed.querySelector('[data-studio-row-state=failed]')!
    expect(f.textContent).toBe('失败')
    expect(f.querySelector('svg')).not.toBeNull()
    expect(f.className).toContain('text-ink-2') // 比普通灰字（ink-3）深一档
    expect(f.className).not.toContain('text-ink-3')
    expect(f.className).not.toMatch(/danger|red|bg-/)
    expect(f.getAttribute('title')).toBe('这张表没能画出图。')
  })

  it('单击没画成的行 = 开它的临时标签（不是加选 / 取消）；Enter 同', async () => {
    const k = tableKey({ path: 'a.csv', sheet: null })
    await mountList({ pickMode: true, selected: new Set([k]), rowStates: { [k]: { state: 'failed', reason: null } } })
    await click(row('a.csv'))
    expect(onSelect).toHaveBeenCalledWith({ path: 'a.csv', sheet: null })
    expect(m.onToggle).not.toHaveBeenCalled()
    onSelect.mockClear()
    key(row('a.csv'), 'Enter')
    expect(onSelect).toHaveBeenCalledWith({ path: 'a.csv', sheet: null })
    expect(m.onToggle).not.toHaveBeenCalled()
  })

  it('纯平铺（没有文件夹 / 工作簿）：文件行没有树形箭头的空占位，图标左沿与标题文字左沿对齐；有文件夹 / 工作簿时保持原样', async () => {
    const flat: AiDataFileEntry[] = [
      { path: 'a.csv', size: 1, table: okT(10) },
      { path: 'b.csv', size: 1, table: okT(20) },
    ]
    await mount(<DataList rows={fileRows(flat)} selected={null} overviews={{}} onSelect={onSelect} />)
    const r = row('a.csv')
    const emptyCols = (el: Element) => [...el.children].filter((c) => c.tagName === 'SPAN' && c.className.includes('w-4') && c.children.length === 0)
    expect(emptyCols(r)).toHaveLength(0) // 没有 16px 的空箭头列
    expect((r as HTMLElement).style.paddingLeft).toBe('4px')
    act(() => root.unmount())
    host.remove()
    await mount(<DataList rows={fileRows(entries)} selected={null} overviews={{}} onSelect={onSelect} />)
    expect(emptyCols(row('a.csv'))).toHaveLength(1)
    expect((row('a.csv') as HTMLElement).style.paddingLeft).toBe('8px')
  })

  it('多选态下 Esc 退出（即使还没选任何一份）', async () => {
    await mountList({ pickMode: true })
    row('a.csv').focus()
    expect(key(row('a.csv'), 'Escape').defaultPrevented).toBe(true)
    expect(m.onClear).toHaveBeenCalledTimes(1)
  })

  it('不给 multi：行为与没有这个功能时相同（⌘ 点就是单击，没有「＋」）', async () => {
    await mount(<DataList rows={fileRows(entries)} selected={null} overviews={{}} onSelect={onSelect} />)
    await click(row('a.csv'), { metaKey: true })
    expect(onSelect).toHaveBeenCalledTimes(1)
    expect(q('[data-studio-pick-toggle]')).toBeNull()
    expect(q('[role=tree]')!.hasAttribute('aria-multiselectable')).toBe(false)
  })
  it('「没认准」的行也能选：Shift / ⌘ 点、Shift 的可见顺序里都有它；读不了 / 没读的仍不能选', async () => {
    const withUnsure: AiDataFileEntry[] = [
      { path: 'a.csv', size: 1, table: okT(10) },
      { path: 'u1.csv', size: 1, table: { status: 'unsure', code: null, delimiter: 'comma', header_row: 1, columns: 2, rows: 5, preview: [] } },
      { path: 'u2.csv', size: 1, table: { status: 'unsure', code: null, delimiter: 'comma', header_row: 1, columns: 2, rows: 5, preview: [] } },
      { path: 'bad.dat', size: 1, table: { status: 'unreadable', code: 'data_binary', delimiter: null, header_row: null, columns: null, rows: null, preview: [] } },
    ]
    await mount(<DataList rows={fileRows(withUnsure)} selected={null} overviews={{}} onSelect={onSelect} multi={{ selected: new Set(), rowStates: {}, ...m }} />)
    await click(row('u2.csv'), { shiftKey: true })
    expect((m.onRange.mock.calls[0] as [TableRef, TableRef[]])[1].map((r) => r.path)).toEqual(['a.csv', 'u1.csv', 'u2.csv'])
    await click(row('u1.csv'), { metaKey: true })
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'u1.csv', sheet: null })
    await click(row('bad.dat'), { shiftKey: true })
    expect(m.onRange).toHaveBeenCalledTimes(1)
    onSelect.mockClear()
    // 多选态下单击没认准的行 = 加选；键盘 ⌘ + 空格同
    act(() => root.unmount())
    host.remove()
    await mount(<DataList rows={fileRows(withUnsure)} selected={null} overviews={{}} onSelect={onSelect} multi={{ selected: new Set(), pickMode: true, rowStates: {}, ...m }} />)
    await click(row('u1.csv'))
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'u1.csv', sheet: null })
    key(row('u2.csv'), ' ', { ctrlKey: true })
    expect(m.onToggle).toHaveBeenLastCalledWith({ path: 'u2.csv', sheet: null })
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('点击带来的焦点不算「键盘走到这一行」：Shift / ⌘ 点不会顺手把临时标签换成被点的那一行；键盘聚焦照旧', async () => {
    const onFocusRow = vi.fn()
    await mount(<DataList rows={fileRows(entries)} selected={null} overviews={{}} onSelect={onSelect} onFocusRow={onFocusRow} multi={{ selected: new Set(), rowStates: {}, ...m }} />)
    const a = row('a.csv')
    act(() => void a.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })))
    act(() => a.focus())
    expect(onFocusRow).not.toHaveBeenCalled()
    // 按住期间页内别的元素失焦不算收手
    act(() => void a.dispatchEvent(new FocusEvent('blur')))
    await act(async () => void (await new Promise((r) => setTimeout(r, 5))))
    act(() => row('b.csv').focus())
    expect(onFocusRow).not.toHaveBeenCalled()
    act(() => void a.dispatchEvent(new PointerEvent('pointerup', { bubbles: true })))
    await act(async () => void (await new Promise((r) => setTimeout(r, 5))))
    act(() => a.focus())
    expect(onFocusRow).toHaveBeenCalledWith({ path: 'a.csv', sheet: null })
  })

  it.each(['pointerup', 'pointercancel'])('按住一行拖到清单外面才收手（%s）：之后键盘走行照常换预览', async (type) => {
    const onFocusRow = vi.fn()
    await mount(<DataList rows={fileRows(entries)} selected={null} overviews={{}} onSelect={onSelect} onFocusRow={onFocusRow} multi={{ selected: new Set(), rowStates: {}, ...m }} />)
    act(() => void row('a.csv').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })))
    act(() => void document.body.dispatchEvent(new PointerEvent(type, { bubbles: true })))
    await act(async () => void (await new Promise((r) => setTimeout(r, 5))))
    act(() => row('b.csv').focus())
    expect(onFocusRow).toHaveBeenCalledWith({ path: 'b.csv', sheet: null })
  })

  it('Shift + 点不会顺手选中文字：清单整块 select-none', async () => {
    await mountList()
    expect(q('[role=tree]')!.className).toContain('select-none')
  })

  it('底部淡出：有 AI 小图标时靠底一带用 mask 渐变隐去（最底 48px 完全透明、往上 28px 渐变），底部 / 滚动内边距 = 淡出带；胶囊更高；没有时不淡出', async () => {
    const mountWith = async (floatInset?: 'icon' | 'pill') => {
      act(() => root?.unmount())
      host?.remove()
      await mount(<DataList rows={fileRows(entries)} selected={null} overviews={{}} onSelect={onSelect} floatInset={floatInset} />)
      return q<HTMLElement>('[role=tree]')!
    }
    const none = await mountWith()
    expect(none.className).not.toContain('mask-image')
    expect(none.style.paddingBottom).toBe('12px')
    const icon = await mountWith('icon')
    expect(icon.className).toContain('mask-image:linear-gradient(to_bottom,#000_calc(100%-var(--fade-end))')
    expect(icon.className).toContain('transparent_calc(100%-var(--fade-solid))')
    expect([icon.style.paddingBottom, icon.style.scrollPaddingBottom]).toEqual(['80px', '80px'])
    expect([icon.style.getPropertyValue('--fade-solid'), icon.style.getPropertyValue('--fade-end')]).toEqual(['48px', '76px'])
    const pill = await mountWith('pill')
    expect(pill.style.paddingBottom).toBe('88px')
    expect([pill.style.getPropertyValue('--fade-solid'), pill.style.getPropertyValue('--fade-end')]).toEqual(['56px', '84px'])
  })
})
