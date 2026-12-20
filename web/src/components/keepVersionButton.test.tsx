/**
 * 顶栏「命名排版」（原「保留版本」）（界面精简提案第 9 条）：保存状态只报告存到了哪，留版本是旁边单独的一颗，
 * 命名框紧贴它弹出；按钮收起（窄窗口 / 空排版）时命名框退回工作面板顶部的浮动位置，总有地方落。
 * 主语：`[data-keep-version]` 在不在、`[data-timeline-quick-name]` 挂在哪（Popover 在 body 的 portal 里，浮动框在 host 里）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/store/actions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/actions')>()),
  runManualSave: vi.fn(async () => {}),
}))
import { runManualSave } from '@/store/actions'
import { emptyProject, type TextObject } from '@/types/document'
import { useDocumentStore } from '@/store/documentStore'
import { useTimelineStore } from '@/store/timelineStore'
import { KeepVersionButton } from './KeepVersionButton'
import { NamedNodeQuickBox } from './NamedNodeQuickBox'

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
const button = () => document.querySelector<HTMLButtonElement>('[data-keep-version]')
const boxes = () => document.querySelectorAll('[data-timeline-quick-name]')

beforeEach(async () => {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_keep')
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  useTimelineStore.getState().setNamingOpen(false)
  vi.mocked(runManualSave).mockClear()
})

const render = async (withContent: boolean) => {
  if (withContent) useDocumentStore.getState().silent((d) => void d.objects.push(text))
  await act(async () =>
    root.render(
      <>
        <KeepVersionButton />
        <NamedNodeQuickBox />
      </>,
    ),
  )
}

describe('命名排版按钮', () => {
  it('有内容：按钮在；点击走 runManualSave（先冲刷再开框），自己不直接开框', async () => {
    await render(true)
    expect(button()?.textContent).toBe('命名排版')
    await act(async () => button()!.click())
    expect(runManualSave).toHaveBeenCalledTimes(1)
    expect(useTimelineStore.getState().namingOpen).toBe(false)
  })

  it('命名框打开：是按钮的 Popover（只有一份），标题「命名当前排版」、按钮「命名」、没有说明行', async () => {
    await render(true)
    await act(async () => useTimelineStore.getState().setNamingOpen(true))
    expect(boxes()).toHaveLength(1)
    expect(host.querySelector('[data-timeline-quick-name]')).toBeNull() // 不在浮动位置，在 portal 里
    const box = boxes()[0]
    expect(box.textContent).toContain('命名当前排版')
    expect(box.querySelector('[data-timeline-quick-name-save]')?.textContent).toBe('命名')
    expect(box.querySelector<HTMLInputElement>('input')!.placeholder).toBe('版本名，如「投稿前」')
    expect(box.querySelector('p.text-ink-3')).toBeNull()
  })

  it('Esc 关闭命名框', async () => {
    await render(true)
    await act(async () => useTimelineStore.getState().setNamingOpen(true))
    await act(async () => {
      document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    expect(useTimelineStore.getState().namingOpen).toBe(false)
    expect(boxes()).toHaveLength(0)
  })

  it('打了一半的名字跨锚点保留（按钮收起 → 浮动框），关上后再开是空的（Codex #2968 P2）', async () => {
    await render(true)
    await act(async () => useTimelineStore.getState().setNamingOpen(true))
    const type = (el: HTMLInputElement, v: string) => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el, v)
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    await act(async () => type(boxes()[0]!.querySelector('input')!, '投稿前'))
    // 按钮收起（窄窗口 / 排版清空同一条路）：命名框换到浮动位置，草稿还在
    await act(async () => useDocumentStore.getState().silent((d) => void d.objects.splice(0)))
    expect(button()).toBeNull()
    expect(host.querySelector('[data-timeline-quick-name]')).not.toBeNull()
    expect(host.querySelector<HTMLInputElement>('[data-timeline-quick-name-input]')!.value).toBe('投稿前')
    await act(async () => useTimelineStore.getState().setNamingOpen(false))
    await act(async () => useTimelineStore.getState().setNamingOpen(true))
    expect(host.querySelector<HTMLInputElement>('[data-timeline-quick-name-input]')!.value).toBe('')
  })

  it('空排版：按钮收起，命名框退回浮动位置（总有地方落）', async () => {
    await render(false)
    expect(button()).toBeNull()
    await act(async () => useTimelineStore.getState().setNamingOpen(true))
    expect(boxes()).toHaveLength(1)
    expect(host.querySelector('[data-timeline-quick-name]')).not.toBeNull()
  })
})

describe('窄窗口：从排版菜单点出来', () => {
  it('命名框锚到菜单触发按钮下沿；关掉后标记清掉，⌘S 回到浮动居中位置', async () => {
    const { useKeepVersionAnchor } = await import('@/store/keepVersionAnchor')
    const trigger = document.createElement('button')
    trigger.setAttribute('data-document-menu', '')
    trigger.getBoundingClientRect = () => ({ left: 120, bottom: 40, top: 10, right: 200, width: 80, height: 30, x: 120, y: 10, toJSON() {} })
    document.body.appendChild(trigger)
    await render(false)
    useKeepVersionAnchor.getState().setFromMenu(true)
    await act(async () => useTimelineStore.getState().setNamingOpen(true))
    const box = host.querySelector<HTMLElement>('[data-timeline-quick-name]')!
    expect(box.style.left).toBe('120px')
    expect(box.style.top).toBe('44px')
    await act(async () => useTimelineStore.getState().setNamingOpen(false))
    expect(useKeepVersionAnchor.getState().fromMenu).toBe(false)
    await act(async () => useTimelineStore.getState().setNamingOpen(true))
    expect(host.querySelector<HTMLElement>('[data-timeline-quick-name]')!.style.left).toBe('')
  })
})
