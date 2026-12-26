import { copyFileSync, mkdirSync, mkdtempSync, readFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test } from './fixtures'
import { horizontalOffenders } from './overflow'

test(
  '数据页名录：按记录汇总 → 查看原表 → 键盘返回汇总，源文件不变',
  { tag: '@feature:data.record-counts' },
  async ({ app, page }) => {
    // PX-58 公开附件。县会重复出现，统计的是工作表里的记录数。
    const source = path.resolve(import.meta.dirname, '../../tests/fixtures/data_figure_cases/public/zenodo-15897647.xlsx')
    const figures = mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-records-'))
    mkdirSync(path.join(figures, 'data'))
    const file = path.join(figures, 'data', '名录.xlsx')
    copyFileSync(source, file)
    const a = await app({ figures, dataFigure: true })
    await page.goto(a.baseURL)
    const rail = page.locator('[data-rail="data"]')
    await expect(rail).toBeVisible({ timeout: 60_000 })
    await expect(async () => {
      if ((await rail.getAttribute('aria-expanded')) !== 'true') await rail.click()
      await expect(rail).toHaveAttribute('aria-expanded', 'true', { timeout: 3_000 })
    }).toPass({ timeout: 30_000 })
    const workbook = page.locator('[data-studio-file][data-kind="workbook"]')
    await expect(workbook).toHaveAttribute('aria-expanded', /true|false/, { timeout: 60_000 })
    if ((await workbook.getAttribute('aria-expanded')) === 'false') await workbook.click()
    await page.locator('[data-studio-sheet]').filter({ has: page.getByText('方言区', { exact: true }) }).click()

    const meta = page.locator('[data-data-panel-meta]')
    const toggle = meta.locator('[data-data-toggle-frequency]')
    const table = page.locator('[data-studio-preview]')
    const expectSummary = async () => {
      await expect(meta).toContainText('按记录汇总，未加权', { timeout: 60_000 })
      await expect(meta).toContainText('3281')
      await expect(toggle).toHaveText('查看原表')
      await expect(toggle).toBeEnabled({ timeout: 60_000 })
      await expect(toggle).toBeInViewport({ ratio: 1 })
      await expect(table.locator('th')).toHaveCount(2)
      await expect(table.locator('tbody tr').filter({ hasText: '官话' })).toContainText('2057')
      expect(await horizontalOffenders(page, '[data-data-panel-meta]')).toEqual([])
    }
    await expectSummary()
    await toggle.click()
    await expect(toggle).toHaveText('按记录汇总', { timeout: 60_000 })
    await expect(toggle).toBeEnabled({ timeout: 60_000 })
    await expect(meta).not.toContainText('未加权')
    await expect(table.locator('th')).toHaveCount(10)
    await expect(table).toContainText('省编码')
    await expect(table).toContainText('大观区')
    await toggle.focus()
    await page.keyboard.press('Enter')
    await expectSummary()
    expect(readFileSync(file).equals(readFileSync(source))).toBe(true)
  },
)
