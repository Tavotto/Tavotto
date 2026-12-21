import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { PanelObject } from '@/types/document'
import { fetchRuntimeAssets, fetchRuntimeStatus } from '@/lib/api'
import { useRuntimeAssetStore } from './runtimeAssetStore'

vi.mock('@/lib/api', () => ({
  fetchRuntimeStatus: vi.fn(),
  fetchRuntimeAssets: vi.fn(),
}))

const mockFetch = vi.mocked(fetchRuntimeStatus)
const mockAssets = vi.mocked(fetchRuntimeAssets)

const runtimePanel = (fileId = 'runtime:fig.py#fig'): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    fileId,
    fileKind: 'runtime',
    nativeW: 100,
    nativeH: 80,
    x: 0,
    y: 0,
    w: 100,
    h: 80,
    source: {
      script: 'fig.py',
      entry: '__main__',
      stem: 'fig',
      captureSource: 'pyplot',
      fingerprint: 'sha256:x',
      sizeMm: [100, 80],
    },
    overrides: [],
  }) as PanelObject

const flush = () => new Promise((r) => setTimeout(r, 0))

beforeEach(() => {
  useRuntimeAssetStore.getState().clear()
  mockFetch.mockReset()
})

describe('runtimeAssetStore', () => {
  it('A 的旧查询结束不能删除 B 的同名请求，切换与刷新应及时取消读取', async () => {
    let finish!: () => void
    mockFetch.mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({ status: 'fresh', cached: true } as never)
    })).mockImplementation(() => new Promise(() => {}))
    const st = useRuntimeAssetStore.getState()
    const panel = runtimePanel()
    st.ensure(panel)
    st.clear()
    st.ensure(panel)
    finish()
    await flush()
    st.ensure(panel)
    expect(mockFetch).toHaveBeenCalledTimes(2)
    expect(mockFetch.mock.calls[0][2]?.aborted).toBe(true)
    expect(mockFetch.mock.calls[1][2]?.aborted).toBe(false)
    st.invalidate([panel.fileId])
    expect(mockFetch.mock.calls[1][2]?.aborted).toBe(true)
    st.ensure(panel)
    st.markFresh(panel.fileId)
    expect(mockFetch.mock.calls[2][2]?.aborted).toBe(true)
    expect(useRuntimeAssetStore.getState().byId[panel.fileId].status).toBe('fresh')
  })

  it('ensure 只查询一次并带上文档描述块（恢复线索）', async () => {
    mockFetch.mockResolvedValue({
      id: 'runtime:fig.py#fig', status: 'fresh', script: 'fig.py',
      stem: 'fig', entry: '__main__', registered: true, cached: true,
    })
    const st = useRuntimeAssetStore.getState()
    st.ensure(runtimePanel())
    st.ensure(runtimePanel())
    await flush()
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    expect(mockFetch).toHaveBeenCalledTimes(1)
    expect(mockFetch).toHaveBeenCalledWith('runtime:fig.py#fig', {
      script: 'fig.py',
      stem: 'fig',
    }, expect.any(AbortSignal), undefined)
    expect(useRuntimeAssetStore.getState().byId['runtime:fig.py#fig']).toEqual({
      status: 'fresh', cached: true, registered: true, checked: true, profile: 'safe',
    })
  })

  it('后端说 native 就记 native——离线角标靠它（ADR 0021 §9）', async () => {
    mockFetch.mockResolvedValue({
      id: 'runtime:fig.py#fig', status: 'fresh', script: 'fig.py',
      stem: 'fig', entry: '__main__', registered: true, cached: true,
      execution_profile: 'native',
    })
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    await flush()
    expect(useRuntimeAssetStore.getState().byId['runtime:fig.py#fig'].profile).toBe('native')
  })

  it('**未知不等于 native**：老后端不给这个字段时按 safe 记', async () => {
    // 反过来的话，每一个普通 runtime 面板都会挂上「会话已结束」的角标
    mockFetch.mockResolvedValue({
      id: 'runtime:fig.py#fig', status: 'fresh', script: 'fig.py',
      stem: 'fig', entry: '__main__', registered: true, cached: true,
    })
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    await flush()
    expect(useRuntimeAssetStore.getState().byId['runtime:fig.py#fig'].profile).toBe('safe')
  })

  it('非 runtime 面板绝不查询', () => {
    const file = { ...runtimePanel('Fig1.pdf'), fileKind: 'pdf' } as PanelObject
    useRuntimeAssetStore.getState().ensure(file)
    expect(mockFetch).not.toHaveBeenCalled()
  })

  it('查询失败按 needs_rerun 处理，绝不猜成新鲜', async () => {
    mockFetch.mockRejectedValue(new Error('404'))
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    await flush()
    expect(useRuntimeAssetStore.getState().byId['runtime:fig.py#fig']).toEqual({
      status: 'needs_rerun', cached: false, registered: null, checked: true,
      // 查询失败时同样按 safe：不猜成 native，也就不会误挂「会话已结束」
      profile: 'safe',
    })
  })

  it('渲染成功 → fresh；一次重跑失败 → rerun_failed（该状态唯一 producer）', async () => {
    mockFetch.mockResolvedValue({
      id: 'runtime:fig.py#fig', status: 'possibly_stale', script: 'fig.py',
      stem: 'fig', entry: '__main__', registered: true, cached: true,
    })
    const st = useRuntimeAssetStore.getState()
    st.ensure(runtimePanel())
    await flush()
    st.markFresh('runtime:fig.py#fig')
    expect(useRuntimeAssetStore.getState().byId['runtime:fig.py#fig'].status).toBe('fresh')
    st.markRerunFailed('runtime:fig.py#fig')
    expect(useRuntimeAssetStore.getState().byId['runtime:fig.py#fig'].status).toBe(
      'rerun_failed',
    )
  })

  it('invalidate 作废判定，下次 ensure 重新查询', async () => {
    mockFetch.mockResolvedValue({
      id: 'runtime:fig.py#fig', status: 'fresh', script: 'fig.py',
      stem: 'fig', entry: '__main__', registered: true, cached: true,
    })
    const st = useRuntimeAssetStore.getState()
    st.ensure(runtimePanel())
    await flush()
    st.invalidate(['runtime:fig.py#fig'])
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    await flush()
    expect(mockFetch).toHaveBeenCalledTimes(2)
  })

  it('切项目：pending 的清单响应作废，绝不落进新项目（Codex 评审 P1）', async () => {
    // A 项目的请求还在途
    let resolveA!: (v: { assets: never[] }) => void
    mockAssets.mockImplementationOnce(
      () => new Promise((r) => (resolveA = r as never)),
    )
    const st = useRuntimeAssetStore.getState()
    void st.loadAssets()

    // 切到 B：clear 换代
    st.clear()
    resolveA({
      assets: [{ id: 'runtime:a.py#a' }],
    } as never)
    await flush()
    // A 的清单没有落地；loading 状态也不归旧响应管
    expect(useRuntimeAssetStore.getState().assets).toBeNull()

    // B 自己的请求照常新发、照常落地
    mockAssets.mockResolvedValueOnce({ assets: [] } as never)
    await useRuntimeAssetStore.getState().loadAssets()
    expect(useRuntimeAssetStore.getState().assets).toEqual([])
    expect(mockAssets).toHaveBeenCalledTimes(2)
  })

  it('切项目：pending 的 status 判定作废（ensure 同一条代际纪律）', async () => {
    let resolveA!: (v: unknown) => void
    mockFetch.mockImplementationOnce(
      () => new Promise((r) => (resolveA = r as never)),
    )
    const st = useRuntimeAssetStore.getState()
    st.ensure(runtimePanel())
    st.clear()
    resolveA({
      id: 'runtime:fig.py#fig', status: 'fresh', script: 'fig.py',
      stem: 'fig', entry: '__main__', registered: true, cached: true,
    })
    await flush()
    expect(useRuntimeAssetStore.getState().byId).toEqual({})
  })
})

describe('registered：未知 ≠ 假（#1348 Codex）', () => {
  it('invalidate() 把注册状态一并作废成未知；markFresh() 不保留旧的 false', () => {
    const id = 'runtime:s.py#F'
    useRuntimeAssetStore.setState({
      byId: { [id]: { registered: false, checked: true, status: 'needs_rerun', cached: false, profile: 'safe' } },
    } as never)
    useRuntimeAssetStore.getState().invalidate([id])
    expect(useRuntimeAssetStore.getState().byId[id]).toMatchObject({ registered: null, checked: false })
    useRuntimeAssetStore.setState({
      byId: { [id]: { registered: false, checked: true, status: 'needs_rerun', cached: false, profile: 'safe' } },
    } as never)
    useRuntimeAssetStore.getState().markFresh(id)
    expect(useRuntimeAssetStore.getState().byId[id]).toMatchObject({ registered: true, status: 'fresh' })
  })
})

describe('逐 id 代次：旧响应不得覆盖新状态（#1348 Codex P2）', () => {
  const id = 'runtime:fig.py#fig'
  const answer = (registered: boolean) => ({
    status: registered ? 'fresh' : 'needs_rerun',
    cached: registered,
    registered,
    execution_profile: 'safe',
  })

  it('在飞请求期间 invalidate + markFresh：旧响应（false）回来后丢弃，不覆盖', async () => {
    let resolveOld!: (v: unknown) => void
    mockFetch.mockImplementationOnce(() => new Promise((r) => (resolveOld = r)) as never)
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    useRuntimeAssetStore.getState().invalidate([id])
    useRuntimeAssetStore.getState().markFresh(id)
    resolveOld(answer(false))
    await flush()
    expect(useRuntimeAssetStore.getState().byId[id]).toMatchObject({ registered: true, status: 'fresh' })
  })

  it('invalidate 把该 id 移出 inflight：下一次 ensure() 重新发请求，旧响应不干扰', async () => {
    let resolveOld!: (v: unknown) => void
    mockFetch.mockImplementationOnce(() => new Promise((r) => (resolveOld = r)) as never)
    mockFetch.mockResolvedValueOnce(answer(true) as never)
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    useRuntimeAssetStore.getState().invalidate([id])
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    expect(mockFetch).toHaveBeenCalledTimes(2)
    await flush()
    resolveOld(answer(false))
    await flush()
    expect(useRuntimeAssetStore.getState().byId[id]?.registered).toBe(true)
  })

  it('QA-WIN-43：脚本改名又恢复后，刷新素材清单把画布角标用的状态一并拉回', async () => {
    const id = 'runtime:fig.py#fig'
    mockFetch.mockResolvedValue({
      id, status: 'missing_source', script: 'fig.py', stem: 'fig', entry: '__main__', registered: true, cached: true,
    })
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    await flush()
    expect(useRuntimeAssetStore.getState().byId[id].status).toBe('missing_source')

    // 脚本恢复原名后重取清单：素材卡认为它已经新鲜
    mockAssets.mockResolvedValue({
      assets: [{ id, script: 'fig.py', stem: 'fig', entry: '__main__', status: 'fresh', cached: true,
        size_mm: null, capture_source: null, descriptor: null }],
    })
    await useRuntimeAssetStore.getState().loadAssets()
    expect(useRuntimeAssetStore.getState().byId[id]).toMatchObject({ status: 'fresh', cached: true, checked: true })

    // 用户自己的重跑失败标记不被磁盘清单盖掉
    useRuntimeAssetStore.getState().markRerunFailed(id)
    await useRuntimeAssetStore.getState().loadAssets()
    expect(useRuntimeAssetStore.getState().byId[id].status).toBe('rerun_failed')
  })

  it('QA-WIN-43 竞态：清单请求在 markFresh 之前发出、之后才回来，不盖掉更新的 fresh', async () => {
    const id = 'runtime:fig.py#fig'
    mockFetch.mockResolvedValue({
      id, status: 'needs_rerun', script: 'fig.py', stem: 'fig', entry: '__main__', registered: true, cached: false,
    })
    useRuntimeAssetStore.getState().ensure(runtimePanel())
    await flush()
    let release!: (v: unknown) => void
    mockAssets.mockReturnValue(new Promise((r) => { release = r }) as never)
    const pending = useRuntimeAssetStore.getState().loadAssets()
    useRuntimeAssetStore.getState().markFresh(id)
    release({ assets: [{ id, script: 'fig.py', stem: 'fig', entry: '__main__', status: 'needs_rerun', cached: false,
      size_mm: null, capture_source: null, descriptor: null }] })
    await pending
    expect(useRuntimeAssetStore.getState().byId[id]).toMatchObject({ status: 'fresh', cached: true })
  })
})
