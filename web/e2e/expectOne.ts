/**
 * Playwright 里的单例断言（错题本 M-10 / L-078）：先断言恰好一个，再把那个 locator 交回去用。
 * 不用 `.first()`：页面多渲染一份时 `.first()` 照样绿，重复渲染被藏住。
 *
 * ```ts
 * const bar = await expectOne(page.locator('[data-context-bar]'))
 * await bar.click()
 * ```
 *
 * 零个与多于一个都失败（`toHaveCount(1)` 带自动重试，等元素出现 / 收敛到恰好一个）。
 * `tests/test_first_match_selector_guard.py` 的第二层把「体内含 expectOne」的帮手当作合规。
 */
import type { Locator } from '@playwright/test'
import { expect } from '@playwright/test'

export async function expectOne(locator: Locator): Promise<Locator> {
  await expect(locator).toHaveCount(1)
  return locator
}
