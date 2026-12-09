import { mkdirSync, mkdtempSync, readdirSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test, waitForFigureEdit } from './fixtures'
import { fakeCodexDir } from './fakeCodex'

/**
 * 助手里的「从数据出图」端到端（ADR 0236 第 3b 期；真浏览器 + 真后端 + **假模型**）。
 *
 * 没有单独的按钮：没选图时就在助手平时那个输入框里说，`@` 弹出项目里的数据文件。会话的模型由 `tests/support/e2e_data_chat_app.py`
 * 换成按规则回话的假件（`AppOptions.dataChatModel`），绝不真调模型；出画法、交接、数据页草稿、缩略图渲染、新建落盘全是真的。
 * 最后一段：选着新建出的图、只写出文件名（没用 `@`）时，去处说不清——界面上不多任何控件，发出后由假的去处判断（`ai_data_route.judge` 的假件）判成从数据出图，
 * 交接卡片后面一句「想改当前这张图？」。
 *
 * 只在源码形态下列出（`playwright.config.ts` 的 `SOURCE_ONLY`）。定位一律走 `data-*`。
 */
function dataProject(): string {
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-datachat-'))
  mkdirSync(path.join(root, 'data'))
  const rows = ['group,value_mV,cell']
  ;['ctrl', 'drugA', 'drugB'].forEach((g, gi) => {
    for (let k = 0; k < 8; k++) rows.push(`${g},${(-65 + gi * 4 + ((k * 7) % 5) * 0.6).toFixed(2)},c${k}`)
  })
  writeFileSync(path.join(root, 'data', 'patch_clamp.csv'), rows.join('\n') + '\n', 'utf8')
  const growth = ['day,od600,strain']
  for (const s of ['WT', 'KO']) for (let d = 0; d < 8; d++) growth.push(`${d},${(0.05 * 2 ** (d * (s === 'WT' ? 0.8 : 0.6))).toFixed(3)},${s}`)
  writeFileSync(path.join(root, 'data', 'growth.csv'), growth.join('\n') + '\n', 'utf8')
  return root
}

test(
  '从数据出图：没选图时在助手输入框里说 → @ 选数据文件 → 交接卡片 → 在数据页打开（表与列已选好）→ 新建出可编辑图',
  { tag: '@feature:assistant.figure-from-data' },
  async ({ app, page }) => {
    const figures = dataProject()
    // 假 `codex` 放进 PATH：改图助手算「已连上」，选着图时只写文件名才是「说不清」（没有改图用的 AI 时直接从数据出图，不问模型）。它从不被真调
    const a = await app({
      dataChatModel: true,
      dataFigure: true,
      figures,
      env: { PATH: `${fakeCodexDir()}${path.delimiter}${process.env.PATH ?? ''}`, TAVOTTO_EXPERIMENTAL_SIWC: '0' },
    })
    await page.goto(a.baseURL)
    await page.locator('[data-inspector-tab="assistant"]').click()

    // 没有单独的按钮；没选图时输入框可用
    const box = page.locator('[data-ai-input]')
    await expect(box).toBeEnabled({ timeout: 30_000 })
    await expect(page.locator('[data-ai-data-figure-open]')).toHaveCount(0)

    // @ 弹出数据文件，按已打的字筛；回车写进输入框（不是发送）
    await box.click()
    await page.keyboard.type('比较三组电压 @pa')
    const option = page.locator('[data-ai-data-mention-option="data/patch_clamp.csv"]')
    await expect(option).toBeInViewport()
    await expect(page.locator('[data-ai-data-mention-option]')).toHaveCount(1)
    await page.keyboard.press('Enter')
    await expect(box).toHaveValue('比较三组电压 @data/patch_clamp.csv ')
    await expect(page.locator('[data-ai-data-mention]')).toHaveCount(0)

    // 发送 → 对话流里出现交接卡片：表与列
    await page.keyboard.press('ControlOrMeta+Enter')
    await expect(box).toHaveValue('')
    const card = page.locator('[data-ai-transcript] [data-ai-data-chat-item="handoff"]')
    await expect(card).toContainText('data/patch_clamp.csv', { timeout: 30_000 })
    await expect(card).toContainText('value_mV')

    // 在数据页打开：草稿标签打开这张表，纵轴 / 分组已按交接选好
    const open = page.locator('[data-ai-data-chat-open]')
    await expect(open).toBeInViewport()
    await open.click()
    await expect(page.locator('[data-data-role="y"]')).toContainText('value_mV', { timeout: 30_000 })
    await expect(page.locator('[data-data-role="group"]')).toContainText('group')

    // 新建：缩略图画好后按钮可点，点了进编辑器，脚本真的落盘
    const create = page.locator('[data-candidate-create]')
    await expect(create).toBeEnabled({ timeout: 90_000 })
    await create.click()
    await waitForFigureEdit(page)
    const made = readdirSync(path.join(figures, 'tavotto_figures'), { recursive: true }).map(String).filter((f) => f.endsWith('.py'))
    expect(made.length).toBeGreaterThan(0)

    // 选着这张新图时只写出文件名（没用 @）：去处说不清，界面上没有任何去处控件；发出后由（假）模型判成从数据出图 → 第二张交接卡片，
    // 后面一句很淡的「想改当前这张图？」（只在 AI 替用户定了去处时出现）
    await page.locator('[data-inspector-tab="assistant"]').click()
    await box.click()
    await page.keyboard.type('再看看 growth.csv 的趋势')
    await expect(page.locator('[data-ai-route]')).toHaveCount(0)
    await page.keyboard.press('ControlOrMeta+Enter')
    await expect(box).toHaveValue('', { timeout: 30_000 })
    await expect(page.locator('[data-ai-transcript] [data-ai-data-chat-item="handoff"]').last()).toContainText('data/growth.csv', { timeout: 30_000 })
    await expect(page.locator('[data-ai-reroute="edit"]')).toBeVisible()
  },
)
