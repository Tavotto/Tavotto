/**
 * 夹具自测（也是「怎么写异步上下文用例」的样板）：用一个玩具异步操作摆出六种时序，
 * 每种都配一个**不设防的朴素实现**作反证——夹具拦不住朴素实现，就是夹具空转（AGENTS.md：新增门禁先手工反证）。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { currentProjectId } from '@/lib/session'
import { controlledCall, deferred, drain, startInProject, switchProject, switchProjectBack } from './asyncContext'

/** 玩具「存储」：每个项目一份列表 */
function makeStore() {
  const byProject: Record<string, string[]> = { pj_a: [], pj_b: [] }
  return {
    byProject,
    add: (item: string) => {
      const pj = currentProjectId()!
      byProject[pj].push(item)
    },
  }
}

beforeEach(() => startInProject('pj_a'))

describe('夹具本身', () => {
  it('reached(n) 在第 n 次调用发生时才放行；可乱序放行', async () => {
    const c = controlledCall<[string], string>()
    const order: string[] = []
    let reached2 = false
    const w = c.reached(2).then(() => (reached2 = true))
    const p1 = c.fn('x').then((v) => order.push(`1:${v}`))
    await drain()
    expect(reached2).toBe(false)
    const p2 = c.fn('y').then((v) => order.push(`2:${v}`))
    await w
    expect(reached2).toBe(true)
    c.resolve(2, 'second')
    c.resolve(1, 'first')
    await Promise.all([p1, p2])
    expect(order).toEqual(['2:second', '1:first'])
    expect(c.calls.map((x) => x.args[0])).toEqual(['x', 'y'])
  })

  it('每次调用记下发出那一刻的项目', async () => {
    const c = controlledCall<[], void>()
    void c.fn()
    switchProject('pj_b')
    void c.fn()
    expect(c.calls.map((x) => x.project)).toEqual(['pj_a', 'pj_b'])
    c.resolveAll()
  })

  it('deferred：settled 反映是否已放行', async () => {
    const d = deferred<number>()
    expect(d.settled).toBe(false)
    d.resolve(1)
    expect(d.settled).toBe(true)
    expect(await d.promise).toBe(1)
  })
})

describe('六种时序（守卫版 vs 朴素版）', () => {
  const run = (guarded: boolean, store: ReturnType<typeof makeStore>, call: ReturnType<typeof controlledCall<[], string>>) =>
    (async () => {
      const g = captureProjectEpoch()
      const v = await call.fn()
      if (guarded && !g.still()) return
      store.add(v)
    })()

  it.each([[true], [false]])('切到另一个项目后放行旧请求（守卫=%s）', async (guarded) => {
    const store = makeStore()
    const c = controlledCall<[], string>()
    const op = run(guarded, store, c)
    await c.reached()
    switchProject('pj_b')
    c.resolve(1, 'old-from-a')
    await op
    expect(store.byProject.pj_b).toEqual(guarded ? [] : ['old-from-a'])
  })

  it.each([[true], [false]])('切走又切回（A→B→A）后放行旧请求，仍算已换代（守卫=%s）', async (guarded) => {
    const store = makeStore()
    const c = controlledCall<[], string>()
    const op = run(guarded, store, c)
    await c.reached()
    switchProject('pj_b')
    switchProjectBack()
    expect(currentProjectId()).toBe('pj_a')
    c.resolve(1, 'stale')
    await op
    expect(store.byProject.pj_a).toEqual(guarded ? [] : ['stale'])
  })

  it.each([[true], [false]])('同项目切文档：用 extra 代际挡住旧结果（守卫=%s）', async (guarded) => {
    let docId = 'doc-1'
    const written: Record<string, string[]> = { 'doc-1': [], 'doc-2': [] }
    const c = controlledCall<[], string>()
    const op = (async () => {
      const g = captureProjectEpoch(() => docId)
      const v = await c.fn()
      if (guarded && !g.still()) return
      written[docId].push(v)
    })()
    await c.reached()
    docId = 'doc-2'
    c.resolve(1, 'doc1-result')
    await op
    expect(written['doc-2']).toEqual(guarded ? [] : ['doc1-result'])
  })

  it.each([[true], [false]])('操作进行中对象被删掉：回来不复活它（守卫=%s）', async (guarded) => {
    const objects = new Map<string, { label: string }>([['o1', { label: 'before' }]])
    const c = controlledCall<[], string>()
    const op = (async () => {
      const v = await c.fn()
      const o = objects.get('o1')
      if (guarded && !o) return
      objects.set('o1', { ...(o ?? {}), label: v })
    })()
    await c.reached()
    objects.delete('o1')
    c.resolve(1, 'late')
    await op
    expect(objects.has('o1')).toBe(!guarded)
  })

  it.each([[true], [false]])('关弹窗 / 取消后放行：不再弹出结果（守卫=%s）', async (guarded) => {
    let open = true
    let shown: string | null = null
    const c = controlledCall<[], string>()
    const op = (async () => {
      const v = await c.fn()
      if (guarded && !open) return
      shown = v
    })()
    await c.reached()
    open = false
    c.resolve(1, 'result')
    await op
    expect(shown).toBe(guarded ? null : 'result')
  })

  it.each([[true], [false]])('同一操作连点两次、第二次先返回：只认最后一次（守卫=%s）', async (guarded) => {
    let seq = 0
    let shown: string | null = null
    const c = controlledCall<[], string>()
    const click = async () => {
      const mine = ++seq
      const v = await c.fn()
      if (guarded && mine !== seq) return
      shown = v
    }
    const first = click()
    const second = click()
    await c.reached(2)
    c.resolve(2, 'second')
    await second
    c.resolve(1, 'first-late')
    await first
    expect(shown).toBe(guarded ? 'second' : 'first-late')
  })
})
