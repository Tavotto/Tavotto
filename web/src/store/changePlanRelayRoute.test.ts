/**
 * 「改脚本来做」也先出方案卡（ADR 0243 §七 28–29，第一期第 11 项）的前端路由：额度失败卡的主按钮在自动接力打开时改走脚本方案
 * （`mode: 'script'`，点「应用」才写脚本），没打开 / 开关关着 / 读不到时保留 #2975 的直接改脚本退路。
 * 后端（接力信号、超长请求、应用前零改动、撤销）见 `tests/test_changeplan_relay_route.py`。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { EngineError, type ChangePlan, type ChangePlanView } from '@/lib/api'
import { type PanelObject } from '@/types/document'

const createChangePlan = vi.fn()
const getChangePlan = vi.fn()
const getChangePlanRelayOpen = vi.fn()
const supersedeChangePlan = vi.fn()
const restage = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createChangePlan: (...a: unknown[]) => createChangePlan(...a),
  getChangePlan: (...a: unknown[]) => getChangePlan(...a),
  getChangePlanRelayOpen: (...a: unknown[]) => getChangePlanRelayOpen(...a),
  supersedeChangePlan: (...a: unknown[]) => supersedeChangePlan(...a),
  restageChangePlanAttachments: (...a: unknown[]) => restage(...a),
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
  restage.mockReset()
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

const REFS = [{ kind: 'image' as const, name: 'a.png', ext: 'png', thumb: 'data:image/png;base64,AA' }]
/** 一张带参考图的脚本方案卡（暂存 id 已交给后端、卡上只记「带图」）：额度失败 */
async function budgetFailedCardWithRefs() {
  createChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'running' })
  getChangePlan.mockResolvedValueOnce({ plan_id: 'p1', state: 'failed', code: 'change_plan_script_agent_budget' })
  const key = (await cps().requestFromAssistant('p1', { instruction: FALLBACK.prompt, attachments: ['srv1'], refViews: REFS }, { ...FALLBACK, canvas: ds().activeCanvasId, generation: useAiStore.getState().generation })) as string
  await tick()
  createChangePlan.mockClear()
  return key
}

describe('带参考图的脚本方案（ADR 0243 §七 28）', () => {
  it('带图的请求直接出脚本方案：只发 attachments（暂存 id），不先发图内方案；受理后卡上清掉暂存 id、只记「带图」', async () => {
    createChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'running' })
    getChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'running', phase: 'agent' })
    const key = (await cps().requestFromAssistant('p1', { instruction: '照这张图', attachments: ['srv1'], refViews: REFS }, { ...FALLBACK, canvas: ds().activeCanvasId, generation: useAiStore.getState().generation })) as string
    expect(createChangePlan).toHaveBeenCalledOnce()
    expect(createChangePlan.mock.calls[0][0]).toMatchObject({ mode: 'script', attachments: ['srv1'] })
    expect(cps().entries[key].request).toMatchObject({ refs: true, attachments: undefined })
    expect(cps().entries[key].request.refViews).toEqual(REFS)
  })

  it('不带图：请求里没有 attachments / attachments_from（与改动前一致）', async () => {
    const key = await budgetFailedCard()
    expect(cps().entries[key].request.refs).toBeUndefined()
    createChangePlan.mockResolvedValue({ plan_id: 'p3', state: 'running' })
    getChangePlanRelayOpen.mockResolvedValue(true)
    await cps().runScript(key, { legacyOnly: true, unlessRelay: true })
    expect(createChangePlan.mock.calls[0][0]).not.toHaveProperty('attachments')
    expect(createChangePlan.mock.calls[0][0]).not.toHaveProperty('attachments_from')
  })

  it('失败卡转脚本方案：沿用旧方案私有目录里的图（attachments_from = 旧方案 id）', async () => {
    const key = await budgetFailedCardWithRefs()
    getChangePlanRelayOpen.mockResolvedValue(true)
    createChangePlan.mockResolvedValue({ plan_id: 'p2', state: 'running' })
    await cps().runScript(key, { legacyOnly: true, unlessRelay: true })
    expect(createChangePlan).toHaveBeenCalledOnce()
    expect(createChangePlan.mock.calls[0][0]).toMatchObject({ mode: 'script', attachments_from: 'p1' })
    expect(createChangePlan.mock.calls[0][0]).not.toHaveProperty('attachments')
  })

  it('接力关、失败卡「改脚本来做」的直写退路：先把图从方案目录复制回暂存区，再照常直写，图一张不少', async () => {
    const key = await budgetFailedCardWithRefs()
    getChangePlanRelayOpen.mockResolvedValue(false)
    restage.mockResolvedValue([{ id: 'new1', kind: 'image', name: 'a.png' }])
    await cps().runScript(key, { legacyOnly: true, unlessRelay: true })
    await tick()
    expect(restage).toHaveBeenCalledWith('p1')
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(start).toHaveBeenCalledOnce()
    expect(start.mock.calls[0][0].attachments).toEqual([{ id: 'new1', kind: 'image', name: 'a.png', ext: 'png', thumb: REFS[0].thumb }])
  })

  it('受理后被判「这条路不适用」（ASSISTANT_FALLTHROUGH）：同样先复制回暂存区再直写', async () => {
    createChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'running' })
    getChangePlan.mockResolvedValueOnce({ plan_id: 'p1', state: 'failed', code: 'change_plan_script_unsupported' })
    restage.mockResolvedValue([{ id: 'new2', kind: 'image', name: 'a.png' }])
    await cps().requestFromAssistant('p1', { instruction: FALLBACK.prompt, attachments: ['srv1'], refViews: REFS }, { ...FALLBACK, canvas: ds().activeCanvasId, generation: useAiStore.getState().generation })
    await tick()
    expect(restage).toHaveBeenCalledWith('p1')
    expect(start).toHaveBeenCalledOnce()
    expect(start.mock.calls[0][0].attachments).toMatchObject([{ id: 'new2' }])
  })

  it('复制回暂存区失败：才退回失败卡，不起直写', async () => {
    const key = await budgetFailedCardWithRefs()
    getChangePlanRelayOpen.mockResolvedValue(false)
    restage.mockRejectedValue(new Error('down'))
    expect(await cps().runScript(key, { legacyOnly: true, unlessRelay: true })).toBe(false)
    expect(start).not.toHaveBeenCalled()
    expect(cps().entries[key].status).toBe('failed')
  })

  it('不带图的直写不碰 restage', async () => {
    const key = await budgetFailedCard()
    getChangePlanRelayOpen.mockResolvedValue(false)
    await cps().runScript(key, { legacyOnly: true, unlessRelay: true })
    expect(restage).not.toHaveBeenCalled()
    expect(start.mock.calls[0][0]).not.toHaveProperty('attachments')
  })

  it('重新生成：先发新方案（attachments_from = 旧方案 id），再放弃旧的', async () => {
    const key = await budgetFailedCardWithRefs()
    const order: string[] = []
    createChangePlan.mockImplementation(async () => {
      order.push('create')
      return { plan_id: 'p9', state: 'running' }
    })
    const { discardChangePlan } = await import('@/lib/api')
    vi.mocked(discardChangePlan).mockImplementation(async () => {
      order.push('discard')
      return { discarded: true }
    })
    await cps().regenerate(key)
    expect(createChangePlan.mock.calls[0][0]).toMatchObject({ mode: 'script', attachments_from: 'p1' })
    expect(order.slice(0, 2)).toEqual(['create', 'discard'])
  })

  it('重新生成被同步拒绝（没有新 planId）：不放弃旧方案；失败卡的重试沿用旧方案的图，受理后才放弃旧方案', async () => {
    const key = await budgetFailedCardWithRefs()
    const { discardChangePlan } = await import('@/lib/api')
    vi.mocked(discardChangePlan).mockClear()
    createChangePlan.mockRejectedValueOnce(new EngineError('x', '', 'change_plan_no_connection', ''))
    const failedKey = await cps().regenerate(key)
    expect(discardChangePlan).not.toHaveBeenCalled()
    expect(cps().entries[failedKey as string].status).toBe('failed')
    expect(cps().entries[failedKey as string].planId).toBeUndefined()
    // 重试：仍从旧方案 p1 取图；这次受理 → 照常放弃旧方案
    createChangePlan.mockResolvedValueOnce({ plan_id: 'p9', state: 'running' })
    await cps().regenerate(failedKey as string)
    expect(createChangePlan.mock.calls.at(-1)?.[0]).toMatchObject({ mode: 'script', attachments_from: 'p1' })
    expect(vi.mocked(discardChangePlan).mock.calls.map((c) => c[0])).toContain('p1')
  })

  it('重新生成被同步拒绝后走直写退路：从保留下来的旧方案把图复制回暂存区', async () => {
    const key = await budgetFailedCardWithRefs()
    createChangePlan.mockRejectedValueOnce(new EngineError('x', '', 'change_plan_no_connection', ''))
    const failedKey = (await cps().regenerate(key)) as string
    getChangePlanRelayOpen.mockResolvedValue(false)
    restage.mockResolvedValue([{ id: 'new3', kind: 'image', name: 'a.png' }])
    await cps().runScript(failedKey, { legacyOnly: true, unlessRelay: true })
    await tick()
    expect(restage).toHaveBeenCalledWith('p1')
    expect(start.mock.calls[0][0].attachments).toMatchObject([{ id: 'new3' }])
  })
})

describe('生成中追加消息时新附的图', () => {
  it('追加（supersede）带上新附的暂存 id；不附图时请求里没有 attachments', async () => {
    createChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'running' })
    getChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'running', phase: 'agent' })
    supersedeChangePlan.mockResolvedValue({ plan_id: 'p5', state: 'running' })
    const fb = { ...FALLBACK, canvas: ds().activeCanvasId, generation: useAiStore.getState().generation }
    const key = (await cps().requestFromAssistant('p1', { instruction: '先这样', attachments: ['srv1'], refViews: REFS }, fb)) as string
    await cps().requestFromAssistant('p1', { instruction: '再照这张', attachments: ['srv2'], refViews: REFS }, fb)
    expect(supersedeChangePlan.mock.calls[0][1]).toMatchObject({ instruction: '再照这张', attachments: ['srv2'] })
    expect(cps().entries[key].request.refViews).toHaveLength(2)
    await cps().requestFromAssistant('p1', { instruction: '纯文字补一句' }, fb)
    // 追加后卡换成新一代；第二次追加（不带图）请求里没有 attachments
    expect(supersedeChangePlan.mock.calls[1][1]).not.toHaveProperty('attachments')
  })
})

describe('relayOpenNow', () => {
  it('带的是此刻选中的连接；没有连接视图时当关', async () => {
    getChangePlanRelayOpen.mockResolvedValue(true)
    expect(await relayOpenNow()).toBe(true)
    expect(getChangePlanRelayOpen).toHaveBeenCalledWith('tavotto-agent')
  })
})
