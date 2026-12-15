import { expect, test } from './fixtures'

// 官网「在 Tavotto 中激活」链接（ADR 0242）。浏览器里没有壳，用 `tavotto:activate-link` 这条 DOM 接缝模拟「链接到达」——
// 它与壳的提醒事件走同一个 `receiveActivateCode`、同一道校验。真实 URL scheme 的注册与点击在桌面真机上验（登记表 desktop_manual）。
// 要证明的是产品行为：Pro 页自己打开、码已经在格子里、焦点在「激活」上、填满也不联网，点了「激活」才发请求。
const CODE = 'TVK-ABCD-EFGH-JKMN'

test(
  '激活链接到达：打开 Pro 页、激活码已填好、焦点在「激活」上，点「激活」才联网；非法码与已激活都不预填',
  { tag: ['@feature:license.activate-link'] },
  async ({ app, page }) => {
    const a = await app()
    let activations = 0
    const activeStatus = {
      enabled: true, licensed: true, state: 'active', features: ['hosted-ai'],
      exp: Math.floor(Date.now() / 1000) + 200 * 86_400, email_hint: 'a***@example.com', needs_refresh: false,
    }
    await page.route(/\/api\/license\/activate/, async (route) => {
      activations += 1
      await route.fulfill({ json: activeStatus })
    })
    // 激活之后任何重读授权状态的请求都回「已激活」（真引擎没有激活服务端，会回「未激活」）
    await page.route(/\/api\/license\/status/, (route) =>
      activations > 0 ? route.fulfill({ json: activeStatus }) : route.fallback(),
    )
    await page.goto(a.baseURL)
    await expect(page.locator('[data-rail="pro"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-pro-page]')).toHaveCount(0)

    const arrive = (code: string) =>
      page.evaluate((c) => window.dispatchEvent(new CustomEvent('tavotto:activate-link', { detail: { code: c } })), code)

    // 非法码：什么都不发生
    await arrive('TVK-ABCD-EFGH')
    await page.waitForTimeout(400)
    await expect(page.locator('[data-pro-page]')).toHaveCount(0)

    // 合法码：Pro 页打开，格子里是这串码
    await arrive(CODE)
    await expect(page.locator('[data-pro-page]')).toBeVisible()
    const input = page.locator('[data-license-input]')
    await expect(input).toHaveValue('ABCDEFGHJKMN')
    // 焦点在「激活」上，且整颗按钮在视口里、点得到
    const activate = page.locator('[data-license-action="activate"]')
    await expect(activate).toBeFocused({ timeout: 5_000 })
    const box = (await activate.boundingBox())!
    const vp = page.viewportSize()!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(vp.width)
    // 填满之后过了自动提交的等待，也没有联网
    await page.waitForTimeout(900)
    expect(activations).toBe(0)

    // 用户点「激活」才联网，成功后变成已激活
    await activate.click()
    await expect(page.locator('[data-pro-page]')).toHaveAttribute('data-pro-state', 'active', { timeout: 10_000 })
    expect(activations).toBe(1)

    // 已激活再来一条链接：不覆盖、不再出现输入格子
    await arrive('TVK-0000-1111-2222')
    await page.waitForTimeout(500)
    await expect(page.locator('[data-license-input]')).toHaveCount(0)
    expect(activations).toBe(1)
  },
)
