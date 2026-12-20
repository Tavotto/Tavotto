import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { currentProjectId, setCurrentProjectId } from '@/lib/session'
import { BOOT_REQUEST_TIMEOUT_MS, cancelStartupProbe, PROJECT_CONNECT_RETRY_DELAYS_MS } from '@/lib/startupProbe'
import { useProjectStore } from './projectStore'

/**
 * #1175：Windows 冻结 exe 刚起时开局 `GET /api/project` 连接层失败（fetch reject、无状态），
 * 以前一次失败就落到「选择项目」且不再重试。只对连接层失败有界重试；有 HTTP 状态的照旧。
 */
const realFetch = globalThis.fetch
let projectCalls = 0
let projectReply: () => Response | Error

beforeEach(() => {
  vi.useFakeTimers()
  setCurrentProjectId(null)
  projectCalls = 0
  useProjectStore.setState({ phase: 'loading', project: null, startupIssue: null })
  globalThis.fetch = (async (url: unknown) => {
    const u = String(url)
    if (u.includes('/api/project') && !u.includes('/api/projects') && !u.includes('/readiness')) {
      projectCalls += 1
      const r = projectReply()
      if (r instanceof Error) throw r
      return r
    }
    if (u.includes('/api/projects')) {
      return new Response(JSON.stringify({ recent: [], pinned: [], projects: [], default: null }), { status: 200 })
    }
    return new Response('{}', { status: 200 })
  }) as typeof fetch
})

afterEach(() => {
  vi.useRealTimers()
  globalThis.fetch = realFetch
  setCurrentProjectId(null)
})

const NONE = () => new Response(JSON.stringify({ open: false }), { status: 200 })

describe('开局读当前项目：连接层失败有界重试', () => {
  it.each(['headers', 'body'] as const)('当前项目一直等不到%s：同一 id 至多再读一次，超时后迟到的 409 不会清项目', async (stall) => {
    const inner = globalThis.fetch
    const signals: AbortSignal[] = []
    let bodies = 0
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    setCurrentProjectId('saved')
    globalThis.fetch = async (url, init) => {
      const u = new URL(String(url), 'http://localhost')
      if (u.pathname !== '/api/project') return inner(url, init)
      expect(u.searchParams.get('pj')).toBe('saved')
      if (init?.signal) signals.push(init.signal)
      const response = Response.json({ code: 'no_project' }, { status: 409 })
      // 故意忽略 AbortSignal，模拟已排到微任务里的迟到回包。
      if (stall === 'headers') await gate
      else {
        const json = response.json.bind(response)
        response.json = async () => {
          bodies += 1
          await gate
          return json()
        }
      }
      return response
    }
    try {
      const ready = useProjectStore.getState().init()
      await vi.advanceTimersByTimeAsync(BOOT_REQUEST_TIMEOUT_MS - 1)
      expect(signals).toHaveLength(2)
      expect(signals.map((s) => s.aborted)).toEqual([true, false])
      expect(useProjectStore.getState().startupIssue).toBeNull()
      await vi.advanceTimersByTimeAsync(1)
      await ready
      expect(bodies).toBe(stall === 'body' ? 2 : 0)
      expect(signals.every((s) => s.aborted)).toBe(true)
      expect(useProjectStore.getState()).toMatchObject({ phase: 'loading', startupIssue: 'timeout' })
      expect(currentProjectId()).toBe('saved')
      expect(vi.getTimerCount()).toBe(0)
      globalThis.fetch = inner
      projectReply = () => Response.json({ open: true, id: 'saved', tutorial: true })
      await useProjectStore.getState().init()
      expect(projectCalls).toBe(1)
      release()
      await vi.advanceTimersByTimeAsync(60_000)
      expect(useProjectStore.getState()).toMatchObject({ phase: 'open', project: { id: 'saved' }, startupIssue: null })
      expect(currentProjectId()).toBe('saved')
      expect(signals).toHaveLength(2)
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      release()
    }
  })

  it('首次读项目没有响应、第二次恢复：保留认领，旧成功也不得覆盖', async () => {
    setCurrentProjectId('saved')
    const inner = globalThis.fetch
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const requests: string[] = []
    globalThis.fetch = async (url, init) => {
      const u = new URL(String(url), 'http://localhost')
      if (u.pathname !== '/api/project') return inner(url, init)
      requests.push(u.searchParams.get('pj') ?? '')
      if (requests.length === 1) {
        await gate
        return NONE()
      }
      return Response.json({ open: true, id: 'saved', tutorial: true })
    }
    try {
      const ready = useProjectStore.getState().init()
      await vi.advanceTimersByTimeAsync(BOOT_REQUEST_TIMEOUT_MS)
      expect(requests).toEqual(['saved', 'saved'])
      await ready
      release()
      await vi.advanceTimersByTimeAsync(0)
      expect(useProjectStore.getState()).toMatchObject({ phase: 'open', project: { id: 'saved' }, startupIssue: null })
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      release()
    }
  })

  it('取消时终止已发出的项目探测，不用等服务端，旧失败也不触发恢复', async () => {
    setCurrentProjectId('saved')
    let signal: AbortSignal | null | undefined
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    globalThis.fetch = async (_url, init) => {
      signal = init?.signal
      await gate
      return Response.json({ code: 'no_project' }, { status: 409 })
    }
    try {
      const ready = useProjectStore.getState().init()
      await vi.advanceTimersByTimeAsync(0)
      cancelStartupProbe()
      expect(signal?.aborted).toBe(true)
      await ready
      expect(vi.getTimerCount()).toBe(0)
      release()
      await vi.advanceTimersByTimeAsync(60_000)
      expect(currentProjectId()).toBe('saved')
      expect(useProjectStore.getState().phase).toBe('loading')
    } finally {
      release()
    }
  })

  it.each(['/api/projects/recent', '/api/projects'])('无项目且 %s 一直未回：首页仍能操作，成功的那一份可用，过期列表不清快照', async (path) => {
    const inner = globalThis.fetch
    const recent = [{ path: '/saved', name: 'saved', last_opened: 1, exists: true, opened: false, current: false, id: null }]
    useProjectStore.setState({ listsLoaded: false, opened: [], recent })
    let signal: AbortSignal | null | undefined
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    globalThis.fetch = async (url, init) => {
      const u = new URL(String(url), 'http://localhost')
      if (u.pathname === path) {
        signal = init?.signal
        await gate
      }
      if (u.pathname === '/api/projects') return Response.json({ projects: [{ id: 'live' }] })
      return inner(url, init)
    }
    projectReply = NONE
    try {
      const ready = useProjectStore.getState().init()
      await vi.advanceTimersByTimeAsync(300)
      expect(useProjectStore.getState().phase).toBe('none')
      await ready
      const want = path === '/api/projects'
        ? { listsLoaded: true, opened: [], recent: [] }
        : { listsLoaded: false, opened: [{ id: 'live' }], recent }
      expect(useProjectStore.getState()).toMatchObject(want)
      expect(signal?.aborted).toBe(false)
      await vi.advanceTimersByTimeAsync(BOOT_REQUEST_TIMEOUT_MS)
      expect(signal?.aborted).toBe(true)
      release()
      await vi.advanceTimersByTimeAsync(0)
      expect(useProjectStore.getState()).toMatchObject(want)
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      release()
      useProjectStore.setState({ listsLoaded: false, opened: [], recent: [] })
    }
  })

  it('先断连再无响应：退避也计入同一份预算，用户可选择项目，不给旧请求另开一个期限', async () => {
    setCurrentProjectId('saved')
    const inner = globalThis.fetch
    let sent = 0
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    globalThis.fetch = async (url, init) => {
      if (new URL(String(url), 'http://localhost').pathname !== '/api/project') return inner(url, init)
      if (++sent === 1) throw new TypeError('Failed to fetch')
      await gate
      return Response.json({ open: true, id: 'saved' })
    }
    try {
      const ready = useProjectStore.getState().init()
      await vi.advanceTimersByTimeAsync(BOOT_REQUEST_TIMEOUT_MS - 1)
      expect(useProjectStore.getState().startupIssue).toBeNull()
      await vi.advanceTimersByTimeAsync(1)
      expect(useProjectStore.getState().startupIssue).toBe('timeout')
      await ready
      useProjectStore.getState().chooseProjectAfterFailure()
      release()
      await vi.advanceTimersByTimeAsync(60_000)
      expect(useProjectStore.getState()).toMatchObject({ phase: 'none', startupIssue: null, project: null })
      expect(currentProjectId()).toBe('saved')
      expect(sent).toBe(2)
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      release()
    }
  })

  it('首次连接失败、第二次成功 → 照常进入（不停在 Picker）', async () => {
    projectReply = () =>
      projectCalls === 1 ? new TypeError('Failed to fetch') : NONE()
    const done = useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(PROJECT_CONNECT_RETRY_DELAYS_MS[0])
    await done
    expect(projectCalls).toBe(2)
    expect(useProjectStore.getState().phase).toBe('none')
    expect(useProjectStore.getState().project).toEqual({ open: false })
  })

  it('一直连接失败 → 有界次数后停止并落到 Picker', async () => {
    projectReply = () => new TypeError('Failed to fetch')
    const done = useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(60_000)
    await done
    expect(projectCalls).toBe(PROJECT_CONNECT_RETRY_DELAYS_MS.length + 1)
    expect(useProjectStore.getState().phase).toBe('none')
    expect(useProjectStore.getState().project).toBeNull()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('HTTP 500 有明确响应：不按连接失败重试', async () => {
    projectReply = () => new Response(JSON.stringify({ error: 'boom' }), { status: 500 })
    await useProjectStore.getState().init()
    expect(projectCalls).toBe(1)
    expect(useProjectStore.getState().phase).toBe('none')
  })

  it('200 但响应体不是 JSON（代理回 HTML）：收到了响应，只请求 1 次不重试', async () => {
    projectReply = () => new Response('<html>proxy</html>', { status: 200 })
    await useProjectStore.getState().init()
    expect(projectCalls).toBe(1)
    expect(useProjectStore.getState().phase).toBe('none')
    expect(vi.getTimerCount()).toBe(0)
  })

  it.each([
    ['服务繁忙', () => Response.json({ error: 'busy' }, { status: 503 })],
    ['代理返回 HTML', () => new Response('<html>proxy</html>', { status: 200 })],
    ['另一项目', () => Response.json({ open: true, id: 'proj-b', tutorial: true })],
    ['缺少 id', () => Response.json({ open: true })],
    ['空对象', () => Response.json({})],
    ['空数据', () => Response.json(null)],
    ['错误的开关', () => Response.json({ open: 'false', id: 'proj-a' })],
    ['无项目', NONE],
    ['其他 409', () => Response.json({ code: 'stale_write' }, { status: 409 })],
  ] as const)('已认领项目 A，读到%s：不能改问默认项目 B，重试仍属于 A', async (_name, reply) => {
    setCurrentProjectId('proj-a')
    projectReply = () => projectCalls === 1 ? reply() : Response.json({ open: true, id: 'proj-b', tutorial: true })
    await useProjectStore.getState().init()
    expect(currentProjectId()).toBe('proj-a')
    expect(projectCalls).toBe(1)
    expect(useProjectStore.getState()).toMatchObject({ phase: 'loading', project: null, startupIssue: 'unavailable' })
    projectReply = () => Response.json({ open: true, id: 'proj-a', tutorial: true })
    await useProjectStore.getState().init()
    expect(projectCalls).toBe(2)
    expect(currentProjectId()).toBe('proj-a')
    expect(useProjectStore.getState()).toMatchObject({ phase: 'open', project: { id: 'proj-a' }, startupIssue: null })
    await vi.advanceTimersByTimeAsync(0) // 打开后两份列表异步完成
    expect(vi.getTimerCount()).toBe(0)
  })

  it('明确的 409 no_project 才能忘掉当前项目，仍须由用户选择接下来要用的项目', async () => {
    setCurrentProjectId('proj-a')
    projectReply = () => Response.json({ code: 'no_project' }, { status: 409 })
    await useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(0)
    expect(currentProjectId()).toBeNull()
    expect(projectCalls).toBe(1)
    expect(useProjectStore.getState()).toMatchObject({ phase: 'none', project: null })
  })

  it.each(['proj-a', null])('会话失效不进入假首页，保留原有的项目归属（%s）', async (id) => {
    setCurrentProjectId(id)
    projectReply = () => Response.json({ code: 'session_auth_required' }, { status: 401 })
    await useProjectStore.getState().init()
    expect(currentProjectId()).toBe(id)
    expect(projectCalls).toBe(1)
    expect(useProjectStore.getState()).toMatchObject({ phase: 'loading', startupIssue: 'session', project: null })
  })

  it('等待中被取消（卸载）→ 不再请求、不落 phase、没有残留定时器', async () => {
    projectReply = () => new TypeError('Failed to fetch')
    const done = useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(0)
    cancelStartupProbe()
    await done
    await vi.advanceTimersByTimeAsync(60_000)
    expect(projectCalls).toBe(1)
    expect(useProjectStore.getState().phase).toBe('loading')
    expect(vi.getTimerCount()).toBe(0)
  })

  it('请求在飞时被取消、随后请求成功 → init 不落 phase、不再拉列表', async () => {
    let release!: () => void
    const gate = new Promise<void>((r) => {
      release = r
    })
    let listCalls = 0
    const inner = globalThis.fetch
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      const u = String(url)
      if (u.includes('/api/projects')) listCalls += 1
      if (u.includes('/api/project') && !u.includes('/api/projects') && !u.includes('/readiness')) {
        projectCalls += 1
        await gate
        return NONE()
      }
      return inner(url as RequestInfo, init)
    }) as typeof fetch
    const done = useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(0)
    expect(projectCalls).toBe(1)
    cancelStartupProbe()
    release()
    await done
    await vi.advanceTimersByTimeAsync(60_000)
    expect(projectCalls).toBe(1)
    expect(listCalls).toBe(0)
    expect(useProjectStore.getState().phase).toBe('loading')
    expect(useProjectStore.getState().project).toBeNull()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('项目请求已成功返回、列表请求在飞时被取消 → 列表返回后 phase 仍 loading、project 不写、不启动扫描', async () => {
    const { useProjectScanStore } = await import('./projectScanStore')
    const startSpy = vi.spyOn(useProjectScanStore.getState(), 'start').mockResolvedValue(undefined as never)
    let release!: () => void
    const gate = new Promise<void>((r) => {
      release = r
    })
    let listCalls = 0
    const inner = globalThis.fetch
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      const u = String(url)
      if (u.includes('/api/projects')) {
        listCalls += 1
        await gate
      }
      return inner(url as RequestInfo, init)
    }) as typeof fetch
    projectReply = NONE
    const done = useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(0)
    expect(projectCalls).toBe(1)
    expect(listCalls).toBeGreaterThan(0)
    cancelStartupProbe()
    release()
    await done
    await vi.advanceTimersByTimeAsync(60_000)
    expect(useProjectStore.getState().phase).toBe('loading')
    expect(useProjectStore.getState().project).toBeNull()
    expect(startSpy).not.toHaveBeenCalled()
    startSpy.mockRestore()
  })

  const B = { open: true, id: 'proj-b', name: 'B', path: '/b' } as never

  it.each([
    ['project', false],
    ['recent', false],
    ['recent', true],
  ] as const)('切换后不接受旧 %s 的 409（切回同 id %s）', async (kind, back) => {
    const { useProjectScanStore } = await import('./projectScanStore')
    const scan = vi.spyOn(useProjectScanStore.getState(), 'start').mockResolvedValue(null)
    const inner = globalThis.fetch
    let release!: () => void
    const hold = new Promise<void>((resolve) => {
      release = resolve
    })
    let held = false
    const endpoint = kind === 'project' ? '/api/project' : '/api/projects/recent'
    const A = { open: true, id: 'proj-a', name: 'A', figures_dir: '/a' }
    setCurrentProjectId(A.id)
    projectReply = () => Response.json(A)
    globalThis.fetch = async (url, init) => {
      const request = new URL(String(url), 'http://localhost')
      if (!held && request.pathname === endpoint) {
        held = true
        await hold
        return Response.json({ code: 'no_project' }, { status: 409 })
      }
      return inner(url, init)
    }
    try {
      const starting = useProjectStore.getState().init()
      await vi.advanceTimersByTimeAsync(0)
      expect(held).toBe(true)
      await useProjectStore.getState().adoptOpenedProject(B)
      if (back) await useProjectStore.getState().adoptOpenedProject(A)
      const expected = back ? A.id : 'proj-b'
      expect(currentProjectId()).toBe(expected)
      release()
      await starting
      await vi.advanceTimersByTimeAsync(0)
      expect(currentProjectId()).toBe(expected)
      expect(useProjectStore.getState()).toMatchObject({ phase: 'open', project: { id: expected } })
    } finally {
      release()
      scan.mockRestore()
    }
  })

  it('重试等待中切到项目 B → 旧 init 不覆盖 B（project 仍是 B、不启动旧项目扫描）', async () => {
    const { useProjectScanStore } = await import('./projectScanStore')
    const startSpy = vi.spyOn(useProjectScanStore.getState(), 'start').mockResolvedValue(undefined as never)
    projectReply = () => new TypeError('Failed to fetch')
    const done = useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(0)
    expect(projectCalls).toBe(1)
    await useProjectStore.getState().adoptOpenedProject(B)
    await done
    await vi.advanceTimersByTimeAsync(60_000)
    expect(projectCalls).toBe(1)
    expect(useProjectStore.getState().project).toEqual(B)
    expect(useProjectStore.getState().phase).toBe('open')
    expect(currentProjectId()).toBe('proj-b')
    expect(startSpy.mock.calls.every(([o]) => (o as { reason: string }).reason !== 'restore')).toBe(true)
    startSpy.mockRestore()
  })

  it('列表请求在飞时切到项目 B → 旧 init 返回后不覆盖 B、不以旧项目启动恢复扫描', async () => {
    const { useProjectScanStore } = await import('./projectScanStore')
    const startSpy = vi.spyOn(useProjectScanStore.getState(), 'start').mockResolvedValue(undefined as never)
    let release!: () => void
    const gate = new Promise<void>((r) => {
      release = r
    })
    let listGated = true
    let entered = 0
    const inner = globalThis.fetch
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      const u = String(url)
      if (u.includes('/api/projects') && listGated) {
        entered += 1
        await gate
        return Response.json({ recent: [{ path: '/a' }], pinned: [{ path: '/a' }], projects: [{ id: 'proj-a' }] })
      }
      return inner(url as RequestInfo, init)
    }) as typeof fetch
    projectReply = () =>
      new Response(JSON.stringify({ open: true, id: 'proj-a', name: 'A', path: '/a' }), { status: 200 })
    const done = useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(0)
    expect(projectCalls).toBe(1)
    // A 的项目身份已经确认。列表仍被卡住，此时必须已进入 A 并开始恢复。
    expect(entered).toBe(2)
    expect(useProjectStore.getState()).toMatchObject({ phase: 'open', project: { id: 'proj-a' } })
    expect(startSpy).toHaveBeenCalledExactlyOnceWith({ reason: 'restore' })
    startSpy.mockClear()
    listGated = false
    await useProjectStore.getState().adoptOpenedProject(B)
    await vi.advanceTimersByTimeAsync(0)
    expect(useProjectStore.getState()).toMatchObject({ recent: [], pinned: [], opened: [], listsLoaded: true })
    release()
    await done
    await vi.advanceTimersByTimeAsync(60_000)
    expect(useProjectStore.getState().project).toEqual(B)
    expect(useProjectStore.getState().phase).toBe('open')
    expect(currentProjectId()).toBe('proj-b')
    expect(useProjectStore.getState()).toMatchObject({ recent: [], pinned: [], opened: [] })
    expect(startSpy.mock.calls.every(([o]) => (o as { reason: string }).reason !== 'restore')).toBe(true)
    startSpy.mockRestore()
  })

  it.each(['disconnect', 'http', 'invalid'])('项目已确认后最近列表失败（%s）：仍进编辑器，不清收藏，不误报列表为空', async (mode) => {
    const { useProjectScanStore } = await import('./projectScanStore')
    const scan = vi.spyOn(useProjectScanStore.getState(), 'start').mockResolvedValue(undefined as never)
    const pinned = [{ path: '/pinned' }] as never
    const recent = [{ path: '/old' }] as never
    useProjectStore.setState({ recent, pinned, listsLoaded: false })
    const inner = globalThis.fetch
    let requests = 0
    globalThis.fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
      if (String(url).includes('/api/projects/recent')) {
        requests += 1
        if (mode === 'disconnect') throw new TypeError('Failed to fetch')
        if (mode === 'http') return new Response('{}', { status: 503 })
        return new Response('<html>proxy</html>')
      }
      return inner(url, init)
    }) as typeof fetch
    const project = { open: true, id: 'proj-a', name: 'A', figures_dir: '/a' }
    projectReply = () => Response.json(project)
    try {
      await useProjectStore.getState().init()
      await vi.advanceTimersByTimeAsync(1000)
      expect(requests).toBe(1)
      expect(projectCalls).toBe(1)
      expect(currentProjectId()).toBe(project.id)
      expect(useProjectStore.getState()).toMatchObject({ phase: 'open', project, recent, pinned, listsLoaded: false })
      expect(scan).toHaveBeenCalledExactlyOnceWith({ reason: 'restore' })
    } finally {
      scan.mockRestore()
      useProjectStore.setState({ recent: [], pinned: [], listsLoaded: false })
    }
  })

  it('后台列表报告 409 no_project：失效的项目仍回到选择器，另一份列表不能把旧项目带回来', async () => {
    const { useProjectScanStore } = await import('./projectScanStore')
    const scan = vi.spyOn(useProjectScanStore.getState(), 'start').mockResolvedValue(undefined as never)
    const inner = globalThis.fetch
    let gone = 0
    globalThis.fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = new URL(String(url), 'http://localhost')
      if (u.searchParams.get('pj') === 'proj-a') {
        if (u.pathname === '/api/projects/recent') {
          gone += 1
          return Response.json({ code: 'no_project' }, { status: 409 })
        }
        if (u.pathname === '/api/projects') return Response.json({ projects: [{ id: 'proj-a' }] })
      }
      return inner(url, init)
    }) as typeof fetch
    projectReply = () => Response.json({ open: true, id: 'proj-a', name: 'A', figures_dir: '/a' })
    try {
      await useProjectStore.getState().init()
      await vi.advanceTimersByTimeAsync(1000)
      expect(gone).toBe(1)
      expect(useProjectStore.getState()).toMatchObject({ phase: 'none', project: null, opened: [] })
      expect(currentProjectId()).toBeNull()
    } finally {
      scan.mockRestore()
    }
  })

  it('重试等待中 open(B) 且打开失败 → phase 落到 none（Picker），不停在 loading、无残留定时器', async () => {
    const inner = globalThis.fetch
    globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
      if (String(url).includes('/api/projects/open')) {
        return new Response(JSON.stringify({ error: 'boom' }), { status: 500 })
      }
      return inner(url as RequestInfo, init)
    }) as typeof fetch
    projectReply = () => new TypeError('Failed to fetch')
    const done = useProjectStore.getState().init()
    await vi.advanceTimersByTimeAsync(0)
    expect(projectCalls).toBe(1)
    await expect(useProjectStore.getState().open('/b')).rejects.toBeDefined()
    await done
    await vi.advanceTimersByTimeAsync(60_000)
    expect(projectCalls).toBe(1)
    expect(useProjectStore.getState().phase).toBe('none')
    expect(useProjectStore.getState().project).toBeNull()
    expect(vi.getTimerCount()).toBe(0)
  })
})
