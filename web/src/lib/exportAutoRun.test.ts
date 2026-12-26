import { beforeEach, describe, expect, it, vi } from 'vitest'
import { __resetAutoRunMemoForTests, ranThisSession, runScriptsForExport } from '@/lib/exportAutoRun'
import { setCurrentProjectId } from '@/lib/session'
import { useScriptRunStore } from '@/store/scriptRunStore'

const settleWith = (script: string, phase: string) =>
  useScriptRunStore.setState((s) => ({ byScript: { ...s.byScript, [script]: { ...(s.byScript[script] ?? {}), phase } as never } }))

beforeEach(() => {
  useScriptRunStore.getState().clear()
  __resetAutoRunMemoForTests()
})

describe('runScriptsForExport', () => {
  it('同一脚本同一配置只跑一次；跑通后本会话不再重跑', async () => {
    const run = vi.fn(async (script: string) => settleWith(script, 'captured_one'))
    useScriptRunStore.setState({ run } as never)
    const t = { id: 'a.pdf', script: 'a.py' }
    const out = await runScriptsForExport([t, { ...t, id: 'runtime:a' }])
    expect(run).toHaveBeenCalledTimes(1)
    // 自动运行不是「用户主动重跑」，不许让导出指纹变
    expect(run).toHaveBeenCalledWith('a.py', undefined, 'passive')
    expect(out.ok).toHaveLength(2)
    expect(ranThisSession(t)).toBe(true)
  })

  it('落在要用户回答的门上 / 没出图 / 脚本报错都算没跑通', async () => {
    for (const phase of ['needs_workdir', 'needs_preparation', 'missing_input', 'no_figure', 'failed']) {
      useScriptRunStore.getState().clear()
      useScriptRunStore.setState({ run: vi.fn(async (s: string) => settleWith(s, phase)) } as never)
      const out = await runScriptsForExport([{ id: 'a.pdf', script: 'a.py' }])
      expect(out.failed, phase).toHaveLength(1)
    }
  })

  it('超时按失败算，并取消自己发起的那一次', async () => {
    vi.useFakeTimers()
    try {
      const cancel = vi.fn()
      useScriptRunStore.setState({
        run: vi.fn(async (s: string) => { settleWith(s, 'running'); await new Promise(() => {}) }),
        cancel,
      } as never)
      const p = runScriptsForExport([{ id: 'a.pdf', script: 'a.py' }], { timeoutMs: 1000 })
      await vi.advanceTimersByTimeAsync(1500)
      const out = await p
      expect(out.failed).toHaveLength(1)
      expect(cancel).toHaveBeenCalledWith('a.py')
    } finally {
      vi.useRealTimers()
    }
  })

  it('已中止：不再发起新的运行', async () => {
    const run = vi.fn()
    useScriptRunStore.setState({ run } as never)
    const ctrl = new AbortController()
    ctrl.abort()
    await runScriptsForExport([{ id: 'a.pdf', script: 'a.py' }], { signal: ctrl.signal })
    expect(run).not.toHaveBeenCalled()
  })

  it('同一脚本两种运行配置：第一种捕获的行不能替第二种报成功，要真跑', async () => {
    const run = vi.fn(async (script: string, cfg?: string | null) => {
      useScriptRunStore.setState((st) => ({ byScript: { ...st.byScript, [script]: { phase: 'captured_one', runConfig: cfg ?? undefined } as never } }))
    })
    useScriptRunStore.setState({ run } as never)
    const a = { id: 'a.svg', script: 'a.py', runConfig: 'cfg1' }
    const b = { id: 'b.svg', script: 'a.py', runConfig: 'cfg2' }
    const out = await runScriptsForExport([a, b])
    expect(run).toHaveBeenCalledTimes(2)
    expect(run).toHaveBeenNthCalledWith(2, 'a.py', 'cfg2', 'passive')
    expect(out.ok).toHaveLength(2)
    expect(ranThisSession(b)).toBe(true)
    expect(ranThisSession({ script: 'a.py', runConfig: 'cfg3' })).toBe(false)
  })

  it('跨脚本等待期间切项目：不在新项目里起旧目标的脚本，按已中止返回', async () => {
    setCurrentProjectId('pj-A')
    const run = vi.fn(async (script: string) => settleWith(script, 'captured_one'))
    useScriptRunStore.setState({ run, byScript: { 'a.py': { phase: 'running' } as never } } as never)
    const p = runScriptsForExport([{ id: 'a.pdf', script: 'a.py' }])
    await Promise.resolve()
    setCurrentProjectId('pj-B')
    useScriptRunStore.getState().clear() // resetForNewProject 释放等待
    const out = await p
    expect(run).not.toHaveBeenCalled()
    expect(out.ok).toHaveLength(0)
    setCurrentProjectId(null)
  })

  it('第一张图运行期间切项目：外层循环不再启动后面的图', async () => {
    setCurrentProjectId('pj-A')
    const run = vi.fn(async (script: string) => {
      setCurrentProjectId('pj-B')
      useScriptRunStore.getState().clear()
      settleWith(script, 'captured_one')
    })
    useScriptRunStore.setState({ run } as never)
    await runScriptsForExport([{ id: 'a.pdf', script: 'a.py' }, { id: 'b.pdf', script: 'b.py' }])
    expect(run).toHaveBeenCalledTimes(1)
    setCurrentProjectId(null)
  })
})
