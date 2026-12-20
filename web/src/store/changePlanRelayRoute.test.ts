/**
 * 「改脚本来做」也先出方案卡（ADR 0243 §七 28–29，第一期第 11 项）的前端路由：额度失败卡的主按钮在自动接力打开时改走脚本方案
 * （`mode: 'script'`，点「应用」才写脚本），没打开 / 开关关着 / 读不到时保留 #2975 的直接改脚本退路。
 * 后端（接力信号、超长请求、应用前零改动、撤销）见 `tests/test_changeplan_relay_route.py`。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { type ChangePlan, type ChangePlanView } from '@/lib/api'
import { type PanelObject } from '@/types/document'

const createChangePlan = vi.fn()
const getChangePlan = vi.fn()
const getChangePlanRelayOpen = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createChangePlan: (...a: unknown[]) => createChangePlan(...a),
  getChangePlan: (...a: unknown[]) => getChangePlan(...a),
  getChangePlanRelayOpen: (...a: unknown[]) => getChangePlanRelayOpen(...a),
  discardChangePlan: vi.fn(async () => ({ discarded: true })),
}))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: vi.fn(),
}))

import { setCurrentProjectId } from '@/lib/session'
import { connectCapsOf, connection } from '@/components/settings/testCaps'
import { useAiStore } from './aiStore'
import { useDocumentStore } from './documentStore'
import { relayOpenNow, useChangePlanStore, type ScriptFallback } from './changePlanStore'
import { oldProject } from '@/test/oldProject'

const ds = () => useDocumentStore.getState()
const cps = () => useChangePlanStore.getState()
const BASE = [{ gid: 'ax.title', prop: 'fontsize', value: 9 }]
const FALLBACK: ScriptFallback = {
  project: 'pj_a', generation: 0, prompt: '把 y 轴改成对数坐标', fileId: 'f_p1', panelId: 'p1',
  gid: null, label: null, scope: 'figure', target: '整张图', canvas: 'main', script: 'fig.py',
}
const scriptReady = {
  plan_id: 'p2',
  state: 'ready',
  plan: {
    id: 'p2', version: 1, kind: 'script', source: 'assistant', base: { target: 'f_p1', fingerprint: 'fp', script_sha256: 'aa' },
    base_patches: BASE, candidate_patches: BASE, applied: null, unhandled: [], preview: { before: '/b.png', after: '/a.png' },
    groups: [{ key: 'script', kind: 'script', label: 'x', comment_id: 'a1', atomic: true, changes: [], boxes: { after: [] }, script: { rel: 'fig.py', base_sha256: 'aa', new_sha256: 'bb', diff: '', added: 1, removed: 1 } }],
  } as unknown as ChangePlan,
} as unknown as ChangePlanView
const start = vi.fn()
const tick = (ms = 1300) => vi.advanceTimersByTimeAsync(ms)

/** 一张已经因「单次额度用完」失败的助手脚本方案卡（卡上的主按钮 = 「改脚本来做」） */
async function budgetFailedCard() {
  createChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'running' })
  getChangePlan.mockResolvedValueOnce({ plan_id: 'p1', state: 'failed', code: 'change_plan_script_agent_budget' })
  const key = (await cps().requestFromAssistant('p1', { instruction: FALLBACK.prompt }, { ...FALLBACK, canvas: ds().activeCanvasId, generation: useAiStore.getState().generation })) as string
  await tick()
  expect(cps().entries[key].failure?.code).toBe('change_plan_script_agent_budget')
  createChangePlan.mockClear()
  return key
}

beforeEach(async () => {
  vi.useFakeTimers()
  createChangePlan.mockReset()
  getChangePlan.mockReset()
  getChangePlanRelayOpen.mockReset().mockResolvedValue(false)
  start.mockReset().mockResolvedValue('accepted')
  useAiStore.setState({ start: start as never, caps: connectCapsOf([connection('tavotto-agent')], { change_plan_enabled: true }) as never, connection: 'tavotto-agent' } as never)
  setCurrentProjectId('pj_a')
  cps().clear()
  await ds().switchDocument(oldProject(), 'd_relay_route')
  const p = { id: 'p1', type: 'panel', x: 10, y: 10, w: 80, h: 60, fileId: 'f_p1', fileKind: 'pdf', nativeW: 80, nativeH: 60, script: 'fig.py', overrides: BASE } as PanelObject
  ds().commit(literal('放入'), (d) => {
    d.objects.push(p)
  })
})
afterEach(() => vi.useRealTimers())

describe('额度失败卡的「改脚本来做」', () => {
  it('接力打开：改走脚本方案（mode=script），不直接改脚本；点应用之前一个字节都没写', async () => {
    const key = await budgetFailedCard()
    getChangePlanRelayOpen.mockResolvedValue(true)
    getChangePlan.mockResolvedValue(scriptReady)
    createChangePlan.mockResolvedValue({ plan_id: 'p2', state: 'running' })
    await cps().runScript(key, { legacyOnly: true, unlessRelay: true })
    await tick()
    expect(createChangePlan).toHaveBeenCalledOnce()
    expect(createChangePlan.mock.calls[0][0]).toMatchObject({ mode: 'script', source: 'assistant' })
    expect(start).not.toHaveBeenCalled() // 直写入口（aiStore.start → /api/ai/run）一次都没碰
  })

  it('接力没打开（预算 0 / 旧网关 / 自填连接 / 读不到）：保留 #2975 的直接改脚本，不发方案请求', async () => {
    const key = await budgetFailedCard()
    getChangePlanRelayOpen.mockResolvedValue(false)
    await cps().runScript(key, { legacyOnly: true, unlessRelay: true })
    await tick()
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(start).toHaveBeenCalledOnce()
  })

  it('接力打开但方案卡开关关着：不改行为（直接改脚本），也不去问后端', async () => {
    const key = await budgetFailedCard()
    getChangePlanRelayOpen.mockResolvedValue(true)
    useAiStore.setState({ caps: connectCapsOf([connection('tavotto-agent')], { change_plan_enabled: false }) as never })
    getChangePlanRelayOpen.mockClear()
    await cps().runScript(key, { legacyOnly: true, unlessRelay: true })
    await tick()
    expect(getChangePlanRelayOpen).not.toHaveBeenCalled()
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(start).toHaveBeenCalledOnce()
  })

  it('没带 unlessRelay 的 legacyOnly（脚本方案被后端拒 / 连接用不了的自动落回）：永远直写，不问接力、不起方案（防循环）', async () => {
    const key = await budgetFailedCard()
    getChangePlanRelayOpen.mockResolvedValue(true)
    getChangePlanRelayOpen.mockClear()
    await cps().runScript(key, { legacyOnly: true })
    await tick()
    expect(getChangePlanRelayOpen).not.toHaveBeenCalled()
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(start).toHaveBeenCalledOnce()
  })
})

describe('relayOpenNow', () => {
  it('带的是此刻选中的连接；没有连接视图时当关', async () => {
    getChangePlanRelayOpen.mockResolvedValue(true)
    expect(await relayOpenNow()).toBe(true)
    expect(getChangePlanRelayOpen).toHaveBeenCalledWith('tavotto-agent')
  })
})
