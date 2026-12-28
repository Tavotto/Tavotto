import { copyFileSync, mkdirSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { expect, test } from './fixtures'
import { horizontalOffenders } from './overflow'

test(
  '按被测物分面比较样本组，切换画法时显示实际刻度和位置列的用途',
  { tag: '@feature:data.analyte-panels' },
  async ({ app, page }, info) => {
    const source = path.resolve(import.meta.dirname, '../../tests/fixtures/data_figure_cases/public/elife-84988-fig1-data1-v1.xlsx')
    const figures = info.outputPath('project')
    mkdirSync(path.join(figures, 'data'), { recursive: true })
    const file = path.join(figures, 'data', path.basename(source))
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
    // 候选图的 id 每次会话随机：从出图回应里按 title_code 取，切换时只认 data-value
    const proposed = page.waitForResponse(
      async (r) =>
        r.url().includes('/api/ai/data-figure/propose') &&
        ((await r.json().catch(() => null))?.items ?? []).some((it: { title_code: string }) => it.title_code === 'scatter'),
      { timeout: 120_000 },
    )
    await page.locator('[data-studio-sheet][data-sheet="Figure_1A"]').click()
    const items: { id: string; title_code: string }[] = (await (await proposed).json()).items
    const idOf = (code: string) => items.find((it) => it.title_code === code)!.id
    const draft = page.locator('[data-data-draft]')
    const create = draft.locator('[data-candidate-create]')
    await expect(create).toBeEnabled({ timeout: 90_000 })
    const basis = draft.locator('[data-candidate-basis]')
    await expect(basis).toBeVisible()
    for (const label of ['120 个读数', '20 份样本', '「genotype」分为 2 组', '「compound_name」分成 6 个面板', '各面板单独设置纵轴刻度', '未按「pos_y」分组或校正']) {
      await expect(basis).toContainText(label)
    }
    const options = draft.locator('[data-candidate-switch]')
    const box = options.locator(`[data-value="${idOf('box_points')}"]`)
    await expect(box).toContainText('箱线 + 原始点')
    await expect(box).toBeEnabled({ timeout: 60_000 })
    await box.click()
    await expect(basis).toContainText('各面板共用纵轴刻度')
    await expect(basis).toContainText('未按「pos_y」分组或校正')
    const scatter = options.locator(`[data-value="${idOf('scatter')}"]`)
    await expect(scatter).toContainText('散点')
    await expect(scatter).toBeEnabled({ timeout: 60_000 })
    await scatter.click()
    await expect(draft.locator('[data-candidate-title]')).toHaveText('散点')
    await expect(basis).toContainText('各面板单独设置纵轴刻度')
    await expect(basis).not.toContainText('未按「pos_y」分组或校正')
    expect(await horizontalOffenders(page, '[data-data-draft]')).toEqual([])
    expect(readFileSync(file).equals(readFileSync(source))).toBe(true)
  },
)
