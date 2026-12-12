import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test } from './fixtures'
import { card, expectPageNotShifted, openDetails, openScanResultsFromPalette, pill, primary, workPanelRect } from './prepCard'

/**
 * 准备引导卡（T13b）的英文一遍：en-US 文案同样极简（一句话、一个主按钮），可达名与布局在英文下照样成立。
 * 只有一个用 argparse 的绘图脚本（一个必填参数）：卡片自动弹出 → Open and run → 1 argument missing（Continue 置灰，没有运行）→
 * 填上 → Continue（V2 PR4：这就是「打开并运行」的继续，接着认领 run_when_ready）→ 运行 → 自动进入编辑（卡片收起）。
 * 真后端、真 worker；全程不联网。
 */
test.use({ locale: 'en-US' })

const SCRIPT = [
  'import argparse',
  'import matplotlib',
  'matplotlib.use("Agg")',
  'import matplotlib.pyplot as plt',
  '',
  'def main():',
  '    p = argparse.ArgumentParser()',
  '    p.add_argument("--scale", type=float, required=True, help="Scale factor")',
  '    a = p.parse_args()',
  '    fig, ax = plt.subplots(figsize=(3, 2))',
  '    ax.plot([0, 1, 2], [0, a.scale, 0])',
  '    fig.savefig("curve.pdf")',
  '',
  'if __name__ == "__main__":',
  '    main()',
  '',
].join('\n')

test('English guide card: one sentence, one primary button, through to editing', async ({ app, page }) => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-prep-en-'))
  const project = path.join(root, 'proj')
  mkdirSync(project, { recursive: true })
  writeFileSync(path.join(project, 'plot.py'), SCRIPT, 'utf-8')
  let a: Awaited<ReturnType<typeof app>> | undefined
  try {
    a = await app({ figures: project })
    await page.setViewportSize({ width: 1400, height: 900 })
    await page.goto(a.baseURL)
    await expect(page.locator('[data-work-panel]')).toBeVisible({ timeout: 30_000 })
    const before = await workPanelRect(page)

    await openScanResultsFromPalette(page)
    await expect(card(page)).toHaveAttribute('data-prep-state', 'discover', { timeout: 30_000 })
    await expect(card(page).locator('[data-prep-line]')).toHaveText('Found plotting script plot.py')
    await expect(primary(page)).toHaveText('Open and run')
    await expect(card(page).locator('[data-prep-later]')).toHaveText('Later')
    expect(await workPanelRect(page)).toEqual(before)
    await expectPageNotShifted(page)

    await primary(page).click()
    await expect(card(page)).toHaveAttribute('data-prep-state', 'args', { timeout: 60_000 })
    await expect(card(page).locator('[data-prep-line]')).toHaveText('1 argument missing')
    await expect(primary(page)).toHaveText('Continue')
    await expect(primary(page)).toBeDisabled()
    await expect(card(page)).not.toContainText('Ready to run')
    await card(page).getByRole('textbox', { name: 'Value 1 of --scale' }).fill('2')
    await expect(card(page).locator('[data-prep-line]')).toHaveText('Arguments filled in')
    await primary(page).click()
    // Continue 之后不再停在「Ready to run」：意图接着运行，画好一张图就自动进入编辑，卡片收起
    await expect(card(page)).toHaveCount(0, { timeout: 120_000 })
    await expect(pill(page)).toHaveCount(0)
    await expect(page.locator('[data-element-svg] svg').first()).toBeVisible({ timeout: 120_000 })
  } finally {
    // Windows 上后端仍持有 figure_snapshots/.lock 时，不能先删项目目录。
    try {
      await a?.stop()
      if (a) {
        expect(a.proc.exitCode !== null || a.proc.signalCode !== null, 'backend must exit before removing its project').toBe(true)
      }
    } finally {
      if (!a || a.proc.exitCode !== null || a.proc.signalCode !== null) {
        rmSync(root, { recursive: true, force: true })
      }
    }
  }
})

/** English twin of the script error card (UX 3.1): same broken script, English title, reason and clipboard text. */
test('English script error card: title, reason, copied fix instructions', async ({ app, page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-prep-err-en-'))
  const project = path.join(root, 'proj')
  mkdirSync(project, { recursive: true })
  writeFileSync(
    path.join(project, 'fig8_broken.py'),
    [
      'import matplotlib',
      'matplotlib.use("Agg")',
      'import matplotlib.pyplot as plt',
      '',
      'fig, ax = plt.subplots()',
      'ax.plot(x, y)',
      'fig.savefig("fig8.pdf")',
      '',
    ].join('\n'),
    'utf-8',
  )
  let a: Awaited<ReturnType<typeof app>> | undefined
  try {
    a = await app({ figures: project })
    await page.setViewportSize({ width: 1400, height: 900 })
    await page.goto(a.baseURL)
    // single script: the welcome state's primary button is "Open" (= open and run, claimed once); the card then appears by itself
    await expect(page.locator('[data-welcome-primary="open"]')).toBeVisible({ timeout: 30_000 })
    await expect(card(page)).toHaveCount(0)
    await page.locator('[data-welcome-primary="open"]').click()
    await expect(card(page)).toHaveAttribute('data-prep-state', 'failed', { timeout: 60_000 })
    await expect(card(page).locator('[data-prep-line]')).toHaveText('fig8_broken could not be generated')
    await expect(card(page).locator('[data-prep-script-error-reason]')).toHaveText('Line 6 refers to a name that has not been defined.')
    await expect(primary(page)).toHaveText('Copy fix instructions')
    await expect(card(page).locator('[data-prep-error]')).toHaveCount(0)
    const details = await openDetails(page)
    await expect(details.locator('[data-prep-error]')).toContainText("NameError: name 'x' is not defined")

    await primary(page).click()
    await expect(card(page).locator('[data-prep-fix-copied]')).toBeVisible()
    await expect(primary(page)).toHaveText('Run again')
    const clip = await page.evaluate(() => navigator.clipboard.readText())
    expect(clip).toContain('Script: fig8_broken.py')
    expect(clip).toContain('Location: line 6')
    expect(clip).toContain('6 | ax.plot(x, y)')
    expect(clip).not.toMatch(/[\u4e00-\u9fff]/)
  } finally {
    await a?.stop().catch(() => undefined)
    rmSync(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  }
})
