/**
 * 「停止」构建（画布角标）：丢掉在途请求、通知后端硬杀工作进程，变体条目回到发请求之前的样子；
 * 不是失败、不留错误块，且**同步器不会把刚停掉的这一版又自动发出去**（`wantPatches` 保留）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { EngineRenderOptions, Manifest } from '@/lib/api'
import { renderKey, useRenderStore } from './renderStore'

const engineRender = vi.fn()
const engineStop = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: (id: string, patches: unknown[], opts?: EngineRenderOptions) =>
    engineRender(id, patches, opts),
  engineStop: (id: string) => engineStop(id),
}))

const manifest = { stem: 'Fig1', size_mm: [80, 60], elements: [] } as unknown as Manifest
const ok = (svg = '<svg/>') => ({ rev: 1, manifest, svg })
const FILE = 'Fig1.pdf'
const key = (patches: unknown[] = []) => renderKey(FILE, patches)

/** 一次不会自己结束的渲染：认 abort（与真 fetch 一致），或被测试放行 */
function hang(honourAbort = true) {
  let release!: (v: unknown) => void
  engineRender.mockImplementationOnce(
    (_id: string, _p: unknown[], opts?: EngineRenderOptions) =>
      new Promise((resolve, reject) => {
        release = resolve
        if (honourAbort)
          opts?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
      }),
  )
  return { release: (v: unknown) => release(v) }
}

const flush = () => new Promise((r) => setTimeout(r, 0))

beforeEach(() => {
  engineRender.mockReset()
  engineStop.mockReset()
  engineStop.mockResolvedValue({ stopped: true })
  useRenderStore.getState().clear()
})

describe('stopBuild', () => {
  it('在途的冷构建：请求被丢弃、后端收到停止、条目回到 idle，不是 error', async () => {
    hang()
    const st = useRenderStore.getState()
    const run = st.render(FILE, [])
    st.noteBuilding(FILE, { cold: true, cost: 'heavy' })
    await flush()
    expect(useRenderStore.getState().byKey[key()].status).toBe('rendering')

    useRenderStore.getState().stopBuild(FILE)
    await run

    const s = useRenderStore.getState()
    expect(engineStop).toHaveBeenCalledWith(FILE)
    expect(s.stopped[FILE]).toBe(true)
    expect(s.building[FILE]).toBeUndefined()
    expect(s.byKey[key()].status).toBe('idle')
    expect(s.byKey[key()].error).toBeNull()
    // 同步器的跳过判据：不会把刚停掉的这一版自动重发
    expect(s.byKey[key()].wantPatches).toBe('[]')
  })

  it('已经画出过一版：停止后仍是那一版（ready），不丢旧图', async () => {
    engineRender.mockResolvedValueOnce(ok('<svg>old</svg>'))
    await useRenderStore.getState().render(FILE, [])
    expect(useRenderStore.getState().byKey[key()].status).toBe('ready')

    hang()
    const run = useRenderStore.getState().render(FILE, [])
    await flush()
    useRenderStore.getState().stopBuild(FILE)
    await run

    const r = useRenderStore.getState().byKey[key()]
    expect(r.status).toBe('ready')
    expect(r.svg).toContain('old')
  })

  it('回包与停止赛跑、回包先到（传输层不认 abort）：这一版不上屏', async () => {
    const h = hang(false)
    const run = useRenderStore.getState().render(FILE, [])
    await flush()
    useRenderStore.getState().stopBuild(FILE)
    h.release(ok('<svg>late</svg>'))
    await run

    const r = useRenderStore.getState().byKey[key()]
    expect(r.status).toBe('idle')
    expect(r.svg).toBeNull()
  })

  it('排队的待办一并丢掉：停止不是「这次作罢、下一次接着跑」', async () => {
    hang()
    const st = useRenderStore.getState()
    const run = st.render(FILE, [])
    await flush()
    void st.render(FILE, [])
    useRenderStore.getState().stopBuild(FILE)
    await run
    await flush()
    expect(engineRender).toHaveBeenCalledTimes(1)
  })

  it('已停止期间晚到的 SSE（preparing / started）不许把「构建中」重新挂上', async () => {
    hang()
    const run = useRenderStore.getState().render(FILE, [])
    await flush()
    useRenderStore.getState().stopBuild(FILE)
    await run
    useRenderStore.getState().noteBuilding(FILE, { cold: true, cost: 'heavy', phase: 'preparing' })
    expect(useRenderStore.getState().building[FILE]).toBeUndefined()
  })

  it('停止之后真有新的一次起跑：清掉已停止，构建中照常显示', async () => {
    hang()
    const run = useRenderStore.getState().render(FILE, [])
    await flush()
    useRenderStore.getState().stopBuild(FILE)
    await run

    hang()
    void useRenderStore.getState().render(FILE, [{ op: 'x' }])
    await flush()
    expect(useRenderStore.getState().stopped[FILE]).toBeFalsy()
    useRenderStore.getState().noteBuilding(FILE, { cold: true, cost: 'heavy' })
    expect(useRenderStore.getState().building[FILE]).toBeDefined()
  })

  it('后端停止失败不改变本地「已停止」，也不抛', async () => {
    engineStop.mockRejectedValue(new Error('network'))
    hang()
    const run = useRenderStore.getState().render(FILE, [])
    await flush()
    expect(() => useRenderStore.getState().stopBuild(FILE)).not.toThrow()
    await run
    await flush()
    expect(useRenderStore.getState().stopped[FILE]).toBe(true)
  })
})

describe('resumeBuild（「重新运行」）', () => {
  it('清掉已停止，并让同步器重新渲染：lastPatches / wantPatches 清空、文件进入跟踪', async () => {
    hang()
    const run = useRenderStore.getState().render(FILE, [])
    await flush()
    useRenderStore.getState().stopBuild(FILE)
    await run

    useRenderStore.getState().resumeBuild(FILE)

    const s = useRenderStore.getState()
    expect(s.stopped[FILE]).toBeFalsy()
    expect(s.tracked[FILE]).toBe(true)
    expect(s.byKey[key()].wantPatches).toBeNull()
    expect(s.byKey[key()].lastPatches).toBeNull()
  })
})
