/**
 * 界面大小里「此刻真正生效的整页倍率」这一个量（偏好与换档流程在 `lib/uiScale.ts`）。
 *
 * 单独一个叶子模块：`lib/desktop.ts` 换算菜单坐标要读它，而 `lib/uiScale.ts` 又要经 `lib/desktop.ts` 请壳缩放，
 * 放在一起就是 import 环。这里不许 import 任何应用模块。
 */
let applied = 1
const listeners = new Set<(next: number, prev: number) => void>()

/** 此刻真正生效的整页倍率（1 / 1.1 / 1.25）；浏览器恒为 1 */
export const appliedUiScale = (): number => applied

/** 生效倍率变了就回调（新值，旧值） */
export function onUiScaleApplied(cb: (next: number, prev: number) => void): () => void {
  listeners.add(cb)
  return () => void listeners.delete(cb)
}

/** 只给 `lib/uiScale.ts` 用：壳答应之后记下新倍率并通知 */
export function commitUiScale(next: number): void {
  const prev = applied
  applied = next
  if (next !== prev) listeners.forEach((cb) => cb(next, prev))
}
