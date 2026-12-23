/**
 * 开局只读探测（#1175）。连接直接断开按退避表重试；既不成功也不失败时，
 * 第一次 GET /api/project 和已认领项目的首批只读清单可在各自预算内再试一次。收到 HTTP
 * 失败响应仍交给上层。不能套在登录、写入、打开项目或渲染上（登录另有自己的重试，见 desktop.ts 的 redeemNonce：
 * 这里第一次只等 5 秒就中止，会丢掉已兑换的 cookie）。
 *
 * 本文件刻意不依赖任何 store / api：测试的 setup 要 import 它。
 */
export const BOOT_REQUEST_TIMEOUT_MS = 15_000
export const PROJECT_CONNECT_RETRY_DELAYS_MS: readonly number[] = [500, 1000, 1500, 2000, 3000, 4000]
export const STARTUP_PROBE_CANCELLED = new Error('startup probe cancelled')
export const STARTUP_PROBE_TIMEOUT = new Error('startup probe timed out')

/**
 * 真正的连接层失败：浏览器 `fetch` 没拿到任何响应时 reject 的是 `TypeError`。
 * 收到了响应但体不是 JSON（代理回 HTML → `SyntaxError`）、或带 HTTP 状态的 ApiError 都不算。
 */
export const isConnectFailure = (e: unknown): boolean => e instanceof TypeError

/** 包括读取响应体和等下一次尝试的时间，几个并行读取互不覆盖。 */
const waiters = new Set<() => void>()
let epoch = 0

/** 当前探测代次：调用方开头捕获，之后每个 await 回来核对，不一致 = 已被取消 / 取代。 */
export function startupProbeEpoch(): number {
  return epoch
}

export function cancelStartupProbe(): void {
  epoch += 1
  for (const w of [...waiters]) w()
}

/** 只用于能在界面挂载后补齐的列表和翻译。认证与项目归属必须等到明确结果。 */
export async function waitForStartupExtras(task: Promise<void>, ms: number): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    await Promise.race([task, new Promise<void>((resolve) => {
      timer = setTimeout(resolve, ms)
    })])
  } finally {
    clearTimeout(timer)
  }
}

/**
 * 计时贯穿响应头和 JSON 解析。除了通知浏览器停止请求，还要主动结束等待：
 * 消费者可能已在读响应体，或根本没理会 abort。迟到的 409 在 API 层也要认同一信号。
 */
export async function readStartup<T>(
  read: (signal: AbortSignal) => Promise<T>,
  ms = BOOT_REQUEST_TIMEOUT_MS,
): Promise<T> {
  if (ms <= 0) throw STARTUP_PROBE_TIMEOUT
  const ctl = new AbortController()
  let cancel!: () => void
  let timer!: ReturnType<typeof setTimeout>
  const stop = new Promise<never>((_, reject) => {
    const end = (why: Error) => {
      reject(why)
      ctl.abort()
    }
    cancel = () => end(STARTUP_PROBE_CANCELLED)
    waiters.add(cancel)
    timer = setTimeout(() => end(STARTUP_PROBE_TIMEOUT), ms)
  })
  try {
    return await Promise.race([read(ctl.signal), stop])
  } finally {
    clearTimeout(timer)
    waiters.delete(cancel)
  }
}

export async function retryOnConnectFailure<T>(
  fn: (signal: AbortSignal) => Promise<T>,
  deadline: number,
): Promise<T> {
  const mine = epoch
  for (let attempt = 0; ; attempt += 1) {
    const left = deadline - performance.now()
    // 第一次完全没回音时给第二次留时间；后续不再按超时重试。
    const budget = attempt === 0 ? Math.min(5_000, left) : left
    try {
      const value = await readStartup(fn, budget)
      if (mine !== epoch) throw STARTUP_PROBE_CANCELLED
      return value
    } catch (e) {
      if (mine !== epoch || e === STARTUP_PROBE_CANCELLED) throw STARTUP_PROBE_CANCELLED
      if (e === STARTUP_PROBE_TIMEOUT && budget < left) continue
      const delay = PROJECT_CONNECT_RETRY_DELAYS_MS[attempt]
      if (!isConnectFailure(e) || delay === undefined) throw e
      if (performance.now() + delay >= deadline) throw STARTUP_PROBE_TIMEOUT
      await new Promise<void>((resolve) => {
        const done = (): void => {
          clearTimeout(t)
          waiters.delete(done)
          resolve()
        }
        const t = setTimeout(done, delay)
        waiters.add(done)
      })
      if (mine !== epoch) throw STARTUP_PROBE_CANCELLED
    }
  }
}
