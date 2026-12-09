/**
 * QA 1207 P1-4 / P2-11：用户代码里的异常与语法错误归「需要修复」，不进「可能需要原环境」。
 * 缺依赖 / 超时 / 受控环境里跑不起来（非 script_error 的底层码）仍留在原环境那一组。
 */
import { describe, expect, it } from 'vitest'
import type { ProbeError, ScriptInventoryEntry } from '@/lib/api'
import { needsNative, type ScriptRunState } from '@/store/scriptRunStore'
import { groupOf } from './ScriptLibrary'

const entry = (over: Partial<ScriptInventoryEntry> = {}): ScriptInventoryEntry => ({
  script: 'fig.py',
  registered: false,
  static_stems: [],
  entry_candidates: ['__main__'],
  reason: 'static_candidate',
  can_probe: true,
  ...over,
})

const failedRun = (error: ProbeError, phase: ScriptRunState['phase'] = 'failed'): ScriptRunState => ({
  phase,
  descriptors: [],
  droppedFigures: 0,
  error,
  cancelRequested: false,
  gen: 1,
})

const probeFailed = (worker_code: string): ProbeError => ({
  code: 'script_probe_failed',
  message: '试运行失败',
  params: { entry: '__main__', reason: 'x', worker_code },
})

describe('运行失败的分组', () => {
  it('用户代码异常（worker_code=script_error）进「需要修复」，不算原环境问题', () => {
    const run = failedRun(probeFailed('script_error'))
    expect(needsNative(run)).toBe(false)
    expect(groupOf(entry(), run)).toBe('needsFix')
  })

  it('其它底层码（受控环境里跑不起来）仍在「可能需要原环境」', () => {
    const run = failedRun(probeFailed('write_outside_roots'))
    expect(needsNative(run)).toBe(true)
    expect(groupOf(entry(), run)).toBe('needsEnv')
  })

  it('没有 worker_code（老后端）按原样留在「可能需要原环境」', () => {
    const run = failedRun({ code: 'script_probe_failed', message: 'm' })
    expect(groupOf(entry(), run)).toBe('needsEnv')
  })

  it('超时与缺依赖不变', () => {
    expect(groupOf(entry(), failedRun({ code: 'execution_timeout', message: 'm' }, 'timeout'))).toBe('needsEnv')
    expect(groupOf(entry(), failedRun({ code: 'missing_dependency', message: 'm' }, 'missing_dependency'))).toBe('needsFix')
  })
})

describe('语法错误的分组（P2-11）', () => {
  it('problem.kind=syntax_error 进「需要修复」', () => {
    const e = entry({ reason: 'unparseable', problem: { kind: 'syntax_error', lineno: 7 } })
    expect(groupOf(e, undefined)).toBe('needsFix')
  })

  it('读不动 / 解码失败仍是「运行后才知道输出」', () => {
    expect(groupOf(entry({ reason: 'unparseable', problem: { kind: 'io_error' } }), undefined)).toBe('runtimeNames')
    expect(groupOf(entry({ reason: 'unparseable' }), undefined)).toBe('runtimeNames')
  })
})
