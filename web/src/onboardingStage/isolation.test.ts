/**
 * 舞台隔离层（`isolation.ts`，ADR 0229 §2）。判据的主语：
 * - 放行表量的是 `decide()` 对**一条请求**（方法、地址、带不带副本的 pj）给出的决定；
 * - 安装后的出口量的是**本页的全局对象**（fetch / XHR / EventSource / sendBeacon / window.open / localStorage）在装上之后的行为：
 *   底层真 fetch 有没有被调到、真 localStorage 有没有被写到。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { decide, installStageIsolation, stageLive, type StageLive, type StageResponses } from './isolation'

const ORIGIN = 'http://127.0.0.1:5089'
const COPY = 'a1b2c3d4e5f6'
const PLAN = '0123456789abcdef01234567'
const RESPONSES: StageResponses = { '/api/registry': { status: 200, body: { scripts: {} } } }

const off: StageLive = { arming: false, pj: null, caps: false }
const opened: StageLive = { arming: false, pj: COPY, caps: false }

const run = (method: string, path: string, live: StageLive, headerPj: string | null = null) =>
  decide({ method, url: ORIGIN + path, headerPj }, live, RESPONSES, ORIGIN).kind

describe('放行表：带着示例副本 pj 的白名单请求才出门', () => {
  it.each([
    ['POST', '/api/engine/render'],
    ['GET', '/api/engine/manifest/x'],
    ['POST', '/api/runtime/preview'],
    ['GET', '/api/panels'],
    ['POST', '/api/export/start'],
    ['GET', '/api/export/state'],
  ])('%s %s：带副本 pj（请求头或查询参数）放行', (method, path) => {
    expect(run(method, path, opened, COPY)).toBe('live')
    expect(run(method, `${path}${path.includes('?') ? '&' : '?'}pj=${COPY}`, opened)).toBe('live')
  })

  it.each([
    ['POST', '/api/engine/render'],
    ['POST', '/api/export/start'],
  ])('%s %s：不带 pj（会落到外层的默认项目上）、别的项目的 pj、还没开副本时一律拦住', (method, path) => {
    expect(run(method, path, opened)).toBe('blocked')
    expect(run(method, path, opened, 'ffffffffffff')).toBe('blocked')
    expect(run(method, path, off, COPY)).toBe('blocked')
  })

  it.each([
    ['POST', '/api/change-plans'], // 会问模型的改图助手方案：舞台里永远不发
    ['POST', `/api/change-plans/${PLAN}/revise`],
    ['POST', `/api/change-plans/${PLAN}/apply-script`],
    // 助手站不再演示：修改方案的轮询 / 前后对比图 / 收起、示例建议一律不放行
    ['GET', `/api/change-plans/${PLAN}`],
    ['GET', `/api/change-plans/${PLAN}/before.png`],
    ['POST', `/api/change-plans/${PLAN}/discard`],
    ['POST', '/api/onboarding-stage/suggest'],
    ['POST', '/api/onboarding-stage/open'], // 只在 arming 那一次
    ['POST', '/api/onboarding-stage/close'],
    ['POST', '/api/projects/open'],
    ['GET', '/api/project'],
    ['POST', '/api/telemetry/event'],
  ])('%s %s：不在白名单，带着副本 pj 也拦住', (method, path) => {
    expect(run(method, path, opened, COPY)).toBe('blocked')
  })

  it('建副本那一次：只在 arming 时放行 POST /api/onboarding-stage/open', () => {
    expect(run('POST', '/api/onboarding-stage/open', { ...off, arming: true })).toBe('live')
    expect(run('GET', '/api/onboarding-stage/open', { ...off, arming: true })).toBe('blocked')
    expect(run('POST', '/api/onboarding-stage/open', off)).toBe('blocked')
  })

  it('关掉舞台自己不再用的那份副本：只在 closing 时放行 POST /api/onboarding-stage/close', () => {
    expect(run('POST', '/api/onboarding-stage/close', { ...off, closing: true })).toBe('live')
    expect(run('GET', '/api/onboarding-stage/close', { ...off, closing: true })).toBe('blocked')
    expect(run('POST', '/api/onboarding-stage/close', off)).toBe('blocked')
    expect(run('POST', '/api/onboarding-stage/close', opened, COPY)).toBe('blocked')
  })

  it('能力表：只在 caps 打开时只读放行；写一律拦', () => {
    expect(run('GET', '/api/ai/capabilities', { ...off, caps: true })).toBe('live')
    expect(run('GET', '/api/ai/capabilities', off)).toBe('blocked')
    expect(run('POST', '/api/ai/capabilities', { ...off, caps: true })).toBe('blocked')
  })

  it.each([
    ['POST', '/api/ai/connections'],
    ['POST', '/api/ai/siwc/login'],
    ['POST', '/api/ai/run'],
    ['DELETE', '/api/ai/connections/x'],
    ['PUT', '/api/ai/settings'],
  ])('/api/ai/ 写请求 %s %s：带不带 pj、caps 开不开都不出门', (method, path) => {
    expect(run(method, path, { ...opened, caps: true }, COPY)).toBe('blocked')
  })

  it('助手草稿：写就地回成功、读（带副本 pj）就地回空，都不出门', () => {
    expect(run('PUT', '/api/ai/drafts', off)).toBe('local')
    expect(run('DELETE', '/api/ai/drafts/pending', off)).toBe('local')
    expect(run('GET', '/api/ai/drafts', opened, COPY)).toBe('local')
  })

  it('夹具里记下的 GET 就地回放；别的 GET 拦住', () => {
    expect(run('GET', '/api/registry', off)).toBe('served')
    expect(run('POST', '/api/registry', off)).toBe('blocked')
    expect(run('GET', '/api/whatever', off)).toBe('blocked')
  })

  it('别的源一律拦（哪怕路径与 pj 都对）', () => {
    expect(decide({ method: 'POST', url: `https://evil.example/api/engine/render?pj=${COPY}`, headerPj: null }, opened, RESPONSES, ORIGIN).kind).toBe('blocked')
  })
})

describe('装上之后的出口', () => {
  const realFetch = vi.fn(async () => new Response('{}'))
  let realStorage: Storage
  let saved: Record<string, PropertyDescriptor | undefined>

  beforeEach(() => {
    saved = {
      fetch: Object.getOwnPropertyDescriptor(window, 'fetch'),
      localStorage: Object.getOwnPropertyDescriptor(window, 'localStorage'),
      sessionStorage: Object.getOwnPropertyDescriptor(window, 'sessionStorage'),
      XMLHttpRequest: Object.getOwnPropertyDescriptor(window, 'XMLHttpRequest'),
      EventSource: Object.getOwnPropertyDescriptor(window, 'EventSource'),
      open: Object.getOwnPropertyDescriptor(window, 'open'),
    }
    realStorage = window.localStorage
    realStorage.setItem('tavotto.ui', '{"theme":"dark"}')
    window.fetch = realFetch as unknown as typeof fetch
    delete window.__stageBlocked
    Object.assign(stageLive(), { arming: false, pj: null, caps: false })
    installStageIsolation(RESPONSES)
  })

  afterEach(() => {
    for (const [k, d] of Object.entries(saved)) {
      if (d) Object.defineProperty(window, k, d)
      else delete (window as unknown as Record<string, unknown>)[k]
    }
    delete window.__stageBlocked
    realStorage.clear()
    realFetch.mockClear()
  })

  it('localStorage：读得到开局的真值，写只留在内存，真 localStorage 一个字节不变', () => {
    expect(window.localStorage.getItem('tavotto.ui')).toBe('{"theme":"dark"}')
    window.localStorage.setItem('tavotto.ui', '{"theme":"light"}')
    window.localStorage.setItem('tavotto.new', 'x')
    expect(window.localStorage.getItem('tavotto.ui')).toBe('{"theme":"light"}')
    expect(realStorage.getItem('tavotto.ui')).toBe('{"theme":"dark"}')
    expect(realStorage.getItem('tavotto.new')).toBeNull()
  })

  it('fetch：拦住的请求挂起不回、不调底层；放行的才调底层；都记下', async () => {
    let settled = false
    void window.fetch('/api/project').then(() => (settled = true))
    await new Promise((ok) => setTimeout(ok, 10))
    expect(settled).toBe(false)
    expect(realFetch).not.toHaveBeenCalled()

    stageLive().pj = COPY
    await window.fetch('/api/engine/render', { method: 'POST', headers: { 'X-Tavotto-Project': COPY } })
    expect(realFetch).toHaveBeenCalledTimes(1)

    const served = await window.fetch('/api/registry')
    expect(await served.json()).toEqual({ scripts: {} })
    expect(realFetch).toHaveBeenCalledTimes(1)
    expect(window.__stageBlocked?.map((b) => b.verdict)).toEqual(['blocked', 'live', 'served'])
  })

  it('副本请求回 409 no_project（副本已被关掉 / 回收）：调一次 onLost；别的 409 与别的 pj 不调', async () => {
    const onLost = vi.fn()
    Object.assign(stageLive(), { pj: COPY, onLost })
    const reply = (status: number, body: object) => realFetch.mockImplementationOnce(async () => new Response(JSON.stringify(body), { status }))
    reply(409, { code: 'conflict' })
    await window.fetch(`/api/engine/render?pj=${COPY}`, { method: 'POST' })
    reply(200, {})
    await window.fetch(`/api/engine/render?pj=${COPY}`, { method: 'POST' })
    await new Promise((ok) => setTimeout(ok, 10))
    expect(onLost).not.toHaveBeenCalled()
    reply(409, { code: 'no_project' })
    const res = await window.fetch('/api/engine/render', { method: 'POST', headers: { 'X-Tavotto-Project': COPY } })
    // 调用方照样拿到原样的回包（body 没被读掉）
    expect(await res.json()).toEqual({ code: 'no_project' })
    await new Promise((ok) => setTimeout(ok, 10))
    expect(onLost).toHaveBeenCalledTimes(1)
    Object.assign(stageLive(), { onLost: null })
  })

  it('window.open / sendBeacon / XHR / EventSource：一律不出门', () => {
    expect(window.open('https://chatgpt.com/auth')).toBeNull()
    expect(navigator.sendBeacon('/api/onboarding-stage/close')).toBe(true)
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/ai/connections')
    xhr.send()
    const es = new EventSource('/api/events')
    es.close()
    expect(window.__stageBlocked?.map((b) => b.kind)).toEqual(['open', 'beacon', 'xhr', 'eventsource'])
    expect(realFetch).not.toHaveBeenCalled()
  })
})
