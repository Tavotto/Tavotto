import { readFileSync } from 'node:fs'
import path from 'node:path'
import { expect, test } from './fixtures'

// 文案从 locale JSON 读（与看门狗构建时嵌入的是同一份），定位一律走 data-*（web/AGENTS.md）
const LOAD_FAILED: string = JSON.parse(
  readFileSync(path.join(import.meta.dirname, '..', 'src', 'i18n', 'locales', 'zh-CN', 'workspace.json'), 'utf-8'),
).boot.loadFailed

const appMain = /\/assets\/appMain-[^/]+\.js(\?.*)?$/
const entryCSS = /\/assets\/index-[^/]+\.css(\?.*)?$/

/**
 * 开机看门狗（index.html 内联脚本）：应用入口依赖的某个 JS 分块加载失败时，不再整窗白屏。
 * Windows 安装包冒烟里实测过：重载后一个分块被网络层拒掉（net::ERR_NO_BUFFER_SPACE），模块图停住，
 * #root 永远是空的；真实用户的 WebView2 走同一条路（新用户打开应用后什么都看不见）。
 *
 * 这里用真实构建、真实后端，把应用入口分块的请求掐掉来复现「分块没到」：
 * 第一次失败静默重载一次 → 仍失败就显示一句话 +「重新加载」→ 故障解除后点一下就能进应用。
 * 计时那条路（入口自己都没到）由 src/lib/bootWatchdog.test.ts 用假时钟覆盖。
 */
test('开机时应用分块加载失败：静默重载一次，仍失败给出「重新加载」，恢复后一点就进', async ({ app, page }) => {
  const a = await app({ noProject: true })
  let blocked = 0
  await page.route(appMain, (route) => {
    blocked += 1
    return route.abort('failed')
  })

  await page.goto(a.baseURL)

  const failure = page.locator('[data-boot-failure="load"]')
  await expect(failure).toBeVisible()
  await expect(failure).toContainText(LOAD_FAILED)
  // 先自动重载过一次（同一个分块被请求了两次），才停在提示上；不会无限重载
  expect(blocked).toBe(2)
  await page.waitForTimeout(1500)
  expect(blocked).toBe(2)

  await page.unroute(appMain)
  await failure.locator('[data-boot-reload]').click()
  // 进了应用：项目选择器（新手版主页）挂出来，失败卡不在了
  await expect(page.locator('main[data-home-variant]')).toBeVisible()
  await expect(page.locator('[data-boot-failure]')).toHaveCount(0)

  // 成功挂载后计次清零：之后再出一次故障，仍先静默重载一次，而不是直接停在提示上
  expect(await page.evaluate(() => sessionStorage.getItem('tavotto.bootRetry'))).toBeNull()
})

test('首次开窗缺失全局样式时，重载一次后用原登录凭证进入可操作的项目', async ({ app, page }) => {
  const a = await app({ auth: true })
  let requests = 0
  let exchanges = 0
  page.on('request', (r) => {
    if (new URL(r.url()).pathname === '/api/session/bootstrap') exchanges++
  })
  await page.route(entryCSS, (route) => (++requests === 1 ? route.abort('failed') : route.continue()))
  await page.goto(a.loginURL!, { waitUntil: 'commit' })

  await expect(page.locator('[data-rail="settings"]')).toBeVisible()
  expect(requests).toBe(2)
  expect(exchanges).toBe(1)
  expect(await page.evaluate(() => sessionStorage.getItem('tavotto.bootRetry'))).toBeNull()
  await page.locator('[data-rail="settings"]').click()
  await page.locator('[data-settings-shell] [data-section="about"]').click()
  await expect(page.locator('[data-about-credits]')).toBeVisible()
})

test('连续缺失全局样式时停在可操作的重载提示，不启动应用或消耗登录凭证', async ({ app, page }) => {
  const a = await app({ noProject: true, auth: true })
  let blocked = 0
  let entries = 0
  page.on('request', (r) => {
    if (appMain.test(r.url())) entries++
  })
  await page.route(entryCSS, (route) => {
    blocked++
    return route.abort('failed')
  })
  await page.goto(a.loginURL!, { waitUntil: 'commit' })
  const failure = page.locator('[data-boot-failure="load"]')
  await expect(failure).toBeVisible()
  await expect(failure).toContainText(LOAD_FAILED)
  expect(blocked).toBe(2)
  expect(entries).toBe(0)

  await page.unroute(entryCSS)
  await failure.locator('[data-boot-reload]').click()
  await expect(page.locator('main[data-home-variant]')).toBeVisible()
  expect(entries).toBe(1)
  expect(await page.evaluate(() => sessionStorage.getItem('tavotto.bootRetry'))).toBeNull()
})

test('空样式表和应用分块相继失败时共用一次恢复机会', async ({ app, page }) => {
  const a = await app({ noProject: true })
  let styles = 0
  let entries = 0
  await page.route(entryCSS, (route) => {
    styles++
    return styles === 1 ? route.fulfill({ contentType: 'text/css', body: '' }) : route.continue()
  })
  await page.route(appMain, (route) => {
    entries++
    return route.abort('failed')
  })
  await page.goto(a.baseURL, { waitUntil: 'commit' })

  const failure = page.locator('[data-boot-failure="load"]')
  await expect(failure).toBeVisible()
  expect([styles, entries]).toEqual([2, 1])
  await page.unroute(appMain)
  await failure.locator('[data-boot-reload]').click()
  await expect(page.locator('main[data-home-variant]')).toBeVisible()
  expect(await page.evaluate(() => sessionStorage.getItem('tavotto.bootRetry'))).toBeNull()
})
