/**
 * 画布级请求扇出的单图方案卡（ADR 0235 第 1 期）：整条都要改脚本 / 都不是改图的要求时**不自动续走**改脚本
 * （一次最多几张图，不能同时起一串改脚本的 Agent）；没带 `canvasInstruction` 的普通助手卡照旧自动续走（对照）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { EngineError, type ChangePlan, type ChangePlanView } from '@/lib/api'
import { emptyProject, type PanelObject } from '@/types/document'

const createChangePlan = vi.fn()
const getChangePlan = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createChangePlan: (...a: unknown[]) => createChangePlan(...a),
  getChangePlan: (...a: unknown[]) => getChangePlan(...a),
  discardChangePlan: vi.fn(async () => ({ discarded: true })),
}))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: vi.fn(),
}))

import { setCurrentProjectId } from '@/lib/session'
import { useAiStore } from './aiStore'
import { useDocumentStore } from './documentStore'
import { useChangePlanStore, type ScriptFallback } from './changePlanStore'

const ds = () => useDocumentStore.getState()
const cps = () => useChangePlanStore.getState()
const BASE = [{ gid: 'ax.title', prop: 'fontsize', value: 9 }]
const onlyScript = (reason: string): ChangePlan => ({
  id: 'p1', version: 1, source: 'assistant', base: { target: 'f_p1', fingerprint: 'fp' }, base_patches: BASE, candidate_patches: BASE,
  groups: [], unhandled: [{ comment_id: 'a1', reason }], preview: { before: '/b.png', after: '/a.png' },
}) as unknown as ChangePlan
const ready = (p: ChangePlan): ChangePlanView => ({ plan_id: 'p1', state: 'ready', plan: p, code: 'change_plan_empty' }) as unknown as ChangePlanView
const fallback = (): ScriptFallback => ({ project: 'pj_a', generation: useAiStore.getState().generation, prompt: '把图例挪到右上角', fileId: 'f_p1', panelId: 'p1', gid: null, label: null, scope: 'figure', target: '整图', canvas: ds().activeCanvasId, script: 'fig.py' })
const tick = (ms = 1300) => vi.advanceTimersByTimeAsync(ms)
const start = vi.fn()

beforeEach(async () => {
  vi.useFakeTimers()
  createChangePlan.mockReset().mockResolvedValue({ plan_id: 'p1', state: 'running' })
  getChangePlan.mockReset()
  start.mockReset().mockResolvedValue('accepted')
  useAiStore.setState({ start: start as never })
  setCurrentProjectId('pj_a')
  cps().clear()
  await ds().switchDocument(emptyProject(), 'd_fanout')
  ds().commit(literal('放入'), (d) => {
    d.objects.push({ id: 'p1', type: 'panel', x: 10, y: 10, w: 80, h: 60, fileId: 'f_p1', fileKind: 'pdf', nativeW: 80, nativeH: 60, script: 'fig.py', overrides: BASE } as PanelObject)
  })
})
afterEach(() => vi.useRealTimers())

describe('扇出的批卡不自动续走改脚本', () => {
  for (const reason of ['needs_script', 'out_of_scope']) {
    it(`整条都是 ${reason}：不起改脚本的 Agent，留失败卡由用户逐张点`, async () => {
      getChangePlan.mockResolvedValue(ready(onlyScript(reason)))
      const key = await cps().requestFromCanvas('p1', { instruction: '把图例挪到右上角', canvasInstruction: '整理这几张图', batch: 'b1' }, fallback())
      await tick()
      expect(start).not.toHaveBeenCalled()
      expect(cps().entries[key as string]).toMatchObject({ status: 'failed', failure: { code: 'change_plan_empty' } })
    })
  }

  it('对照：同样的方案，普通助手卡（没有 canvasInstruction）照旧自动续走', async () => {
    // 脚本方案这条路在这里不适用：落回现有的直接改脚本（与 changePlanAssistant.test.ts 同一个桩）
    createChangePlan.mockImplementation(async (body: { mode?: string }) => {
      if (body.mode === 'script') throw new EngineError('x', '', 'change_plan_script_unsupported', '')
      return { plan_id: 'p1', state: 'running' }
    })
    getChangePlan.mockResolvedValue(ready(onlyScript('needs_script')))
    const key = await cps().requestFromAssistant('p1', { instruction: '把图例挪到右上角' }, fallback())
    await tick()
    expect(start).toHaveBeenCalledOnce()
    expect(cps().entries[key as string].status).toBe('handoff')
  })
})
