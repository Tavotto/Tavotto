/**
 * 方案生成期间 PDF 原件被后台自动落了「用脚本重画」记号（`figure.frame = "savefig"`，什么都不改）：
 * 慢机器上它落在「发出指令」与「方案回来」之间（合并组 posix-e2e 里 change-plan.spec 卡在「图已改过」的根因）。
 * 顺序由测试直接控制：先发起（面板零修改）→ 记号落进文档 → 方案才回来。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { type ChangePlan, type ChangePlanGroup, type ChangePlanView } from '@/lib/api'
import { type PanelObject } from '@/types/document'

const createChangePlan = vi.fn()
const getChangePlan = vi.fn()
const discardChangePlan = vi.fn(async () => ({ discarded: true }))
const requestRender = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createChangePlan: (...a: unknown[]) => createChangePlan(...a),
  getChangePlan: (...a: unknown[]) => getChangePlan(...a),
  discardChangePlan: (...a: unknown[]) => discardChangePlan(...(a as [])),
}))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: (...a: unknown[]) => requestRender(...a),
}))

import { FIGURE_FRAME_VERSION } from '@/lib/figureFrame'
import { setCurrentProjectId } from '@/lib/session'
import { useDocumentStore } from './documentStore'
import { panelOf, setChangePlanUndoRunner, sourceOf, useChangePlanStore } from './changePlanStore'
import { effectiveStatus } from '@/components/changePlan/changePlanModel'
import { oldProject } from '@/test/oldProject'

const ds = () => useDocumentStore.getState()
const cps = () => useChangePlanStore.getState()

const BASE = [{ gid: 'ax.title', prop: 'fontsize', value: 9 }]
const g = (key: string, patch: { gid: string; prop: string; value: unknown }, commentId = key): ChangePlanGroup => ({
  key,
  label: `意见 ${key}`,
  comment_id: commentId,
  atomic: false,
  changes: [{ target_gid: patch.gid, prop: patch.prop, before: 1, after: 2, patch }],
  boxes: { after: [{ gid: patch.gid, box: [0.1, 0.1, 0.2, 0.2] }] },
})
const G1 = g('g1', { gid: 'ax.title', prop: 'fontsize', value: 14 })
const G2 = g('g2', { gid: 'ax.legend', prop: 'loc', value: 'upper left' })

const plan = (over: Partial<ChangePlan> = {}): ChangePlan => ({
  id: 'p1',
  version: 1,
  source: 'review',
  base: { target: 'f_p1', fingerprint: 'fp' },
  base_patches: BASE,
  candidate_patches: [
    { gid: 'ax.legend', prop: 'loc', value: 'upper left' },
    { gid: 'ax.title', prop: 'fontsize', value: 14 },
  ],
  groups: [G1, G2],
  unhandled: [{ comment_id: 'g3', reason: 'needs_script' }],
  preview: { before: '/api/change-plans/p1/before.png', after: '/api/change-plans/p1/after.png' },
  ...over,
})
const ready = (p: ChangePlan = plan(), extra: Record<string, unknown> = {}): ChangePlanView =>
  ({ plan_id: 'p1', state: 'ready', plan: p, ...extra }) as ChangePlanView

const seed = (overrides: { gid: string; prop: string; value: unknown }[] = BASE): PanelObject => {
  const p = {
    id: 'p1',
    type: 'panel',
    x: 10,
    y: 10,
    w: 80,
    h: 60,
    fileId: 'f_p1',
    fileKind: 'pdf',
    nativeW: 80,
    nativeH: 60,
    script: 'fig.py',
    figureFrame: FIGURE_FRAME_VERSION,
    overrides,
  } as PanelObject
  ds().commit(literal('放入'), (d) => {
    d.objects.push(p)
  })
  return p
}

/** 让轮询走一步（POLL_MS 之后微任务排空） */
const tick = (ms = 1300) => vi.advanceTimersByTimeAsync(ms)

const request = async () => {
  const key = await cps().requestFromReview('p1', { comments: [{ id: 'g1', text: '标题太小', author: '林悦', anchor: { kind: 'overall' } } as never] })
  return key!
}

beforeEach(async () => {
  vi.useFakeTimers()
  // 生产里由 `hooks/useKeyboard` 交进来（`runUndoRedo`）；这里直接走文档历史的 undo
  setChangePlanUndoRunner(() => ds().undo())
  createChangePlan.mockReset().mockResolvedValue({ plan_id: 'p1', state: 'running' })
  getChangePlan.mockReset()
  discardChangePlan.mockClear()
  requestRender.mockReset()
  setCurrentProjectId('pj_a')
  cps().clear()
  await ds().switchDocument(oldProject(), 'd_change_plan')
  seed()
})
afterEach(() => {
  vi.useRealTimers()
})


const statusNow = (key: string) => {
  const e = cps().entries[key]
  const p = panelOf(e)
  return effectiveStatus(e, p?.overrides ?? null, p ? sourceOf(p) : null)
}


const FRAME = { gid: 'figure', prop: 'frame', value: 'savefig' }
const NONE = plan({ base_patches: [], candidate_patches: [{ gid: 'ax.title', prop: 'fontsize', value: 14 }], groups: [G1] })

/** 先发起、记号后落、方案再回来；返回方案卡 key */
const requestThenMarker = async (extra?: () => void) => {
  ds().commit(literal('清空'), (d) => {
    ;(d.objects.find((x) => x.id === 'p1') as PanelObject).overrides = []
  })
  getChangePlan.mockResolvedValue({ plan_id: 'p1', state: 'running' })
  const key = await request()
  ds().commit(literal('用脚本重画'), (d) => {
    ;(d.objects.find((x) => x.id === 'p1') as PanelObject).overrides.push({ ...FRAME })
  })
  extra?.()
  getChangePlan.mockResolvedValue(ready(NONE))
  await tick()
  return key
}

describe('方案生成期间自动落了重画记号', () => {
  it('卡片仍是待确认，应用写进方案内容并保留记号，⌘Z 回到待确认', async () => {
    const key = await requestThenMarker()
    expect(statusNow(key)).toBe('ready')
    expect(cps().apply(key)).toBe('applied')
    const own = (panelOf(cps().entries[key]) as PanelObject).overrides
    expect(own).toContainEqual(FRAME)
    expect(own).toContainEqual({ gid: 'ax.title', prop: 'fontsize', value: 14 })
    expect(statusNow(key)).toBe('applied')
    ds().undo()
    expect(statusNow(key)).toBe('ready')
  })

  it('该过期的仍过期：生成期间用户又改了别的 override', async () => {
    const key = await requestThenMarker(() =>
      ds().commit(literal('手改'), (d) => {
        ;(d.objects.find((x) => x.id === 'p1') as PanelObject).overrides.push({ gid: 'ax.legend', prop: 'loc', value: 'lower left' })
      }),
    )
    expect(statusNow(key)).toBe('stale')
    expect(cps().apply(key)).not.toBe('applied')
  })

  it('该过期的仍过期：生成期间图换了素材', async () => {
    const key = await requestThenMarker(() =>
      ds().commit(literal('换素材'), (d) => {
        ;(d.objects.find((x) => x.id === 'p1') as PanelObject).fileId = 'f_other'
      }),
    )
    expect(statusNow(key)).toBe('stale')
  })
})
