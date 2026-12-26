import { mkdirSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { Locator } from '@playwright/test'
import { expect, test } from './fixtures'

// 这一组钉的是**旧**的同步试运行路径（T09 起它只在本地开关关闭时走；默认的准备面板路径见
// `preparation-card.spec.ts`）。开关是本机 localStorage 偏好，在页面脚本之前写好
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tavotto.preparationPanel', 'off'))
})

/**
 * 脚本里的 `input()` 在界面上作答（ADR 0099）——真后端、真 worker、真浏览器。
 *
 * 链路：脚本打印编号清单再 `input()` → 弹框里看得到清单与提示 → 填「1,2」→ 图按选择画出来
 * （图名由答案决定：`sel_1_2`）→ 重跑不弹框、自动用「1,2」并给轻提示 → 在「记住的输入」里改成「2」
 * → 重跑后图变了（`sel_2`）。判据的主语是脚本真正产出的图（素材库里 runtime 卡的身份），不是我们的记账。
 */

function writeProject(dir: string): void {
  mkdirSync(dir, { recursive: true })
  writeFileSync(
    path.join(dir, 'pick.py'),
    [
      'import matplotlib',
      'matplotlib.use("Agg")',
      'import matplotlib.pyplot as plt',
      '',
      'print("1. a")',
      'print("2. b")',
      'choice = input("choose: ")',
      'picked = [int(x) for x in choice.split(",")]',
      'fig, ax = plt.subplots()',
      'for n in picked:',
      '    ax.plot([0, 1], [0, n], label=f"series {n}")',
      'ax.legend()',
      'fig.savefig("sel_" + "_".join(str(n) for n in picked) + ".png")',
      '',
    ].join('\n'),
    'utf-8',
  )
  writeFileSync(
    path.join(dir, 'tavotto_registry.json'),
    JSON.stringify({ version: 1, scripts: {} }),
    'utf-8',
  )
}

test('input()：弹框作答 → 记住 → 重跑自动回填 → 改答案 → 图变了', async ({ app, page }) => {
  const dir = path.join(os.tmpdir(), `tavotto-e2e-input-${Date.now()}`)
  writeProject(dir)
  const a = await app({ figures: dir })
  await page.goto(a.baseURL)

  await expect(page.getByText('pick.py').first()).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: '运行 pick.py 并发现图' }).click()

  // 1) 弹框：编号清单 + 提示
  const dialog = page.locator('[data-dialog="script-input"]')
  await expect(dialog).toBeVisible({ timeout: 120_000 })
  await expect(dialog.locator('[data-script-input-output]')).toContainText('1. a')
  await expect(dialog.locator('[data-script-input-output]')).toContainText('2. b')
  await expect(dialog.locator('[data-script-input-prompt]')).toHaveText('choose: ')

  // 2) 填「1,2」→ 图按选择画出来
  await dialog.locator('[data-script-input-answer]').fill('1,2')
  await dialog.locator('[data-script-input-submit]').click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByText('已发现 1 张图')).toBeVisible({ timeout: 120_000 })
  await expect(page.locator('[data-card="runtime:pick.py#sel_1_2"]')).toBeVisible({
    timeout: 30_000,
  })

  // 3) 重跑：不弹框，自动用「1,2」，给一条轻提示
  await page.getByRole('button', { name: '重新运行 pick.py' }).click()
  const notice = page.locator('[data-script-input-autofilled]')
  await expect(notice).toContainText('1,2', { timeout: 120_000 })
  await expect(page.getByText('已发现 1 张图')).toBeVisible({ timeout: 120_000 })
  await expect(dialog).toHaveCount(0)

  // 4) 在「记住的输入」里改成「2」→ 重跑后图变了
  await page.locator('[data-script-answers="pick.py"]').click()
  const manager = page.locator('[data-dialog="script-answers"]')
  await expect(manager).toBeVisible()
  await expect(manager).toContainText('choose: ')
  const answer = manager.getByRole('textbox', { name: '你的回答' })
  await expect(answer).toHaveValue('1,2')
  await answer.fill('2')
  // 脚部唯一的主动作（行内不再各挂一颗）：认稳定锚点，不认文案（它带改动计数）
  await manager.locator('[data-script-answers-save]').click()
  await expect(page.locator('[data-card="runtime:pick.py#sel_2"]')).toBeVisible({
    timeout: 120_000,
  })
  await expect(dialog).toHaveCount(0)

  // 5) 重开项目后这一行空闲：「运行」「记住的输入」「⋯」各占各的位置，点「记住的输入」打开的是答案管理、不是菜单
  writeFileSync(path.join(dir, 'other.py'), 'import matplotlib.pyplot as plt\nplt.figure().savefig("other.png")\n', 'utf-8')
  await page.reload()
  const row = page.locator('[data-script-row="pick.py"]')
  const answers = row.locator('[data-script-answers="pick.py"]')
  await expect(answers).toBeVisible({ timeout: 30_000 })
  await row.hover()
  const run = row.locator('[data-script-run="pick.py"]')
  await expect(run).toHaveText('运行')
  const box = async (l: Locator) => {
    const b = await l.boundingBox()
    if (!b) throw new Error('按钮不在画面上')
    return b
  }
  const more = row.locator('[data-row-menu-trigger]')
  const [runBox, answersBox, moreBox] = [await box(run), await box(answers), await box(more)]
  expect(runBox.x + runBox.width).toBeLessThanOrEqual(answersBox.x)
  expect(answersBox.x + answersBox.width).toBeLessThanOrEqual(moreBox.x)
  // ⋯ 的右缘与没有「记住的输入」的行对齐
  const otherRow = page.locator('[data-script-row="other.py"]')
  await otherRow.hover()
  const otherMore = await box(otherRow.locator('[data-row-menu-trigger]'))
  expect(Math.abs(otherMore.x + otherMore.width - (moreBox.x + moreBox.width))).toBeLessThan(0.5)
  await row.hover()
  if (process.env.SHOT_OUT) await page.screenshot({ path: path.join(process.env.SHOT_OUT, 'answers.png') })
  await answers.click()
  await expect(manager).toBeVisible()
  await expect(page.locator('[role="menu"]')).toHaveCount(0)
})
