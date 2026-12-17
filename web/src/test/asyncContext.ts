/**
 * 异步上下文切换夹具（ADR 0244 第二期 C 类；错题本 M-19 / M-20）。
 *
 * 要摆出的场景：打开项目 A → 发起异步操作 → 请求停在指定位置 → 切到项目 B（或同项目切文档、删掉对象、关弹窗）
 * → 放行 A 的旧请求 → 断言 B 没被污染。时序全靠**栅栏**（可控 Promise）与 `await` 推进，不靠 sleep、不猜时长。
 *
 * - `deferred()`：一个手动放行的 Promise。
 * - `controlledCall()`：可控的异步函数。每次调用都记成一条「在途请求」并停住，由测试按序号放行 / 拒绝，
 *   所以「同一操作连点两次、第二次先返回」「A 的旧请求在 B 之后才回来」都能显式摆出来。
 *   `reached(n)` 在第 n 次调用真的发生时才 resolve（事件驱动，不轮询）。
 * - `drain()`：把已经就绪的微任务链推完（放行之后让 await 之后的代码跑到下一个停点）。
 * - `switchProject()` / `switchProjectBack()`：与产品同一条切换路径（`setCurrentProjectId`，项目代际随之 +1）。
 *
 * 用法（断言写在用户可观察的状态上：store 里 B 的数据、写出的文件、画面）：
 *
 *   const upload = controlledCall<[string], { id: string }>()
 *   vi.mocked(api.upload).mockImplementation(upload.fn)
 *   setCurrentProjectId('pj_a')
 *   const run = doThing()                // 发起，停在 upload 里
 *   await upload.reached(1)              // 确认请求已发出
 *   switchProject('pj_b')                // 切走
 *   upload.resolve(1, { id: 'old' })     // 放行 A 的旧请求
 *   await run; await drain()
 *   expect(useXxxStore.getState().items).toEqual([])   // B 没被污染
 */
import { currentProjectId, setCurrentProjectId } from '@/lib/session'

export interface Deferred<T> {
  promise: Promise<T>
  resolve: (v: T) => void
  reject: (e: unknown) => void
  readonly settled: boolean
}

export function deferred<T = void>(): Deferred<T> {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  let settled = false
  const promise = new Promise<T>((res, rej) => {
    resolve = (v) => {
      settled = true
      res(v)
    }
    reject = (e) => {
      settled = true
      rej(e)
    }
  })
  return {
    promise,
    resolve,
    reject,
    get settled() {
      return settled
    },
  }
}

export interface PendingCall<A extends unknown[]> {
  /** 第几次调用（从 1 起） */
  readonly n: number
  readonly args: A
  /** 这次调用发出那一刻的项目：断言「请求属于哪个项目」用 */
  readonly project: string | null
  readonly settled: boolean
}

export interface ControlledCall<A extends unknown[], R> {
  /** 当 mock 实现用：每次调用返回一个停住的 Promise */
  fn: (...args: A) => Promise<R>
  calls: ReadonlyArray<PendingCall<A>>
  /** 第 n 次调用已经发生时 resolve（已发生则立即） */
  reached: (n?: number) => Promise<void>
  resolve: (n: number, value: R) => void
  reject: (n: number, error: unknown) => void
  /** 放行所有还停着的调用（收尾用，防悬挂 Promise） */
  resolveAll: (value: R) => void
}

export function controlledCall<A extends unknown[] = [], R = void>(): ControlledCall<A, R> {
  const slots: Array<{ call: PendingCall<A>; d: Deferred<R> }> = []
  const waiters: Array<{ n: number; d: Deferred<void> }> = []
  const slotOf = (n: number) => {
    const s = slots[n - 1]
    if (!s) throw new Error(`第 ${n} 次调用还没发生（已发生 ${slots.length} 次）`)
    return s
  }
  return {
    fn: (...args: A) => {
      const d = deferred<R>()
      const n = slots.length + 1
      slots.push({
        call: {
          n,
          args,
          project: currentProjectId(),
          get settled() {
            return d.settled
          },
        },
        d,
      })
      for (const w of waiters.filter((x) => x.n <= n)) w.d.resolve()
      return d.promise
    },
    get calls() {
      return slots.map((s) => s.call)
    },
    reached: (n = 1) => {
      if (slots.length >= n) return Promise.resolve()
      const d = deferred<void>()
      waiters.push({ n, d })
      return d.promise
    },
    resolve: (n, value) => slotOf(n).d.resolve(value),
    reject: (n, error) => slotOf(n).d.reject(error),
    resolveAll: (value) => {
      for (const s of slots) if (!s.d.settled) s.d.resolve(value)
    },
  }
}

/** 推完已就绪的微任务链（放行之后，让 await 之后的代码跑到下一个停点）。不用定时器。 */
export async function drain(rounds = 25): Promise<void> {
  for (let i = 0; i < rounds; i++) await Promise.resolve()
}

const trail: Array<string | null> = []

/** 切到另一个项目（与产品同一条路径：项目代际 +1，`captureProjectEpoch` 守卫随之失效） */
export function switchProject(id: string | null): void {
  trail.push(currentProjectId())
  setCurrentProjectId(id)
}

/** 切回上一个项目（A → B → A：id 相同但已换代，旧守卫仍然失效） */
export function switchProjectBack(): void {
  if (!trail.length) throw new Error('没有可切回的项目')
  setCurrentProjectId(trail.pop() ?? null)
}

/** 每个用例开头调用：清掉切换轨迹，并落在起点项目 */
export function startInProject(id: string): void {
  trail.length = 0
  setCurrentProjectId(id)
}
