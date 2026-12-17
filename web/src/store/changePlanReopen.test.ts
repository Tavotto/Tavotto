/**
 * 已应用的修改方案卡，回首页再进同一个项目（同一份排版从磁盘重新载入）后仍是「已应用」（#2892）：
 * 卡片状态从文档里持久化的事实推出（这张图此刻的修改 == 应用时写下的那一份），不靠内存里那次应用的载入代。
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

const seed = (overrides = BASE): PanelObject => {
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
const readyEntry = async () => {
  getChangePlan.mockResolvedValue(ready())
  const key = await request()
  await tick()
  return key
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


const reopen = async (docId = 'd_reopened') => {
  // 回首页再进：同一份排版从磁盘重新载入（图的 id 与修改都在文件里），载入代与文档 id 都换了
  await ds().switchDocument(structuredClone(ds().doc), docId)
}
const statusNow = (key: string) => {
  const e = cps().entries[key]
  const p = panelOf(e)
  return effectiveStatus(e, p?.overrides ?? null, p ? sourceOf(p) : null)
}

describe('重开项目后的已应用方案卡', () => {
  it('应用 → 重新载入同一份排版：仍是「已应用」，不是「图已改过」', async () => {
    const key = await readyEntry()
    expect(cps().apply(key)).toBe('applied')
    expect(statusNow(key)).toBe('applied')
    await reopen()
    expect(statusNow(key)).toBe('applied')
  })

  it('重开后素材的修订（mtime）变了：已应用的卡仍是「已应用」', async () => {
    const key = await readyEntry()
    cps().apply(key)
    await reopen()
    const e = cps().entries[key]
    const p = panelOf(e)!
    expect(effectiveStatus({ ...e, source: { ...e.source, mtime: 1 } }, p.overrides, { ...sourceOf(p), mtime: 2 })).toBe('applied')
  })

  it('重开后这张图又被手改过：不再冒充已应用（图已改过）', async () => {
    const key = await readyEntry()
    cps().apply(key)
    await reopen()
    ds().commit(literal('手改'), (d) => {
      ;(d.objects.find((x) => x.id === 'p1') as PanelObject).overrides = [{ gid: 'ax.title', prop: 'fontsize', value: 40 }]
    })
    expect(statusNow(key)).toBe('stale')
  })

  it('重开后换成了别的素材（同 id 的图，文件不同）：不算已应用', async () => {
    const key = await readyEntry()
    cps().apply(key)
    await reopen()
    ds().commit(literal('换图'), (d) => {
      ;(d.objects.find((x) => x.id === 'p1') as PanelObject).fileId = 'f_other'
    })
    expect(statusNow(key)).toBe('stale')
  })

  it('待确认的卡在重新载入后照旧：不借用别份文档里的图', async () => {
    const key = await readyEntry()
    await reopen()
    expect(panelOf(cps().entries[key])).toBeNull()
  })
})
