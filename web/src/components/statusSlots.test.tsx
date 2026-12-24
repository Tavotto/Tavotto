/**
 * 通知轨的两槽规则（`uiStore.besideAfter`）：常驻的错误 / 提醒不被后来的提示顶掉，带撤销的提示不被错误吞掉；
 * 从 store 真入口与轨上真按钮断言。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { HomeButton } from '@/components/ProjectSwitcher'
import { NotificationRail } from '@/components/StatusBar'
import { FIX_PARTIAL_DISMISS_MS, reportFix } from '@/components/left/IssueFixButton'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { formatMessage, literal } from '@/i18n'
import { noticeLockedWrites, resetLockedWriteNotices } from '@/lib/lockedWriteNotice'
import { requireOne } from '@/test/requireOne'
import { useUiStore } from '@/store/uiStore'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const ui = () => useUiStore.getState()
const say = (...a: Parameters<ReturnType<typeof ui>['setStatus']>) => act(() => ui().setStatus(...a))
const main = () => ui().status && formatMessage(ui().status)
const beside = () => {
  const b = ui().statusBeside
  return b ? formatMessage(b.status) : null
}

let container: HTMLDivElement
let root: Root
const toast = (slot: 'main' | 'beside') =>
  requireOne(container, `[data-status-slot="${slot}"][data-state="open"]`)

beforeEach(() => {
  vi.useFakeTimers()
  resetLockedWriteNotices()
  ui().setStatus(null)
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => root.render(<TooltipProvider><NotificationRail /></TooltipProvider>))
})

afterEach(() => {
  act(() => ui().setStatus(null))
  act(() => root.unmount())
  container.remove()
  vi.useRealTimers()
})

const undo = () => ({ label: literal('撤销'), run: vi.fn() })

describe('常驻的错误不被后来的提示顶掉', () => {
  it('错误之后来了「已撤销」：两条都在屏上；4.5 秒后只剩错误；错误照旧进 assertive 播报区', () => {
    say(literal('保存失败'), 'error')
    say(literal('已撤销'))
    expect(toast('beside').textContent).toContain('保存失败')
    expect(toast('main').textContent).toContain('已撤销')
    const assertive = () => [...container.querySelectorAll('[aria-live="assertive"]')].map((e) => e.textContent).join('')
    expect(assertive()).toContain('保存失败')
    act(() => vi.advanceTimersByTime(10_000))
    expect(main()).toBeNull()
    expect(beside()).toBe('保存失败')
    expect(toast('beside').textContent).toContain('保存失败')
    expect(assertive()).toContain('保存失败')
  })

  it('两枚 × 各关各的', () => {
    say(literal('保存失败'), 'error')
    say(literal('另一件事'), 'info', { action: undo() })
    act(() => toast('beside').querySelector<HTMLButtonElement>('button[aria-label="关闭错误提示"]')!.click())
    expect(beside()).toBeNull()
    expect(main()).toBe('另一件事')
    say(literal('又一个错误'), 'error')
    act(() => toast('main').querySelector<HTMLButtonElement>('button[aria-label="关闭错误提示"]')!.click())
    expect(main()).toBeNull()
    expect(beside()).toBe('另一件事')
  })

  it('同一主人的进度 → 成功换掉自己那条错误；别人的错误留着', () => {
    say(literal('导出失败'), 'error', { owner: 'export' })
    say(literal('正在导出'), 'progress', { owner: 'export' })
    expect(beside()).toBeNull()
    say(literal('已导出'), 'done', { owner: 'export' })
    expect(main()).toBe('已导出')
    expect(beside()).toBeNull()

    say(literal('保存失败'), 'error', { owner: 'save' })
    say(literal('正在导出'), 'progress', { owner: 'export' })
    say(literal('已导出'), 'done', { owner: 'export' })
    expect(beside()).toBe('保存失败')
  })

  it('错误被它的主人撤掉时，不论在哪个槽都走', () => {
    say(literal('渲染失败'), 'error', { owner: 'render:a' })
    say(literal('已撤销'))
    act(() => ui().clearStatusOwnedByPrefix('render:'))
    expect(beside()).toBeNull()
    expect(main()).toBe('已撤销')
  })

  it('错误只留最新一条', () => {
    say(literal('甲失败'), 'error')
    say(literal('已撤销'))
    say(literal('乙失败'), 'error')
    expect(main()).toBe('乙失败')
    expect(beside()).toBeNull()
  })
})

describe('带撤销的提示不被错误吞掉', () => {
  it('撤销胶囊之后来了错误：撤销按钮还在，点了就收掉', () => {
    const action = undo()
    say(literal('已修复 8 项'), 'done', { action })
    say(literal('保存失败'), 'error')
    const btn = toast('beside').querySelector<HTMLButtonElement>('[data-toast-action]')!
    act(() => btn.click())
    expect(action.run).toHaveBeenCalledTimes(1)
    expect(beside()).toBeNull()
    expect(main()).toBe('保存失败')
  })
})

describe('「本次未写入」常驻', () => {
  const deps = { ui: { setStatus: ui().setStatus, clearStatusOwnedBy: ui().clearStatusOwnedBy } }

  it('不自己走、带关闭钮；后来的提示不顶掉它；写进去了才撤', () => {
    act(() => noticeLockedWrites('locked.write:p:a', ['data/out.csv'], deps))
    act(() => vi.advanceTimersByTime(60_000))
    expect(main()).toContain('out.csv')
    expect(toast('main').querySelector('button[aria-label]')).not.toBeNull()
    say(literal('渲染完成'))
    expect(beside()).toContain('out.csv')
    act(() => noticeLockedWrites('locked.write:p:a', [], deps))
    expect(beside()).toBeNull()
    expect(main()).toBe('渲染完成')
  })
})

describe('「另有 N 项没改」停留 10 秒', () => {
  it('过了普通时长还在，到点才走', () => {
    act(() => reportFix({ ok: true, applied: 2, failed: [{ reason: 'render_failed', count: 1 }] } as never))
    act(() => vi.advanceTimersByTime(FIX_PARTIAL_DISMISS_MS - 1))
    expect(main()).not.toBeNull()
    act(() => vi.advanceTimersByTime(1))
    expect(main()).toBeNull()
    expect(FIX_PARTIAL_DISMISS_MS).toBe(10_000)
  })
})

describe('回到项目列表', () => {
  const goHome = () => {
    act(() => root.render(<TooltipProvider><HomeButton /></TooltipProvider>))
    act(() => container.querySelector<HTMLButtonElement>('[data-home-button]')!.click())
  }
  it('画布上「已……」一类的提示收掉；报错留着', () => {
    say(literal('保存失败'), 'error')
    say(literal('已进入多图排版'))
    goHome()
    expect(main()).toBeNull()
    expect(beside()).toBe('保存失败')
  })
  it('进行中的留着', () => {
    say(literal('正在导出'), 'progress')
    goHome()
    expect(main()).toBe('正在导出')
  })
})
