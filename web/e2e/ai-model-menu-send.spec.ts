import { expect, test, waitForFigureEdit } from './fixtures'

// 输入框下的模型菜单（#2900）与「开关一次菜单之后单击发送就发出」（#2899）。
// 真界面 + 真应用进程，只在 HTTP 边界上替换能力清单与 `/api/ai/run`（不起任何模型）。定位只用 data-*。
test('模型菜单：选中即收起、Esc 收起、焦点回输入框；开关菜单后单击发送一次就发出', async ({ app, page }) => {
  const a = await app()
  const runs: unknown[] = []
  await page.route('**/api/ai/capabilities*', async (route) => {
    const real = await (await route.fetch()).json()
    const agent = {
      ...(real.agents?.[0] ?? {}), id: 'codex', display_name: 'Codex', icon_key: 'codex', state: 'ready',
      installed: true, enabled: true, usable: true, models: ['gpt-a', 'gpt-b'], default_model: 'gpt-a',
      efforts: ['low', 'medium'], default_effort: 'medium',
    }
    const connection = {
      id: 'chatgpt', vendor: 'chatgpt', label: 'ChatGPT', logo: 'chatgpt', state: 'ready', route: 'cli:codex',
      models: ['gpt-a', 'gpt-b'], default_model: 'gpt-a', efforts: ['low', 'medium'], default_effort: 'medium',
    }
    await route.fulfill({ json: { ...real, agents: [agent], connections: [connection], change_plan_enabled: false } })
  })
  await page.route('**/api/ai/run*', async (route) => {
    runs.push(route.request().postDataJSON())
    await route.fulfill({ json: { session: 'menu-demo', script: 'fig1_kinetics.py' } })
  })
  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  await page.locator('[data-inspector-tab="assistant"]').click()
  await expect(page.locator('[data-ai-input]')).toBeEnabled({ timeout: 30_000 })

  const pill = page.locator('[data-ai-pill="model"]')
  const menu = page.locator('[data-popover]')
  const input = page.locator('[data-ai-input]')

  // 选中一个型号：菜单收起，焦点回到输入框
  await pill.click()
  await expect(menu).toBeVisible()
  await menu.locator('[data-ai-model-item="gpt-b"]').click()
  await expect(menu).toHaveCount(0)
  await expect(input).toBeFocused()

  // Esc 收起，焦点回到输入框
  await pill.click()
  await expect(menu).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  await expect(input).toBeFocused()

  // 开一次菜单、点空白处关掉，再输入、单击发送：一次点击就发出
  await pill.click()
  await expect(menu).toBeVisible()
  await page.locator('[data-ai-context]').click({ position: { x: 4, y: 4 }, force: true })
  await expect(menu).toHaveCount(0)
  await input.click()
  await input.fill('把线条加粗一点')
  await page.locator('[data-ai-send="send"]').click()
  await expect.poll(() => runs.length, { timeout: 10_000 }).toBe(1)
})
