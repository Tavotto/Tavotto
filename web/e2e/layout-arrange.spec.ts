import path from 'node:path'
import { fakeCodexDir } from './fakeCodex'
import { addSecondFigure, expect, test, waitForFigureEdit, type RunningApp } from './fixtures'

/**
 * 多图排版助手（ADR 0235 第 1 期）：画布上有两张图、什么都没选时，助手输入框的目标是整张画布；
 * 发一句话 → 整张画布的方案（假模型回固定内容）→ 每张图一张逐图方案卡 + 一行版面建议。
 * 模型缝由 `tests/support/e2e_change_plan_app.py` 的 `arrange` 模式换成假件；真后端、真 worker、真落盘。
 * `LAYOUT_ARRANGE_SHOTS=<目录>` 给了就顺手存浅 / 深色截图（审界面用，不是断言）。
 */
const SHOTS = process.env.LAYOUT_ARRANGE_SHOTS
const THEME = process.env.LAYOUT_ARRANGE_THEME ?? 'light'
const LOCALE = process.env.LAYOUT_ARRANGE_LOCALE ?? 'zh-CN'
const TAG = `${THEME}-${LOCALE}`

async function start(app: (o?: Parameters<typeof import('./fixtures').startApp>[0]) => Promise<RunningApp>) {
  return app({ planModel: 'arrange', env: { PATH: `${fakeCodexDir()}${path.delimiter}${process.env.PATH ?? ''}`, TAVOTTO_EXPERIMENTAL_SIWC: '0' } })
}

test('画布目标：两张图什么都没选 → 输入框可用；发话 → 逐图方案卡 + 版面建议行', async ({ app, page }) => {
  const a = await start(app)
  await page.addInitScript(
    ([theme, locale]) => {
      try {
        window.localStorage.setItem('tavotto.ui', JSON.stringify({ theme }))
        window.localStorage.setItem('tavotto.locale', locale)
      } catch {
        /* about:blank */
      }
    },
    [THEME, LOCALE],
  )
  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  await page.keyboard.press('Escape')
  await addSecondFigure(page)
  await page.mouse.click(430, 650) // 点画布空白处：什么都不选
  await page.keyboard.press('Escape')
  await page.locator('[data-inspector-tab="assistant"]').click()
  const input = page.locator('[data-ai-input]')
  await expect(input).toBeEnabled({ timeout: 30_000 })
  await page.waitForTimeout(2500) // 进入多图排版的提示与顶栏过渡都落定再截
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `layoutstory-empty-${TAG}.png`) })
  await input.fill('把这两张图的线条都加粗')
  await page.locator('[data-ai-send="send"]').click()
  await expect(page.locator('[data-change-plan-card]').first()).toBeVisible({ timeout: 90_000 })
  await expect(page.locator('[data-suggestion-layout-hint], [data-layout-arrange-turn]').first()).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('[data-change-plan-card="ready"]')).toHaveCount(2, { timeout: 150_000 })
  await page.waitForTimeout(800)
  const scrollAll = (to: 'top' | 'bottom') =>
    page.evaluate((where) => {
      for (const el of Array.from(document.querySelectorAll<HTMLElement>('*'))) {
        if (el.scrollHeight > el.clientHeight + 20 && /(auto|scroll)/.test(getComputedStyle(el).overflowY) && el.getBoundingClientRect().left > 900) el.scrollTop = where === 'top' ? 0 : el.scrollHeight
      }
    }, to)
  await scrollAll('top')
  await page.waitForTimeout(400)
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `layoutstory-top-${TAG}.png`) })
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `layoutstory-plans-${TAG}.png`) })
})
