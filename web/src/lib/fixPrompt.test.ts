import { describe, expect, it } from 'vitest'
import type { PreparationReport } from '@/lib/api'
import { buildFixPrompt } from '@/lib/fixPrompt'

const TB =
  'Traceback (most recent call last):\n' +
  '  File "/work/proj/fig8_broken.py", line 6, in <module>\n' +
  '    ax.plot(x, y)\n' +
  "NameError: name 'x' is not defined"

const report = (over: { params?: Record<string, unknown>; traceback?: string; kind?: string | null; python?: string } = {}) =>
  ({
    phase: 'action_required',
    outcome: { kind: 'failed', code: 'script_error' },
    target: { kind: 'script', script: 'fig8_broken.py' },
    checks: [],
    actions: [],
    requirements: over.python
      ? [{ id: 'arguments', kind: 'script_arguments', code: 'x', blocking: false, payload: { schema: { python_version: over.python }, argv_count: 0, run_config: null } }]
      : [],
    environment: { mode: 'detect', kind: over.kind === undefined ? 'builtin' : over.kind, decided_by: 'auto', switched: false, replaced: null },
    provider: { plan_id: 'p', attempt_id: 'a1', attempts: 1, dependency: null },
    result: {
      status: 'failed',
      error: {
        code: 'script_error',
        message: 'NameError',
        traceback: over.traceback ?? TB,
        params: over.params ?? { exception: 'NameError', line: '6', excerpt: [{ n: 5, text: 'fig, ax = plt.subplots()' }, { n: 6, text: 'ax.plot(x, y)' }, { n: 7, text: 'plt.savefig("fig8.pdf")' }] },
      },
    },
  }) as unknown as PreparationReport

describe('buildFixPrompt：复制修复说明的正文', () => {
  it('中文：脚本名、错误、行号、出错代码、环境、完整错误信息，各占一节', () => {
    const text = buildFixPrompt(report({ python: '3.12' }), 'fig8_broken.py', 'zh-CN')
    expect(text).toContain('请修复下面这个 Python 绘图脚本')
    expect(text).toContain('脚本：fig8_broken.py')
    expect(text).toContain("错误：NameError: name 'x' is not defined")
    expect(text).toContain('位置：第 6 行')
    expect(text).toContain('出错代码：\n    5 | fig, ax = plt.subplots()\n    6 | ax.plot(x, y)\n    7 | plt.savefig("fig8.pdf")')
    expect(text).toContain('运行环境：Python 3.12 · ')
    expect(text).toContain('完整错误信息：\n')
    expect(text).toContain('Traceback (most recent call last):')
    expect(text).not.toMatch(/\{\{|undefined|null/)
  })

  it('英文：同样的结构，没有泄漏中文', () => {
    const text = buildFixPrompt(report(), 'fig8_broken.py', 'en-US')
    expect(text).toContain('Please fix the following Python plotting script')
    expect(text).toContain('Script: fig8_broken.py')
    expect(text).toContain('Location: line 6')
    expect(text).toContain('Code at the error:')
    expect(text).toContain('Full error message:')
    expect(text).not.toMatch(/[一-鿿]/)
  })

  it('没有行号：不写「位置」，也不写出错代码（行号对不上就不摆片段）', () => {
    const text = buildFixPrompt(report({ params: { exception: 'NameError', excerpt: [{ n: 6, text: 'SECRET_SOURCE_LINE' }] } }), 'fig8_broken.py', 'zh-CN')
    expect(text).not.toContain('位置：')
    expect(text).not.toContain('出错代码：')
    expect(text).not.toContain('SECRET_SOURCE_LINE')
    expect(text).not.toMatch(/第 (null|undefined)? ?行/)
  })

  it('没有 excerpt（老后端 / 敏感运行）：「出错代码」整节省略，其余照常', () => {
    const text = buildFixPrompt(report({ params: { exception: 'NameError', line: '6' } }), 'fig8_broken.py', 'zh-CN')
    expect(text).toContain('位置：第 6 行')
    expect(text).not.toContain('出错代码：')
    expect(text).toContain('完整错误信息：')
  })

  it('没有 traceback（敏感运行）：不写「错误」与「完整错误信息」；环境未知时不写「运行环境」', () => {
    const text = buildFixPrompt(report({ traceback: '', kind: null, params: { exception: 'NameError', line: '6' } }), 'fig8_broken.py', 'zh-CN')
    expect(text).not.toContain('错误：')
    expect(text).not.toContain('完整错误信息：')
    expect(text).not.toContain('运行环境：')
    expect(text).toContain('脚本：fig8_broken.py')
  })

  it('完整错误信息先去掉 Tavotto 自己的开头帧（与技术详情同一份展示用 traceback）', () => {
    const tb =
      'Traceback (most recent call last):\n' +
      '  File "/opt/app/tavotto/engine/worker.py", line 99, in run\n' +
      '    runpy.run_path()\n' +
      '  File "/work/proj/fig8_broken.py", line 6, in <module>\n' +
      '    ax.plot(x, y)\n' +
      "NameError: name 'x' is not defined"
    const text = buildFixPrompt(report({ traceback: tb }), 'fig8_broken.py', 'zh-CN')
    expect(text).not.toContain('worker.py')
    expect(text).toContain('fig8_broken.py", line 6')
  })

  it('只拼报告里已有的事实：不带运行参数、不带别的字段', () => {
    const r = report()
    ;(r as unknown as { target: Record<string, unknown> }).target = { kind: 'script', script: 'fig8_broken.py', argv: ['--token', 'hunter2'] }
    expect(buildFixPrompt(r, 'fig8_broken.py', 'zh-CN')).not.toContain('hunter2')
  })
})
