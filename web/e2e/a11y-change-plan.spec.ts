/**
 * 改图助手的修改方案卡与方案弹窗的无障碍门禁（1.0 发布前清单 S16）。
 *
 * 要假模型入口（`AppOptions.planModel`，只在源码形态下有），所以单独一份、列在 `playwright.config.ts` 的 `SOURCE_ONLY`
 * （打包产物那条腿不跑它；posix-e2e 照常执行）。其余 1.0 界面在 `a11y-1-0-surfaces.spec.ts`，判据同一套（`a11yKit.ts`）。
 * 进入界面的步骤抄自 `change-plan.spec.ts`；语言无关写法（只认 data-*）。
 */
import path from 'node:path'
import {
  contrastCoveredByOurOwnRuler,
  dialogBackgroundIsInert,
  expectAccessible,
  expectDialogFocusDiscipline,
  expectKeyboardReach,
  headingOrderCheckedByOurselves,
} from './a11yKit'
import { fakeCodexDir } from './fakeCodex'
import { expect, test, waitForFigureEdit } from './fixtures'

test('修改方案卡与方案弹窗：axe 干净 + 键盘走得进 + 弹窗焦点 trap 与 Escape 后焦点恢复', async ({ app, page }) => {
  // 假 codex 当订阅登录：改图助手算「已连上」才发得出指令（同 change-plan.spec.ts）
  const a = await app({ planModel: 'ok', env: { PATH: `${fakeCodexDir()}${path.delimiter}${process.env.PATH ?? ''}`, TAVOTTO_EXPERIMENTAL_SIWC: '0' } })
  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  await expect(page.locator('[data-figure-pending]')).toHaveCount(0, { timeout: 60_000 }) // 图落定再发指令，方案才不会被后到的重画判成过期
  await page.locator('[data-inspector-tab="assistant"]').click()
  await expect(page.locator('[data-ai-input]')).toBeEnabled({ timeout: 30_000 })
  await page.locator('[data-ai-input]').fill('把线条加粗一点')
  await page.locator('[data-ai-send="send"]').click()

  // 方案出来（待确认）：量的是这张卡，不是空的助手页
  const card = page.locator('[data-change-plan-card]')
  await expect(card).toHaveAttribute('data-change-plan-card', 'ready', { timeout: 60_000 })
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
  await expectAccessible(page, { allow: [contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves], root: '[data-inspector-panel]' })
  await expectKeyboardReach(page, '[data-change-plan-card]', { min: 2 })

  // 「查看」：键盘打开方案弹窗
  const view = page.locator('[data-change-plan-view]')
  await view.focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('[data-change-plan-dialog]')).toBeVisible()
  await expectAccessible(page, { allow: [dialogBackgroundIsInert, contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves] })
  await expectDialogFocusDiscipline(page, '[role="dialog"]', view)
})
