/**
 * 「让 AI 整理数据」轮询的计时器（只有这一个）。放在没有依赖的小模块里：测试的全局 `afterEach`（`test/setup.ts`）要能在每条用例之后
 * 停掉它（store 级定时器不属于任何组件，活过用例会在 jsdom 拆掉后报 `document is not defined`，L-087），
 * 又不能为此 import 整个 store——那会让 setup 先于用例的 `vi.mock` 绑死真实的接口模块。
 */
let timer: ReturnType<typeof setTimeout> | null = null

export const prepareTimerArmed = (): boolean => timer != null

export function armPrepareTimer(fn: () => void, ms: number): void {
  if (timer != null) return
  timer = setTimeout(() => {
    timer = null
    fn()
  }, ms)
}

export function cancelPrepareTimer(): void {
  if (timer != null) clearTimeout(timer)
  timer = null
}
