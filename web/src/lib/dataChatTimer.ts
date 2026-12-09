/**
 * 助手「从数据出图」轮询的计时器（只有这一个）。与 `prepareTimer.ts` 同一个理由放在没有依赖的小模块里：测试的全局 `afterEach`
 * 要停掉它（L-087），又不能为此 import store——那会让 setup 先于用例的 `vi.mock` 绑死真实的接口模块。
 */
let timer: ReturnType<typeof setTimeout> | null = null

/** 重新排一拍（已有的那一拍作废） */
export function armDataChatTimer(fn: () => void, ms: number): void {
  if (timer != null) clearTimeout(timer)
  timer = setTimeout(() => {
    timer = null
    fn()
  }, ms)
}

export function cancelDataChatTimer(): void {
  if (timer != null) clearTimeout(timer)
  timer = null
}
