/**
 * 新手引导舞台（`/?stage=1`）的隔离层（ADR 0229 §2）：**在任何应用模块求值之前**装上（`entry.ts` 同步装，之后才动态加载舞台）。
 *
 * 舞台是同源 iframe 里的第二个 JS 领域：真工作台的组件与 store 在这里各有一份，与外层窗口互不相干。同源意味着 localStorage /
 * 网络仍是共享的，所以这一层把出口全部接管：
 * - `localStorage` / `sessionStorage`：换成内存里的一份（开局复制真值，让语言 / 外观等偏好读得到），写入只留在内存；
 * - `fetch`：逐条过 `decide()`——只有白名单里、带着**本次引导示例副本**项目 id 的请求放行到本机后端；夹具里记下的几样 GET 就地回放；
 *   改图助手草稿类写请求就地回成功；其余一律不出门（挂起不回，不让组件落进错误态）；
 * - `XMLHttpRequest` / `EventSource` / `navigator.sendBeacon` / `window.open`：一律不出门。
 * 每一次都记进 `window.__stageBlocked`（只在内存，验收与排查时读）。
 *
 * 本模块不 import 任何应用模块（否则它们会先于它求值）。放行规则是纯函数 `decide()`，单测逐类覆盖。
 */

/** 放行到示例副本上的端点：渲染、图内编辑、导出。**不含**会问模型的 `POST /api/change-plans`。 */
export const LIVE_PATHS: readonly { method: 'GET' | 'POST' | 'ANY'; path: RegExp }[] = [
  { method: 'ANY', path: /^\/api\/render$/ },
  { method: 'ANY', path: /^\/api\/engine\/(render|manifest|preview|png|prewarm|session|environment|workdir)(\/|$)/ },
  { method: 'ANY', path: /^\/api\/runtime\/(preview|status|assets)$/ },
  { method: 'GET', path: /^\/api\/panels$/ },
  { method: 'ANY', path: /^\/api\/figure-snapshots?(\/|$)/ },
  { method: 'ANY', path: /^\/api\/export(\/(validate|start|state|cancel))?$/ },
]

/** 接引擎时这份副本的改图助手草稿 / 未落定提交：就地回「空」（副本是新建的，这就是它的真状态） */
export const LIVE_LOCAL: Readonly<Record<string, unknown>> = {
  '/api/ai/drafts': { draft: null, pendings: [], stamp: 0 },
  '/api/ai/drafts/pending': { pendings: [] },
}

/** 路径 → 真工作台那一刻这条 GET 的响应（抓取时记下、脱了敏） */
export type StageResponses = Record<string, { status: number; body: unknown }>

/**
 * 放行开关：
 * - `arming`：允许发出那一次「建示例副本并打开」（`POST /api/onboarding-stage/open`）；
 * - `pj`：示例副本的项目 id。只有**带着这个 pj**（查询参数或 `X-Tavotto-Project` 请求头）、命中 `LIVE_PATHS` 的请求才放行；
 *   没带 pj 的（会落到外层窗口的默认项目上）、别的项目的一律拦住；
 * - `caps`：助手那一站起只读放行 `GET /api/ai/capabilities`（右栏按用户此刻真的连接状态显示）。连接 AI 本身只在外层做。
 * - `closing`：允许发出那一次「关掉舞台自己开过、已经不用的那份副本」（`POST /api/onboarding-stage/close`：换了新副本 / 提前备好的没用上）；
 * - `onLost`：放行出门的副本请求回 409 `no_project`（这份副本已被关掉 / 回收）时调一次：舞台据此立即静默退回离线，不等超时。
 */
export interface StageLive {
  arming: boolean
  pj: string | null
  caps: boolean
  closing?: boolean
  onLost?: (() => void) | null
}

export interface StageBlocked {
  kind: 'fetch' | 'xhr' | 'eventsource' | 'beacon' | 'open'
  url: string
  /** 决定：放行 / 就地回放夹具 / 就地回成功 / 拦住 */
  verdict?: Verdict['kind']
}

declare global {
  interface Window {
    __stageBlocked?: StageBlocked[]
  }
}

export interface StageRequest {
  method: string
  /** 绝对地址 */
  url: string
  /** 请求头里的 `X-Tavotto-Project`（没有 = null） */
  headerPj: string | null
}

export type Verdict =
  | { kind: 'live' }
  | { kind: 'served'; status: number; body: unknown }
  | { kind: 'local'; body: unknown }
  | { kind: 'blocked' }

/** 一条请求放不放行（纯函数）：`origin` 是本页的源；`live` 是此刻的放行开关；`responses` 是夹具里记下的 GET 响应 */
export function decide(req: StageRequest, live: StageLive, responses: StageResponses, origin: string): Verdict {
  let u: URL
  try {
    u = new URL(req.url, origin)
  } catch {
    return { kind: 'blocked' }
  }
  if (u.origin !== origin) return { kind: 'blocked' }
  const method = req.method.toUpperCase()
  const path = u.pathname
  const pj = u.searchParams.get('pj') ?? req.headerPj
  if (live.arming && method === 'POST' && path === '/api/onboarding-stage/open') return { kind: 'live' }
  if (live.closing && method === 'POST' && path === '/api/onboarding-stage/close') return { kind: 'live' }
  if (live.pj && pj === live.pj) {
    if (LIVE_PATHS.some((r) => (r.method === 'ANY' || r.method === method) && r.path.test(path))) return { kind: 'live' }
    if (method === 'GET' && path in LIVE_LOCAL) return { kind: 'local', body: LIVE_LOCAL[path] }
  }
  if (live.caps && method === 'GET' && path === '/api/ai/capabilities') return { kind: 'live' }
  // 助手输入框的草稿 / 未落定提交：写一律就地回成功，不出门（演示时打字会触发草稿保存）
  if (method !== 'GET' && /^\/api\/ai\/drafts(\/pending)?$/.test(path)) {
    return { kind: 'local', body: method === 'DELETE' ? { deleted: true } : { ok: true, revision: 1, stamp: 0 } }
  }
  // `/api/ai/` 下其余的写请求（连接、登录、模型调用……）舞台里一律不出门
  if (method !== 'GET' && path.startsWith('/api/ai/')) return { kind: 'blocked' }
  const hit = method === 'GET' ? responses[path] : undefined
  if (hit) return { kind: 'served', status: hit.status, body: hit.body }
  return { kind: 'blocked' }
}

class MemoryStorage implements Storage {
  private m = new Map<string, string>()
  constructor(seed?: Storage) {
    try {
      if (seed)
        for (let i = 0; i < seed.length; i++) {
          const k = seed.key(i)
          if (k != null) this.m.set(k, seed.getItem(k) ?? '')
        }
    } catch {
      // 读不到真值（隐私模式等）就从空的开始
    }
  }
  get length() {
    return this.m.size
  }
  clear() {
    this.m.clear()
  }
  getItem(k: string) {
    return this.m.has(k) ? this.m.get(k)! : null
  }
  key(i: number) {
    return [...this.m.keys()][i] ?? null
  }
  removeItem(k: string) {
    this.m.delete(k)
  }
  setItem(k: string, v: string) {
    this.m.set(k, String(v))
  }
}

const live: StageLive = { arming: false, pj: null, caps: false }

/** 舞台改放行开关只经这里（不挂在 window 上，页面里别的代码改不到） */
export function stageLive(): StageLive {
  return live
}

const headerPjOf = (input: RequestInfo | URL, init?: RequestInit): string | null => {
  const h = init?.headers ?? (input instanceof Request ? input.headers : undefined)
  if (!h) return null
  if (h instanceof Headers) return h.get('X-Tavotto-Project')
  if (Array.isArray(h)) return h.find(([k]) => k.toLowerCase() === 'x-tavotto-project')?.[1] ?? null
  const rec = h as Record<string, string>
  return rec['X-Tavotto-Project'] ?? rec['x-tavotto-project'] ?? null
}

const urlOf = (u: unknown): string => (typeof u === 'string' ? u : u instanceof URL ? u.href : u instanceof Request ? u.url : String(u))

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

/** 装上隔离层。只装一次；`responses` 是夹具里记下的 GET 响应 */
export function installStageIsolation(responses: StageResponses = {}): void {
  if (window.__stageBlocked) return
  const blocked: StageBlocked[] = []
  window.__stageBlocked = blocked
  const origin = window.location.origin

  const mem = new MemoryStorage(window.localStorage)
  const sess = new MemoryStorage()
  Object.defineProperty(window, 'localStorage', { configurable: true, get: () => mem })
  Object.defineProperty(window, 'sessionStorage', { configurable: true, get: () => sess })

  const realFetch = window.fetch.bind(window)
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(urlOf(input), window.location.href).href
    const method = init?.method ?? (input instanceof Request ? input.method : 'GET')
    const v = decide({ method, url, headerPj: headerPjOf(input, init) }, live, responses, origin)
    blocked.push({ kind: 'fetch', url: `${method.toUpperCase()} ${new URL(url).pathname}`, verdict: v.kind })
    if (v.kind === 'live') {
      const pj = new URL(url).searchParams.get('pj') ?? headerPjOf(input, init)
      const sent = realFetch(input, init)
      // 带着副本 pj 出门的请求回 409 `no_project`：这份副本已被关掉 / 回收了，告诉舞台（它立即静默退回离线）
      if (pj && pj === live.pj && live.onLost)
        void sent.then((res) => {
          if (res.status === 409)
            void res
              .clone()
              .json()
              .then((b: { code?: unknown }) => {
                if (b?.code === 'no_project' && pj === live.pj) live.onLost?.()
              })
              .catch(() => undefined)
        }, () => undefined)
      return sent
    }
    if (v.kind === 'served') return Promise.resolve(json(v.body, v.status))
    if (v.kind === 'local') return Promise.resolve(json(v.body))
    return new Promise<Response>(() => {})
  }
  // 不继承真 XMLHttpRequest：连构造真的那一套都不要（构造本身不出门，但没必要带着它的状态机）
  class BlockedXhr extends EventTarget {
    readonly readyState = 0
    readonly status = 0
    readonly responseText = ''
    onreadystatechange = null
    onload = null
    onerror = null
    open(_method: string, url: string | URL) {
      blocked.push({ kind: 'xhr', url: urlOf(url), verdict: 'blocked' })
    }
    setRequestHeader() {}
    send() {}
    abort() {}
  }
  ;(window as unknown as { XMLHttpRequest: unknown }).XMLHttpRequest = BlockedXhr
  class BlockedEventSource extends EventTarget {
    readonly readyState = 0
    readonly url: string
    readonly withCredentials = false
    onopen = null
    onmessage = null
    onerror = null
    constructor(url: string | URL) {
      super()
      this.url = urlOf(url)
      blocked.push({ kind: 'eventsource', url: this.url, verdict: 'blocked' })
    }
    close() {}
  }
  ;(window as unknown as { EventSource: unknown }).EventSource = BlockedEventSource
  window.open = (url?: string | URL) => {
    blocked.push({ kind: 'open', url: url == null ? '' : urlOf(url), verdict: 'blocked' })
    return null
  }
  navigator.sendBeacon = (url: string | URL) => {
    blocked.push({ kind: 'beacon', url: urlOf(url), verdict: 'blocked' })
    return true
  }
}
