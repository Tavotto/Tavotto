/**
 * 脚本方案生成中追加一句话 / 点「停止」（ADR 0243 §六 24，第一期第 9 项前端）：
 * 追加 = 调 supersede、同一张卡（同一个 key）换上新一代的 planId 继续轮询，卡上的原话变成「原话；补充」，旧一代收尾报 `change_plan_superseded` 不打成失败；
 * 停止 = 调 stop、同一个 planId 轮询到终态（有改动 = 未完成卡，没有 = 已停止的中性失败卡）；图内方案生成中追加仍被拒。后端在 `tests/test_changeplan_supersede.py`，这里只桩 api。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { EngineError, type ChangePlan, type ChangePlanView } from '@/lib/api'
import { emptyProject, type PanelObject } from '@/types/document'

const createChangePlan = vi.fn()
const getChangePlan = vi.fn()
const supersedeChangePlan = vi.fn()
const stopChangePlan = vi.fn()
const discardChangePlan = vi.fn(async () => ({ discarded: true }))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createChangePlan: (...a: unknown[]) => createChangePlan(...a),
  getChangePlan: (...a: unknown[]) => getChangePlan(...a),
  supersedeChangePlan: (...a: unknown[]) => supersedeChangePlan(...a),
  stopChangePlan: (...a: unknown[]) => stopChangePlan(...a),
  discardChangePlan: (...a: unknown[]) => discardChangePlan(...(a as [])),
}))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: vi.fn(),
}))

import { setCurrentProjectId } from '@/lib/session'
import { failureAction, failureText } from '@/components/changePlan/changePlanModel'
import { useAiStore } from './aiStore'
import { useDocumentStore } from './documentStore'
import { useChangePlanStore, type ScriptFallback } from './changePlanStore'

const ds = () => useDocumentStore.getState()
const cps = () => useChangePlanStore.getState()
const BASE = [{ gid: 'ax.title', prop: 'fontsize', value: 9 }]
const DIFF = '--- fig.py (修改前)\n+++ fig.py (修改后)\n@@ -1,3 +1,3 @@\n a\n-ax.set_title("old")\n+ax.set_title("new")\n c\n'
const scriptPlan = (id: string, over: Partial<ChangePlan> = {}): ChangePlan => ({
  id,
  version: 1,
  kind: 'script',
  source: 'assistant',
  base: { target: 'f_p1', fingerprint: 'fp', script_sha256: 'aa' },
  base_patches: BASE,
  candidate_patches: BASE,
  applied: null,
  groups: [{ key: 'script', kind: 'script', label: '改标题', comment_id: 'a1', atomic: true, changes: [], boxes: { after: [] }, script: { rel: 'fig.py', base_sha256: 'aa', new_sha256: 'bb', diff: DIFF, added: 1, removed: 1 } }],
  unhandled: [],
  preview: { before: '/b.png', after: '/a.png' },
  ...over,
})
const FALLBACK: ScriptFallback = { project: 'pj_a', generation: 0, prompt: '把标题改大', fileId: 'f_p1', panelId: 'p1', gid: null, label: null, scope: 'figure', target: '整张图', canvas: 'main', script: 'fig.py' }
const tick = (ms = 1300) => vi.advanceTimersByTimeAsync(ms)
const running = (id: string) => ({ plan_id: id, state: 'running', phase: 'agent' }) as ChangePlanView

beforeEach(async () => {
  vi.useFakeTimers()
  // 图内方案这条路不适用 → 落到脚本方案（plan p1 一直在生成）
  createChangePlan.mockReset().mockImplementation(async (b: { mode?: string }) => {
    if (b.mode === 'script') return { plan_id: 'p1', state: 'running' }
    throw new EngineError('x', '', 'change_plan_too_large', '')
  })
  getChangePlan.mockReset().mockImplementation(async (id: string) => running(id))
  supersedeChangePlan.mockReset().mockResolvedValue({ plan_id: 'p2', state: 'running' })
  stopChangePlan.mockReset().mockResolvedValue(undefined)
  setCurrentProjectId('pj_a')
  useAiStore.setState({ start: vi.fn() as never })
  cps().clear()
  await ds().switchDocument(emptyProject(), 'd_supersede')
  ds().commit(literal('放入'), (d) => {
    d.objects.push({ id: 'p1', type: 'panel', x: 10, y: 10, w: 80, h: 60, fileId: 'f_p1', fileKind: 'pdf', nativeW: 80, nativeH: 60, script: 'fig.py', overrides: BASE } as PanelObject)
  })
})
afterEach(() => vi.useRealTimers())

/** 发出第一句，落到一张生成中的脚本方案卡（planId = p1） */
async function startScriptPlan() {
  const key = (await cps().requestFromAssistant('p1', { instruction: '把标题改大' }, { ...FALLBACK, canvas: ds().activeCanvasId, generation: useAiStore.getState().generation })) as string
  await tick(10)
  expect(cps().entries[key]).toMatchObject({ status: 'generating', planId: 'p1' })
  expect(cps().entries[key].request.mode).toBe('script')
  return key
}

describe('生成中追加一句话', () => {
  it('同一张卡：调 supersede、换上新 planId、原话变「原话；补充」，不出第二张卡', async () => {
    const key = await startScriptPlan()
    const out = await cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)
    expect(out).toBe(key)
    expect(supersedeChangePlan).toHaveBeenCalledOnce()
    expect(supersedeChangePlan.mock.calls[0][0]).toBe('p1')
    expect(supersedeChangePlan.mock.calls[0][1]).toMatchObject({ instruction: '再加图例', id: 'f_p1' })
    expect(cps().order).toEqual([key])
    expect(cps().entries[key]).toMatchObject({ planId: 'p2', status: 'generating', instruction: '把标题改大；再加图例', supplements: ['再加图例'] })
    expect(createChangePlan).toHaveBeenCalledTimes(2) // 图内方案（被拒）+ 脚本方案；追加没有再创建
  })

  it('换 planId 之后旧一代的轮询停下；新一代出卡仍是这一张', async () => {
    const key = await startScriptPlan()
    await cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)
    getChangePlan.mockClear()
    await tick()
    expect(getChangePlan.mock.calls.map((c) => c[0]).every((id) => id === 'p2')).toBe(true)
    getChangePlan.mockImplementation(async (id: string) => ({ plan_id: id, state: 'ready', plan: scriptPlan(id) }) as ChangePlanView)
    await tick()
    expect(cps().entries[key]).toMatchObject({ status: 'ready', planId: 'p2' })
    expect(cps().order).toEqual([key])
  })

  it('追加请求的回包还在路上时旧一代先报 change_plan_superseded：不打成失败，等换了 planId 再说', async () => {
    const key = await startScriptPlan()
    let release!: (v: unknown) => void
    supersedeChangePlan.mockImplementation(() => new Promise((r) => (release = r)))
    getChangePlan.mockImplementation(async (id: string) => (id === 'p1' ? ({ plan_id: 'p1', state: 'failed', code: 'change_plan_superseded' } as ChangePlanView) : running(id)))
    const sent = cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)
    await tick()
    expect(cps().entries[key].status).toBe('generating')
    expect(cps().entries[key].failure).toBeUndefined()
    release({ plan_id: 'p2', state: 'running' })
    await sent
    await tick()
    expect(cps().entries[key]).toMatchObject({ status: 'generating', planId: 'p2' })
  })

  it('追加途中不能再追加 / 停止（防连发）：第二句不发请求', async () => {
    await startScriptPlan()
    let release!: (v: unknown) => void
    supersedeChangePlan.mockImplementation(() => new Promise((r) => (release = r)))
    const first = cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)
    expect(await cps().requestFromAssistant('p1', { instruction: '第三句' }, FALLBACK)).toBeNull()
    expect(supersedeChangePlan).toHaveBeenCalledOnce()
    release({ plan_id: 'p2', state: 'running' })
    await first
  })

  it('后端不收（已经收尾 / 别的会话占着脚本）：返回 null，输入框的话留着；卡照旧生成中、还能再追加', async () => {
    const key = await startScriptPlan()
    supersedeChangePlan.mockRejectedValueOnce(new EngineError('x', '', 'change_plan_busy', ''))
    expect(await cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)).toBeNull()
    expect(cps().entries[key]).toMatchObject({ status: 'generating', planId: 'p1', instruction: '把标题改大' })
    expect(cps().entries[key].superseding).toBeUndefined()
    expect(await cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)).toBe(key)
  })

  it('连追两句：补充按先后接在原话后面，支持再次替代（planId 依次换）', async () => {
    const key = await startScriptPlan()
    await cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)
    supersedeChangePlan.mockResolvedValueOnce({ plan_id: 'p3', state: 'running' })
    await cps().requestFromAssistant('p1', { instruction: '字号 8pt' }, FALLBACK)
    expect(supersedeChangePlan.mock.calls[1][0]).toBe('p2')
    expect(cps().entries[key]).toMatchObject({ planId: 'p3', instruction: '把标题改大；再加图例；字号 8pt', supplements: ['再加图例', '字号 8pt'] })
  })

  it('图内方案生成中追加仍被拒（返回 null、不调 supersede）', async () => {
    createChangePlan.mockReset().mockResolvedValue({ plan_id: 'f1', state: 'running' })
    const key = (await cps().requestFromAssistant('p1', { instruction: '把标题改大' }, FALLBACK)) as string
    await tick(10)
    expect(cps().entries[key]).toMatchObject({ status: 'generating' })
    expect(cps().entries[key].request.mode).toBeUndefined()
    expect(await cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)).toBeNull()
    expect(supersedeChangePlan).not.toHaveBeenCalled()
  })
})

describe('停止', () => {
  it('调 stop（同一个 planId），卡仍在轮询；有改动 = 落成未完成卡（继续完成 / 应用已完成部分用的就是它）', async () => {
    const key = await startScriptPlan()
    await cps().stop(key)
    expect(stopChangePlan).toHaveBeenCalledWith('p1')
    expect(cps().entries[key]).toMatchObject({ status: 'generating', stopping: true })
    getChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'ready', plan: scriptPlan('p1', { incomplete: { reason: 'stopped' } }) } as ChangePlanView)
    await tick()
    const e = cps().entries[key]
    expect(e.status).toBe('ready')
    expect(e.plan?.incomplete).toEqual({ reason: 'stopped' })
    expect(e.stopping).toBeUndefined()
  })

  it('没有改动 = 失败码 change_plan_stopped：中性一句「已停止。」、下一步只有收起（不给重试 / 改脚本做）', async () => {
    const key = await startScriptPlan()
    await cps().stop(key)
    getChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'failed', code: 'change_plan_stopped' } as ChangePlanView)
    await tick()
    const e = cps().entries[key]
    expect(e).toMatchObject({ status: 'failed', failure: { code: 'change_plan_stopped' } })
    expect(failureText('change_plan_stopped')).toBe('已停止。')
    expect(failureAction('change_plan_stopped')).toBe('dismiss')
  })

  it('停止期间不再接受追加（后端会拒）；重复点只发一次', async () => {
    const key = await startScriptPlan()
    await cps().stop(key)
    await cps().stop(key)
    expect(stopChangePlan).toHaveBeenCalledOnce()
    expect(await cps().requestFromAssistant('p1', { instruction: '再加图例' }, FALLBACK)).toBeNull()
    expect(supersedeChangePlan).not.toHaveBeenCalled()
  })

  it('停止没送到（断线）：按钮回来可以再点；任务已落定（change_plan_unknown）：留给轮询读结果', async () => {
    const key = await startScriptPlan()
    stopChangePlan.mockRejectedValueOnce(new TypeError('down'))
    await cps().stop(key)
    expect(cps().entries[key].stopping).toBeUndefined()
    stopChangePlan.mockRejectedValueOnce(new EngineError('x', '', 'change_plan_unknown', ''))
    await cps().stop(key)
    expect(cps().entries[key].stopping).toBe(true)
  })

  it('图内方案没有「停止」：stop 不发请求', async () => {
    createChangePlan.mockReset().mockResolvedValue({ plan_id: 'f1', state: 'running' })
    const key = (await cps().requestFromAssistant('p1', { instruction: '把标题改大' }, FALLBACK)) as string
    await tick(10)
    await cps().stop(key)
    expect(stopChangePlan).not.toHaveBeenCalled()
  })
})
