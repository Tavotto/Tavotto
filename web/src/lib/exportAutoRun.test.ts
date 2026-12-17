import { beforeEach, describe, expect, it, vi } from 'vitest'
import { __resetAutoRunMemoForTests, ranThisSession, runScriptsForExport } from '@/lib/exportAutoRun'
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
})
