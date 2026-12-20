/**
 * 单例控件的取值工具（错题本 M-10 / L-078）：取到零个、多于一个都**明确失败**，不悄悄取第一个。
 *
 * 为什么：`root.querySelector(sel)` 在页面多渲染了一份时照样返回头一个，断言继续绿，重复渲染就被藏住。
 * 测试里自写的 `const q = (sel) => host.querySelector(sel)` 是同一个错法，只是包了一层。
 * `tests/test_first_match_selector_guard.py` 的第二层把「体内含 requireOne / queryAtMostOne」当作合规帮手。
 *
 * - `requireOne`：期望恰好一个（零个、多个都抛）。
 * - `queryAtMostOne`：期望「最多一个」，供「不出现」类断言用（零个返回 null，多个抛）。
 * - `queryAllOf`：明确要一批时用，不会被看护当成取第一个。
 */

function describeSel(sel: string, scope?: string): string {
  return scope ? `${sel}（在 ${scope} 内）` : sel
}

/** 恰好一个：零个与多于一个都抛，报出实际个数。 */
export function requireOne<T extends Element = HTMLElement>(root: ParentNode, sel: string): T {
  const all = root.querySelectorAll<T>(sel)
  if (all.length !== 1) {
    throw new Error(`期望恰好一个 ${describeSel(sel)}，实际 ${all.length} 个`)
  }
  return all[0]
}

/** 最多一个：零个返回 null（供「不出现」断言），多于一个抛。 */
export function queryAtMostOne<T extends Element = HTMLElement>(root: ParentNode, sel: string): T | null {
  const all = root.querySelectorAll<T>(sel)
  if (all.length > 1) {
    throw new Error(`期望最多一个 ${describeSel(sel)}，实际 ${all.length} 个`)
  }
  return all.length === 1 ? all[0] : null
}

/** 一批元素（明确要全集）。 */
export function queryAllOf<T extends Element = HTMLElement>(root: ParentNode, sel: string): T[] {
  return Array.from(root.querySelectorAll<T>(sel))
}
