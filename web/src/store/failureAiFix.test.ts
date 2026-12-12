/**
 * 失败卡「让 AI 修复」对普通脚本报错的接续（`store/failureAiFix`）：准备会话里已有失败运行就直接用；没有就按「打开并运行」跑一次，
 * 这一次新尝试以失败 + AI 出口收场才接着 `request`；成功重试渲染；别的出路 / 取消 / 换项目 / 另起尝试 / 改参数都不接，每次点击至多接一次。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const scheduled: string[] = []
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: vi.fn((p: { id: string }) => {
    scheduled.push(p.id)
  }),
}))

import { dropFailureAiFix, startFailureAiFix } from '@/store/failureAiFix'
import { useAiFixStore } from '@/store/aiFixStore'
import { keyOfTarget, scriptTarget, useProjectPreparationStore } from '@/store/projectPreparationStore'
import type { PanelObject } from '@/types/document'

const SCRIPT = 'figs.py'
const KEY = keyOfTarget(scriptTarget(SCRIPT))
const panels = [{ id: 'pa' }, { id: 'pb' }] as unknown as PanelObject[]

const report = (attempt: string | null, kind: string, remedy?: string, session = 's1') =>
  ({
    session_id: session,
    outcome: { kind },
    remedy: remedy ? { kind: remedy } : undefined,
    provider: { attempt_id: attempt },
    actions: [],
    requirements: [],
  }) as never

const setReport = (r: unknown, over: Record<string, unknown> = {}) =>
  useProjectPreparationStore.setState((s) => ({
    entries: { ...s.entries, [KEY]: { ...(s.entries[KEY] ?? { key: KEY, target: scriptTarget(SCRIPT), armed: false }), report: r, ...over } as never },
  }))

const request = vi.fn()
const open = vi.fn(async () => {})
const flush = () => new Promise((r) => setTimeout(r, 0))

beforeEach(() => {
  scheduled.length = 0
  request.mockReset()
  open.mockReset()
  open.mockImplementation(async () => {
    // `open` 落地：条目建好（报告还是点击前的样子 / 没有）
    useProjectPreparationStore.setState((s) => ({
      entries: { ...s.entries, [KEY]: s.entries[KEY] ?? ({ key: KEY, target: scriptTarget(SCRIPT), armed: false, report: null } as never) },
    }))
  })
  useProjectPreparationStore.setState({ entries: {}, open: open as never })
  useAiFixStore.setState({ request: request as never })
})
afterEach(() => {
  dropFailureAiFix()
  vi.useRealTimers()
  useProjectPreparationStore.setState({ entries: {} })
})

describe('准备会话里已有失败运行', () => {
  it('直接走 request（同一个入口），不再打开并运行', () => {
    setReport(report('a0', 'failed', 'ai_fix'))
    startFailureAiFix(SCRIPT, panels)
    expect(open).not.toHaveBeenCalled()
    expect(request).toHaveBeenCalledTimes(1)
    expect(request).toHaveBeenCalledWith(KEY, { session_id: 's1', script: SCRIPT, attemptId: 'a0' })
  })
})

describe('没有失败运行：先按「打开并运行」跑一次', () => {
  it('新尝试以失败 + ai_fix 收场：接着 request，且只接一次', async () => {
    startFailureAiFix(SCRIPT, panels)
    expect(open).toHaveBeenCalledWith(scriptTarget(SCRIPT), { show: true, run: true })
    await flush()
    setReport(report('a1', 'running'))
    expect(request).not.toHaveBeenCalled()
    setReport(report('a1', 'failed', 'ai_fix'))
    expect(request).toHaveBeenCalledTimes(1)
    expect(request).toHaveBeenCalledWith(KEY, { session_id: 's1', script: SCRIPT, attemptId: 'a1' })
    setReport(report('a1', 'failed', 'ai_fix'))
    expect(request).toHaveBeenCalledTimes(1)
  })

  it('第一次用：先来一份没有尝试号的检查报告，再跑起来——失败后照样接着 request', async () => {
    startFailureAiFix(SCRIPT, panels)
    setReport(report(null, 'pending'))
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a1', 'failed', 'ai_fix'))
    expect(request).toHaveBeenCalledTimes(1)
    expect(request).toHaveBeenCalledWith(KEY, { session_id: 's1', script: SCRIPT, attemptId: 'a1' })
  })

  it('第一次用且跑成了：检查报告不占掉这一次，失败的图照样重试', async () => {
    startFailureAiFix(SCRIPT, panels)
    setReport(report(null, 'pending'))
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a1', 'succeeded'))
    expect(scheduled).toEqual(['pa', 'pb'])
  })

  it('以前跑成过、重新打开换了会话：带着旧尝试号的报告不算这一次', async () => {
    setReport(report('a0', 'succeeded'))
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a0', 'succeeded', undefined, 's2'))
    expect(scheduled).toEqual([])
    setReport(report('a1', 'running', undefined, 's2'))
    setReport(report('a1', 'failed', 'ai_fix', 's2'))
    expect(request).toHaveBeenCalledTimes(1)
  })

  it('connect_ai 出口同样接着 request（没连 AI 由 request 自己带去连）', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a1', 'failed', 'connect_ai'))
    expect(request).toHaveBeenCalledTimes(1)
  })

  it('这次成功：不起 AI，把失败的图重试渲染', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a1', 'succeeded'))
    expect(request).not.toHaveBeenCalled()
    expect(scheduled).toEqual(['pa', 'pb'])
  })

  it('别的出路（缺包 / 运行目录 / 数据）：不接，不重试，留在准备卡上', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a1', 'failed', 'install_dependencies'))
    expect(request).not.toHaveBeenCalled()
    expect(scheduled).toEqual([])
    setReport(report('a1', 'failed', 'ai_fix')) // 已经丢掉：之后的变化不再接
    expect(request).not.toHaveBeenCalled()
  })

  it('用户取消：不接', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a1', 'cancelled'))
    setReport(report('a1', 'failed', 'ai_fix'))
    expect(request).not.toHaveBeenCalled()
  })

  it('切换项目（项目代变了）：不接', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'))
    useProjectPreparationStore.setState((s) => ({ epoch: s.epoch + 1 }))
    setReport(report('a1', 'failed', 'ai_fix'))
    expect(request).not.toHaveBeenCalled()
  })

  it('另起了一次尝试（尝试号变了）：旧的不接，新的也不接', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a2', 'running'))
    setReport(report('a2', 'failed', 'ai_fix'))
    expect(request).not.toHaveBeenCalled()
  })

  it('换了参数重新打开（条目的目标变了）：不接', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a1', 'failed', 'ai_fix'), { target: { script: SCRIPT, argv: ['--x'] } })
    expect(request).not.toHaveBeenCalled()
  })

  it('一直没有新尝试（卡停在要用户先答的事上）：到时不再等', async () => {
    vi.useFakeTimers()
    startFailureAiFix(SCRIPT, panels)
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(21_000)
    setReport(report('a1', 'failed', 'ai_fix'))
    expect(request).not.toHaveBeenCalled()
  })

  it('认领后的「跑完自动进入编辑」被关掉（这次要修的是画布上已有的那张图）', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'), { armed: true })
    expect(useProjectPreparationStore.getState().entries[KEY].armed).toBe(false)
  })

  it('再点一次：上一次的接续作废，只有新的一次生效', async () => {
    startFailureAiFix(SCRIPT, panels)
    await flush()
    startFailureAiFix(SCRIPT, panels)
    await flush()
    setReport(report('a1', 'running'))
    setReport(report('a1', 'failed', 'ai_fix'))
    expect(request).toHaveBeenCalledTimes(1)
  })
})
