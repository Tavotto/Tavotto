import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { resetBootstrapForTests, useEnvStore } from './envStore'
import { useUiStore } from './uiStore'
import type { EngineRenderOptions } from '@/lib/api'
import { renderEpoch, renderKey, useRenderStore } from './renderStore'

const engineRender = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async (original) => ({
  ...(await original<typeof import('@/lib/api')>()),
  engineRender,
}))

const state = useEnvStore.getState
const project = (python: string, mode = 'sandbox') => ({
  open: true, python,
  recommendation: { decision: { current_id: python } },
  workdir: { mode, decided: true },
})
const snapshot = (python: string, local = python, boot = 'one') => ({
  ok: true, state: 'idle', attempt: 0, boot, python, project: project(local),
})
const respond = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const replies: ((r: Response) => void)[] = []
let live = snapshot('initial')
let reads = 0
let sendReadError = false

beforeEach(async () => {
  resetBootstrapForTests()
  useEnvStore.setState({ env: null, installing: false, checkingEnvironment: false })
  live = snapshot('initial')
  sendReadError = false
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) => {
    if (!String(url).includes('/api/engine/')) return Promise.resolve(respond({}))
    if (init?.method === 'PATCH' || init?.method === 'POST') {
      return new Promise<Response>((resolve) => replies.push(resolve))
    }
    reads++
    return Promise.resolve(sendReadError ? respond({}, 503) : respond(live))
  })
  await state().refresh()
  expect(state().env?.python).toBe('initial')
  reads = 0
})

afterEach(() => {
  for (const resolve of replies.splice(0)) resolve(respond({}, 503))
  resetBootstrapForTests()
  useUiStore.getState().setConfirm(null)
  vi.unstubAllGlobals()
  useRenderStore.getState().clear()
  engineRender.mockReset()
})

it.each(['global', 'project'] as const)('同项目 %s 解释器先改 A 再改 B，A 的晚回包从未出现在 B 之后', async (scope) => {
  const change = scope === 'global' ? state().setPython : state().setProjectPython
  const a = change('A')
  const b = change('B')
  expect(replies).toHaveLength(2)
  live = snapshot(scope === 'global' ? 'B' : 'initial', 'B')
  replies[1](respond(live))
  await b
  expect(state().env?.project?.python).toBe('B')
  const visible: string[] = []
  const stop = useEnvStore.subscribe(({ env }) => visible.push(env?.project?.python ?? 'missing'))
  try {
    replies[0](respond(snapshot('A')))
    await a
  } finally {
    stop()
  }
  expect(visible).not.toContain('A')
  expect(state().env?.project?.python).toBe('B')
  expect(state().env?.python).toBe(live.python)
  expect(reads).toBeLessThanOrEqual(1)
})

it('先前解释器写入回包不能取消已经记下的运行目录确认', async () => {
  const change = state().setProjectPython('local')
  const confirm = state().setWorkdirMode('project_root', { confirmed: true })
  live = { ...live, project: project('local', 'project_root') }
  replies[1](respond(live))
  await confirm
  expect(state().env?.project?.workdir?.mode).toBe('project_root')
  replies[0](respond({ ok: true, project: project('local') }))
  await change
  expect(state().env?.project?.workdir?.mode).toBe('project_root')
  expect(state().env?.project?.python).toBe('local')
})

it('旧进程的全局 PATCH 到达新进程后不能再写入环境，即使补读也失败', async () => {
  const change = state().setPython('retired')
  live = snapshot('replacement', 'replacement', 'two')
  await state().refresh()
  expect(state().env?.python).toBe('replacement')
  sendReadError = true
  replies[0](respond(snapshot('retired')))
  await change
  expect(state().env?.python).toBe('replacement')
  expect(state().env?.boot).toBe('two')
  expect(reads).toBeLessThanOrEqual(2)
})

it('环境检查期间改用新解释器，旧建议不能换掉刚选好的候选', async () => {
  const check = state().checkEnvironment({ script: 'plot.py' })
  const change = state().setProjectPython('chosen')
  live = snapshot('initial', 'chosen')
  replies[1](respond(live))
  await change
  replies[0](respond({ recommendation: { decision: { current_id: 'initial' } } }))
  await check
  expect(state().env?.project?.recommendation?.decision.current_id).toBe('chosen')
  expect(state().checkingEnvironment).toBe(false)
})

it('运行目录确认框打开时切项目，旧同意不能发给新项目', async () => {
  const change = state().setWorkdirMode('project')
  const prompt = useUiStore.getState().confirm!
  expect(prompt).toBeTruthy()
  live = snapshot('initial', 'other')
  state().resetProject()
  prompt.resolve(true)
  await Promise.resolve()
  const sent = replies.length
  if (sent) replies[0](respond({ ok: true, project: project('initial', 'project') }))
  await change
  expect(sent).toBe(0)
})

it.each(['global', 'project'] as const)('%s 切换成功使旧渲染作废，失败不打断当前画面', async (scope) => {
  const change = scope === 'global' ? state().setPython : state().setProjectPython
  const before = renderEpoch()
  const bad = change('bad')
  replies[0](respond({ error: 'no' }, 400))
  expect(await bad).toBeTruthy()
  expect(renderEpoch()).toBe(before)
  const good = change('next')
  live = snapshot(scope === 'global' ? 'next' : 'initial', 'next')
  replies[1](respond(live))
  expect(await good).toBeNull()
  expect(renderEpoch()).toBe(before + 1)
  expect(reads).toBe(0)
})

it('快速改 A 再改 B，B 尚未返回时不主动发布 A，B 失败则读回实际保存的 A', async () => {
  const before = renderEpoch()
  const a = state().setProjectPython('A')
  const b = state().setProjectPython('B')
  live = snapshot('initial', 'A')
  replies[0](respond(live))
  await a
  expect(state().env?.project?.python).toBe('initial')
  replies[1](respond({ error: 'missing' }, 400))
  expect(await b).toBeTruthy()
  expect(state().env?.project?.python).toBe('A')
  expect(reads).toBe(1)
  expect(renderEpoch()).toBeGreaterThan(before)
})

it('全局 PATCH 带回已结束的安装状态，不能让前端一直显示安装中', async () => {
  state().onProgress({ boot: 'one', attempt: 1, state: 'running', error: null, log: '' })
  const change = state().setPython('chosen')
  replies[0](respond({ ...snapshot('chosen'), attempt: 1, state: 'done' }))
  expect(await change).toBeNull()
  expect(state().env?.python).toBe('chosen')
  expect(state().installing).toBe(false)
  expect(reads).toBe(0)
})

it('更换进程后拒收旧进程的项目解释器 PATCH', async () => {
  const change = state().setProjectPython('retired')
  state().onProgress({ boot: 'two', attempt: 1, state: 'running', error: null, log: '' })
  live = snapshot('fresh', 'fresh', 'two')
  replies[0](respond({ ok: true, project: project('retired') }))
  await change
  expect(state().env?.project?.python).not.toBe('retired')
  expect(state().installing).toBe(true)
  expect(reads).toBeLessThanOrEqual(1)
})

it.each([
  ['global', false], ['project', false], ['global', true], ['project', true],
] as const)('%s 切换期间返回的旧图不能复活，新环境用同一份编辑重画（第二次选择待定 %s）', async (scope, pending) => {
  const render = useRenderStore.getState
  const edits = [{ gid: 'title', prop: 'fontsize', value: 18 }]
  const file = 'chart.pdf'
  const key = renderKey(file, edits)
  const reply = (rev: number) => ({
    rev, manifest: { stem: String(rev), size_mm: [80, 60], elements: [] },
    svg: '<svg>' + rev + '</svg>',
  })
  engineRender.mockResolvedValueOnce(reply(1))
  await render().render(file, edits)
  const fallback = render().get(key).svg
  expect(fallback).toContain('>1</svg>')
  let finish!: (value: unknown) => void
  let signal: AbortSignal | undefined
  engineRender.mockImplementationOnce((_id: string, _edits: unknown[], options: EngineRenderOptions) => {
    signal = options.signal
    return new Promise((resolve) => { finish = resolve })
  })
  const old = render().render(file, edits)
  await Promise.resolve()
  expect(signal?.aborted).toBe(false)
  const save = scope === 'global' ? state().setPython : state().setProjectPython
  const change = save('new')
  const other = pending ? save('other') : null
  live = snapshot(scope === 'global' ? 'new' : 'initial', 'new')
  replies[0](respond(live))
  expect(await change).toBeNull()
  const aborted = signal?.aborted
  finish(reply(2))
  await old
  const whileWaiting = render().get(key)
  if (other) {
    expect(state().env?.project?.python).toBe('initial')
    replies[1](respond({ error: 'missing' }, 400))
    expect(await other).toBeTruthy()
    expect(state().env?.project?.python).toBe('new')
  }
  expect(whileWaiting).toMatchObject({ stale: true, lastPatches: null, svg: fallback })
  expect(aborted).toBe(true)
  engineRender.mockResolvedValueOnce(reply(3))
  await render().render(file, edits)
  expect(render().get(key)).toMatchObject({ stale: false, svg: expect.stringContaining('>3</svg>') })
  expect(engineRender).toHaveBeenCalledTimes(3)
  expect(engineRender.mock.calls[2][1]).toEqual([{ gid: 'title', prop: 'fontsize', value: 18 }])
})

it('环境检查期间后台读取同一个解释器，仍然显示这次脚本的检查结论', async () => {
  const check = state().checkEnvironment({ script: 'plot.py' })
  await state().refresh()
  replies[0](respond({ recommendation: { decision: { current_id: 'initial' }, recommended_id: 'candidate-for-plot' } }))
  await check
  expect(state().env?.project?.recommendation?.recommended_id).toBe('candidate-for-plot')
  expect(reads).toBe(1)
})

it.each(['project', 'global'] as const)('%s 的旧写入被另一窗口抢先，读取已保存的结果并清除旧渲染', async (scope) => {
  const before = renderEpoch()
  const change = (scope === 'global' ? state().setPython : state().setProjectPython)('first')
  live = snapshot(scope === 'global' ? 'other' : 'initial', 'other')
  replies[0](respond({ code: 'environment_selection_changed', error: 'older' }, 409))
  expect(await change).toBeTruthy()
  expect(state().env?.project?.python).toBe('other')
  expect(renderEpoch()).toBe(before + 1)
  expect(reads).toBe(1)
})

it('新环境已保存但补读遇到慢请求，立即作废按旧环境发出的渲染', async () => {
  const change = state().setProjectPython('new')
  await state().refresh()
  const before = renderEpoch()
  live = snapshot('initial', 'new')
  let release!: (result: Response) => void
  let started!: () => void
  const reading = new Promise<void>((resolve) => { started = resolve })
  vi.stubGlobal('fetch', () => new Promise<Response>((resolve) => { release = resolve; started() }))
  replies[0](respond(live))
  await reading
  // 不等刷新请求返回，画布已换代。放行后还要读回新选择。
  const whileWaiting = renderEpoch()
  release(respond(live))
  await change
  expect(whileWaiting).toBe(before + 1)
  expect(state().env?.project?.python).toBe('new')
})

it('同一窗口里较早的选择被拒，不重复显示错误，也不作废新环境的图', async () => {
  const a = state().setProjectPython('first')
  const b = state().setProjectPython('latest')
  live = snapshot('initial', 'latest')
  replies[1](respond(live))
  expect(await b).toBeNull()
  const before = renderEpoch()
  replies[0](respond({ code: 'environment_selection_changed', error: 'late' }, 409))
  expect(await a).toBeNull()
  expect(state().env?.project?.python).toBe('latest')
  expect(renderEpoch()).toBe(before)
  expect(reads).toBe(0)
})

it('恢复默认解释器只重排一次面板', async () => {
  const before = renderEpoch()
  const revert = state().revertAdoptedEnvironment()
  replies[0](respond({ ok: true, project: project('default') }))
  await revert
  expect(renderEpoch()).toBe(before + 1)
  expect(state().env?.project?.python).toBe('default')
})

it('切换后旧脚本的检查失败也不提示到新环境', async () => {
  const check = state().checkEnvironment({ script: 'plot.py' })
  const change = state().setProjectPython('chosen')
  live = snapshot('initial', 'chosen')
  replies[1](respond(live))
  await change
  replies[0](respond({ error: 'old failure' }, 503))
  expect(await check).toBeNull()
  expect(state().checkingEnvironment).toBe(false)
})

it('改回的请求晚到不能收走同项目下一次采用的提示', async () => {
  const adopted = { source: 'conda', label: 'A', python_version: '3.12' } as const
  state().noteEnvironmentAdopted(adopted)
  const revert = state().revertAdoptedEnvironment()
  state().noteEnvironmentAdopted({ ...adopted, label: 'B' })
  try {
    replies[0](respond({ ok: true, project: project('default') }))
    await revert
    expect(state().adoptedEnvironment?.label).toBe('B')
  } finally {
    state().dismissAdoptedEnvironment()
  }
})
