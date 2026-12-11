import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test } from './fixtures'
import { card, primary } from './prepCard'

/**
 * 报错卡「重新运行」点一次就够（体验报告 v3.1 / ADR 0124 同一语义）——真后端、真 worker、真浏览器。
 *
 * 用户改好脚本回到报错卡：以前要「重新运行」→（卡变 rejected）「重新检查」→（ready）「打开并运行」连点三次，
 * 现在点一次「重新运行」就自动重新检查并按 ▷ 同一条路径认领运行意图。判据的主语是脚本自己写在项目**之外**的运行日志
 * （每次执行一行 start）：执行了几次，而不是界面上的提示。
 *
 *   1. 出错 → 改好脚本 → 点一次「重新运行」→ 出图，执行恰好 1 次（共 2 次：出错那次 + 这一次）；
 *   2. 改完后脚本又多了一个没装的库 → 点一次「重新运行」→ 停在「要装组件」那张卡上，没有代点、没有执行。
 */

const starts = (log: string) =>
  existsSync(log)
    ? readFileSync(log, 'utf-8')
        .split('\n')
        .filter((l) => l.includes('start')).length
    : 0

function script(log: string, body: string[]): string {
  return [
    'import matplotlib',
    'matplotlib.use("Agg")',
    'import matplotlib.pyplot as plt',
    ...body.filter((l) => l.startsWith('import ')),
    `with open(${JSON.stringify(log)}, "a", encoding="utf-8") as f:`,
    '    f.write("start\\n")',
    'fig, ax = plt.subplots()',
    ...body.filter((l) => !l.startsWith('import ')),
    'fig.savefig("fig8.pdf")',
    '',
  ].join('\n')
}

async function failFirst(page: import('@playwright/test').Page, baseURL: string) {
  await page.setViewportSize({ width: 1400, height: 900 })
  await page.goto(baseURL)
  await expect(page.locator('[data-welcome-primary="open"]')).toBeVisible({ timeout: 30_000 })
  await page.locator('[data-welcome-primary="open"]').click()
  await expect(card(page)).toHaveAttribute('data-prep-state', 'failed', { timeout: 60_000 })
  // 失败卡：先「复制修复说明」，之后主按钮换成「重新运行」
  await primary(page).click()
  await expect(primary(page)).toHaveAttribute('data-prep-primary', 'run')
}

test('出错 → 改好脚本 → 点一次「重新运行」→ 出图，执行恰好一次', async ({ app, page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-rerun-once-'))
  const project = path.join(root, 'proj')
  const log = path.join(root, 'runs.log')
  mkdirSync(project, { recursive: true })
  const file = path.join(project, 'fig8_broken.py')
  writeFileSync(file, script(log, ['ax.plot(x, y)']), 'utf-8')
  let a: Awaited<ReturnType<typeof app>> | undefined
  try {
    a = await app({ figures: project })
    await failFirst(page, a.baseURL)
    expect(starts(log)).toBe(1)
    // 用户在编辑器里改好脚本
    writeFileSync(file, script(log, ['ax.plot([0, 1, 2], [0, 1, 4])']), 'utf-8')
    await primary(page).click() // 只点这一次
    // 一张图 = 恰好一个图内 SVG（不取第一个匹配）
    await expect(page.locator('[data-element-svg] svg')).toHaveCount(1, { timeout: 120_000 })
    await expect(card(page)).toHaveCount(0)
    await page.waitForTimeout(1500)
    expect(starts(log), '出错那次 + 点一次之后的这一次，不多不少').toBe(2)
  } finally {
    await a?.stop().catch(() => undefined)
    rmSync(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  }
})

test('出错 → 改后脚本又需要一个没装的库 → 点一次「重新运行」→ 停在「要装组件」卡上，不代点、不执行', async ({ app, page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-rerun-stop-'))
  const project = path.join(root, 'proj')
  const log = path.join(root, 'runs.log')
  mkdirSync(project, { recursive: true })
  const file = path.join(project, 'fig8_broken.py')
  writeFileSync(file, script(log, ['ax.plot(x, y)']), 'utf-8')
  let a: Awaited<ReturnType<typeof app>> | undefined
  try {
    a = await app({ figures: project })
    await failFirst(page, a.baseURL)
    expect(starts(log)).toBe(1)
    // 改好了名字，但新加了一个这台电脑上没有的库（python-docx 的导入名 docx）
    writeFileSync(file, script(log, ['import docx', 'ax.plot([0, 1, 2], [0, 1, 4])']), 'utf-8')
    await primary(page).click()
    await expect(card(page)).toHaveAttribute('data-prep-state', 'deps', { timeout: 60_000 })
    await expect(card(page).locator('[data-prep-line]')).toContainText('docx')
    await page.waitForTimeout(1500)
    expect(starts(log), '没有代点、没有执行').toBe(1)
  } finally {
    await a?.stop().catch(() => undefined)
    rmSync(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  }
})
