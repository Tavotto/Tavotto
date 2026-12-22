import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setCurrentProjectId } from '@/lib/session'
import { refreshStartupEnvironment, refreshOnStreamOpen, useEnvStore } from './envStore'
import { useRenderStore } from './renderStore'

function gate() {
  let release!: () => void
  const ready = new Promise<void>((resolve) => { release = resolve })
  return { ready, release }
}

let initial: ReturnType<typeof gate>
let remap: ReturnType<typeof gate> | undefined
let reads: number
let remapReads: number
let generation: number
let failInitial: boolean
let failRemap: boolean
const reply = (value: unknown) => new Response(JSON.stringify(value), { status: 200 })

beforeEach(() => {
  setCurrentProjectId('project-a')
  useEnvStore.setState({ env: null, inputRemapSeen: null, installing: false })
  initial = gate()
  remap = undefined
  reads = remapReads = 0
  generation = 12
  failInitial = failRemap = false
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.includes('/api/engine/environment')) {
      const input_remap = { generation, rules: [] }
      if (++reads === 1) {
        await initial.ready
        if (failInitial) throw new Error('startup read lost')
      }
      return reply({ ok: true, project: { open: true, input_remap } })
    }
    if (url.includes('/api/engine/input-remap')) {
      remapReads++
      const input_remap = { generation, rules: [] }
      if (remap) await remap.ready
      if (failRemap) return new Response('{}', { status: 404 })
      return reply({ ok: true, input_remap })
    }
    return reply({})
  })
})

afterEach(() => {
  initial.release()
  remap?.release()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  setCurrentProjectId(null)
})

describe('首次环境探测与事件流开通', () => {
  it('首条事件流只补拉数据改指代次，后续重连仍取最新的完整环境', async () => {
    const loading = refreshStartupEnvironment()
    const hello = refreshOnStreamOpen()
    initial.release()
    await Promise.all([loading, hello])
    expect([reads, remapReads]).toEqual([1, 1])
    expect(useEnvStore.getState().inputRemapSeen).toBe(12)
    await refreshOnStreamOpen()
    expect([reads, remapReads]).toEqual([2, 1])
  })

  it('旧快照与首条事件之间漏掉的改指仍使画布失效并更新环境', async () => {
    const invalidate = vi.spyOn(useRenderStore.getState(), 'invalidateInflight')
    const loading = refreshStartupEnvironment()
    generation = 13
    const hello = refreshOnStreamOpen()
    initial.release()
    await Promise.all([loading, hello])
    await vi.waitFor(() => expect(useEnvStore.getState().env?.project?.input_remap?.generation).toBe(13))
    expect(useEnvStore.getState().inputRemapSeen).toBe(13)
    // 作废在 restaleProjectRenders 的动态 import 之后，新环境可能先落进 store
    await vi.waitFor(() => expect(invalidate).toHaveBeenCalledTimes(1))
  })

  it.each(['startup', 'remap'])('%s 问不到时仍能补齐完整状态', async (which) => {
    failInitial = which === 'startup'
    failRemap = which === 'remap'
    const loading = refreshStartupEnvironment()
    const hello = refreshOnStreamOpen()
    initial.release()
    await Promise.all([loading, hello])
    expect(reads).toBe(2)
    expect(useEnvStore.getState().inputRemapSeen).toBe(12)
  })

  it('启动读取失败不能把内存里已有的旧环境当成成功响应', async () => {
    useEnvStore.setState({
      env: { ok: false, project: { open: true } } as never,
      inputRemapSeen: generation,
    })
    failInitial = true
    const loading = refreshStartupEnvironment()
    const hello = refreshOnStreamOpen()
    initial.release()
    await Promise.all([loading, hello])
    expect(reads).toBe(2)
    expect(useEnvStore.getState().env?.ok).toBe(true)
  })

  it('A → B → A 后，旧窗口的晚到补读不得写入同名项目的新一代', async () => {
    const loading = refreshStartupEnvironment()
    generation = 15
    remap = gate()
    const hello = refreshOnStreamOpen()
    initial.release()
    await loading
    await vi.waitFor(() => expect(remapReads).toBe(1))
    generation = 3
    setCurrentProjectId('project-b')
    useEnvStore.getState().resetProject()
    setCurrentProjectId('project-a')
    useEnvStore.getState().resetProject()
    await vi.waitFor(() => expect(useEnvStore.getState().inputRemapSeen).toBe(3))
    remap.release()
    await hello
    expect(useEnvStore.getState().inputRemapSeen).toBe(3)
    expect(reads).toBe(3)
  })
})
