import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { expect, showAllProjects, test } from './fixtures'

// 文案从 locale JSON 读（与看门狗构建时嵌入的是同一份），定位一律走 data-*（web/AGENTS.md）
const workspace = JSON.parse(
  readFileSync(path.join(import.meta.dirname, '..', 'src', 'i18n', 'locales', 'zh-CN', 'workspace.json'), 'utf-8'),
)
const LOAD_FAILED: string = workspace.boot.loadFailed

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
  // 「重载了几次」直接数主框架的文档请求：同一次加载里分块会被请求几次由浏览器决定（新版 Chromium
  // 不缓存失败的模块请求，modulepreload 失败后 import() 会再取一次），拿它当加载次数会数错
  let loads = 0
  page.on('request', (r) => {
    if (r.isNavigationRequest() && r.frame() === page.mainFrame()) loads += 1
  })

  await page.goto(a.baseURL)

  const failure = page.locator('[data-boot-failure="load"]')
  await expect(failure).toBeVisible()
  await expect(failure).toContainText(LOAD_FAILED)
  // 先自动重载过一次（首次打开 + 重载 = 两次文档请求），才停在提示上；不会无限重载
  expect(loads).toBe(2)
  expect(blocked).toBeGreaterThanOrEqual(2)
  await page.waitForTimeout(1500)
  expect(loads).toBe(2)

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

test('登录请求的连接断开一次：用同一枚凭据再试后进入应用，不需要重新加载', async ({ app, page }) => {
  const a = await app({ noProject: true, auth: true })
  const sent: string[] = []
  let loads = 0
  page.on('request', (r) => {
    if (r.isNavigationRequest() && r.frame() === page.mainFrame()) loads += 1
  })
  await page.route((u) => u.pathname === '/api/session/bootstrap', (route) => {
    sent.push(route.request().postDataJSON().nonce)
    return sent.length === 1 ? route.abort('failed') : route.continue()
  })
  await page.goto(a.loginURL!, { waitUntil: 'commit' })
  await expect(page.locator('main[data-home-variant]')).toBeVisible()
  expect(sent).toHaveLength(2)
  expect(new Set(sent).size).toBe(1)
  expect(loads).toBe(1)
  expect(new URL(page.url()).hash).toBe('')
})

test('桌面窗口里登录请求一直送不到：恢复后点「重新加载」就能进入应用，凭据不丢', async ({ app, page }) => {
  const a = await app({ noProject: true, auth: true })
  // 只为走桌面壳那一支失败页（带「重新加载」）；壳命令一律拒绝，页面按老版本的壳回退
  await page.addInitScript(() => {
    Object.assign(window, {
      __TAURI_INTERNALS__: {
        invoke: () => Promise.reject(new Error('unsupported')),
        transformCallback: () => 0,
        metadata: { currentWindow: { label: 'main' }, currentWebview: { label: 'main' } },
      },
    })
  })
  let sent = 0
  await page.route((u) => u.pathname === '/api/session/bootstrap', (route) => {
    sent += 1
    return route.abort('failed')
  })
  await page.goto(a.loginURL!, { waitUntil: 'commit' })
  const reload = page.locator('[data-boot-failure] [data-boot-reload]')
  await expect(reload).toBeVisible({ timeout: 15_000 })
  expect(sent).toBe(4)
  expect(new URL(page.url()).hash).toBe('')
  await page.unrouteAll()
  await reload.click()
  await expect(page.locator('main[data-home-variant]')).toBeVisible()
  expect(new URL(page.url()).hash).toBe('')
})

test('空样式表和应用分块相继失败时共用一次恢复机会', async ({ app, page }) => {
  const a = await app({ noProject: true })
  let styles = 0
  let entries = 0
  // 同第一条：重载次数数主框架文档请求，分块在一次加载里被请求几次由浏览器决定
  let loads = 0
  page.on('request', (r) => {
    if (r.isNavigationRequest() && r.frame() === page.mainFrame()) loads += 1
  })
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
  // 样式那次已用掉恢复机会：分块再失败就停在提示上（两次文档请求），不再重载
  expect([loads, styles]).toEqual([2, 2])
  expect(entries).toBeGreaterThanOrEqual(1)
  await page.waitForTimeout(1500)
  expect(loads).toBe(2)
  await page.unroute(appMain)
  await failure.locator('[data-boot-reload]').click()
  await expect(page.locator('main[data-home-variant]')).toBeVisible()
  expect(await page.evaluate(() => sessionStorage.getItem('tavotto.bootRetry'))).toBeNull()
})

// 仅让每个 GET 的第一次读取悬挂。持有到正确上屏之后，避免放行旧请求制造假成功。
test('首开交接图时两份素材清单和排版恢复同时无回应，有限重试后打开指定图', async ({ app, page }) => {
  const a = await app({ auth: true })
  const url = new URL(a.loginURL!)
  url.searchParams.set('open', 'Fig1_kinetics')
  const reads = new Map(['/api/panels', '/api/runtime/assets', '/api/layout-session'].map((path) => [path, 0]))
  let release!: () => void
  const gate = new Promise<void>((resolve) => { release = resolve })
  let exchanges = 0
  let navigations = 0
  page.on('request', (r) => {
    if (new URL(r.url()).pathname === '/api/session/bootstrap') exchanges++
    if (r.isNavigationRequest() && r.resourceType() === 'document') navigations++
  })
  await page.route((url) => reads.has(url.pathname), async (route) => {
    const request = route.request()
    if (request.method() === 'GET') {
      const path = new URL(request.url()).pathname
      const count = reads.get(path)! + 1
      reads.set(path, count)
      if (count === 1) await gate
    }
    await route.continue().catch(() => {}) // 已被取消的旧请求
  })
  try {
    await page.goto(url.toString(), { waitUntil: 'commit' })
    await expect(page.locator('[data-authority="ready"]')).toHaveCount(1, { timeout: 24_000 })
    await expect(page.locator('[data-element-svg] [id="axes_0.title"] use')).toHaveCount(17)
    for (const i of [0, 1]) {
      await expect(page.locator(`[data-element-svg] [id="axes_0.lines_${i}"] > path`)).toHaveCount(1)
    }
    for (const [path, count] of reads) {
      expect(count, path).toBeGreaterThanOrEqual(2)
      // SSE 首次连上时还可独立重扫磁盘一次。
      expect(count, path).toBeLessThanOrEqual(path === '/api/panels' ? 3 : 2)
    }
    expect(exchanges).toBe(1)
    expect(navigations).toBe(1)
  } finally {
    release()
    await page.unrouteAll({ behavior: 'wait' })
  }
})

test('首开交接图时运行时清单持续失败，保留明确的重试入口，不能先打开同名文件', async ({ app, page }) => {
  const a = await app({ auth: true })
  const url = new URL(a.loginURL!)
  url.searchParams.set('open', 'Fig1_kinetics')
  let reads = 0
  let renders = 0
  let exchanges = 0
  let allow = false
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname
    if (path === '/api/engine/render') renders++
    if (path === '/api/session/bootstrap') exchanges++
  })
  await page.route((u) => u.pathname === '/api/runtime/assets', async (route) => {
    reads++
    if (allow) return route.continue()
    await route.fulfill({ status: 503, json: { error: 'test unavailable' } })
  })
  await page.goto(url.toString(), { waitUntil: 'commit' })
  const error = page.locator('[data-toast-layout][data-toast-tone="error"]').filter({ hasText: workspace.assets.loadFailed })
  await expect(error).toBeVisible()
  const retry = error.locator('[data-toast-action]')
  await expect(retry).toHaveText(workspace.prep.btn.retry)
  expect(reads).toBe(2)
  expect(renders).toBe(0)
  await expect(page.locator('[data-authority="ready"]')).toHaveCount(0)
  allow = true
  await retry.click()
  await expect(page.locator('[data-authority="ready"]')).toHaveCount(1)
  await expect(page.locator('[data-element-svg] [id="axes_0.title"] use')).toHaveCount(17)
  expect(reads).toBe(3)
  expect(exchanges).toBe(1)
})

for (const failed of [true, false]) {
  const result = failed ? '失败，提示原因且不打开晚到的同名旧文件' : '成功，只执行一次并打开本次的图'
  test(`未缓存的交接图由用户点击运行后${result}`, async ({ app, page }) => {
    const a = await app({ auth: true })
    const url = new URL(a.loginURL!)
    url.searchParams.set('open', 'Fig1_kinetics')
    // fixtures.ts 给本例创建的独立副本。登记仍在，初始没有原件或已缓存的图。
    expect(a.figures).toBe(path.join(path.dirname(a.home), 'figures'))
    const pdf = path.join(a.figures, 'Fig1_kinetics.pdf')
    const held = pdf + '.hold'
    renameSync(pdf, held)
    if (failed) {
      writeFileSync(path.join(a.figures, 'fig1_kinetics.py'), [
        'def main():',
        '    raise RuntimeError("handoff probe stopped")',
        'if __name__ == "__main__":',
        '    main()',
        '',
      ].join('\n'))
    }
    let runs = 0
    let renders = 0
    page.on('request', (r) => {
      const path = new URL(r.url()).pathname
      if (path === '/api/registry/probe') runs++
      if (path === '/api/engine/render') renders++
    })
    if (failed) {
      // 让旧 PDF 正好在失败响应返回给页面之前出现。保留真实的脚本错误和状态码。
      await page.route((u) => u.pathname === '/api/registry/probe', async (route) => {
        const response = await route.fetch()
        renameSync(held, pdf)
        await route.fulfill({ response })
      })
    }
    await page.goto(url.toString(), { waitUntil: 'commit' })
    const run = page.locator('[data-toast-layout]').filter({ hasText: 'Fig1_kinetics' }).locator('[data-toast-action]')
    await expect(run).toHaveText(workspace.prep.btn.run)
    expect(runs).toBe(0)
    await run.click()
    if (failed) {
      const note = page.locator('[data-script-row="fig1_kinetics.py"] [data-script-note]')
      await expect(note).toContainText('handoff probe stopped', { timeout: 30_000 })
      await expect(note).toBeVisible()
      expect(renders).toBe(0)
      await expect(page.locator('[data-authority="ready"]')).toHaveCount(0)
    } else {
      await expect(page.locator('[data-authority="ready"]')).toHaveCount(1, { timeout: 30_000 })
      await expect(page.locator('[data-element-svg] [id="axes_0.title"] use')).toHaveCount(17)
      for (const i of [0, 1]) {
        await expect(page.locator(`[data-element-svg] [id="axes_0.lines_${i}"] > path`)).toHaveCount(1)
      }
    }
    expect(runs).toBe(1)
  })
}

for (const mode of ['transient', 'sustained'] as const) {
  test(`认证后读取项目无回应（${mode}）：有界恢复，凭证只用一次`, async ({ app, page }) => {
    test.setTimeout(60_000)
    const a = await app({ auth: true })
    let probes = 0
    let exchanges = 0
    let navigations = 0
    page.on('request', (r) => {
      if (new URL(r.url()).pathname === '/api/session/bootstrap') exchanges++
      if (r.isNavigationRequest() && r.resourceType() === 'document') navigations++
    })
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    await page.route((url) => url.pathname === '/api/project', async (route) => {
      probes++
      if (probes <= (mode === 'transient' ? 1 : 2)) await gate
      await route.continue().catch(() => {}) // 超时的请求已由浏览器取消
    })
    try {
      await page.goto(a.loginURL!, { waitUntil: 'commit' })
      await expect(page.locator('[data-project-check="waiting"]')).toBeVisible()
      const retry = page.locator('[data-project-check-retry]')
      if (mode === 'sustained') {
        await expect(retry).toBeVisible({ timeout: 22_000 })
        expect(probes).toBe(2)
        await expect(page.locator('[data-project-check-picker]')).toBeEnabled()
        await retry.click()
      }
      await expect(page.locator('[data-rail="settings"]')).toBeVisible({ timeout: 15_000 })
      release()
      await page.locator('[data-rail="settings"]').click()
      await page.locator('[data-settings-shell] [data-section="about"]').click()
      await expect(page.locator('[data-about-credits]')).toBeVisible()
      expect(probes).toBe(mode === 'transient' ? 2 : 3)
      expect(exchanges).toBe(1)
      expect(navigations).toBe(1)
      await expect(retry).toHaveCount(0)
    } finally {
      release()
    }
  })
}

for (const path of ['/api/projects/recent', '/api/projects']) {
  test(`没有当前项目：${path} 一直无回应也能操作主页`, async ({ app, page }) => {
    const a = await app({ auth: true, noProject: true })
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    let held = false
    await page.route((url) => url.pathname === path, async (route) => {
      held = true
      await gate
      await route.continue().catch(() => {})
    })
    try {
      await page.goto(a.loginURL!, { waitUntil: 'commit' })
      await expect.poll(() => held).toBe(true)
      await expect(page.locator('main[data-home-variant]')).toBeVisible({ timeout: 3000 })
      await showAllProjects(page)
      await page.locator('[data-home-back]').click()
      await expect(page.locator('main[data-home-variant]')).toBeVisible()
    } finally {
      release()
    }
  })
}

test('随包的项目翻译分块迟迟未到：能先操作，分块到达后原地补齐', async ({ app, page }) => {
  const a = await app({ auth: true, noProject: true })
  await page.addInitScript(() => localStorage.setItem('tavotto.locale', 'ja-JP'))
  const otherWays = (language: string) => JSON.parse(
    readFileSync(path.join(import.meta.dirname, '..', 'src', 'i18n', 'locales', language, 'project.json'), 'utf-8'),
  ).home.otherWays as string
  let requests = 0
  let exchanges = 0
  page.on('request', (r) => {
    if (new URL(r.url()).pathname === '/api/session/bootstrap') exchanges++
  })
  let release!: () => void
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route(/\/assets\/project-[^/]+\.js(\?.*)?$/, async (route) => {
    requests++
    await gate
    await route.continue().catch(() => {})
  })
  try {
    await page.goto(a.loginURL!, { waitUntil: 'commit' })
    await expect.poll(() => requests).toBe(1)
    await expect.poll(() => exchanges).toBe(1)
    const all = page.locator('[data-home-all]')
    await expect(all).toContainText(otherWays('en-US'), { timeout: 10_000 })
    await showAllProjects(page)
    await page.locator('[data-home-back]').click()
    await expect(all).toBeVisible()
    release()
    await expect(all).toContainText(otherWays('ja-JP'))
    expect(exchanges).toBe(1)
    expect(requests).toBe(1)
  } finally {
    release()
  }
})

test('启动时读取 A 返回异常，不能把当前标签页换成默认项目 B', async ({ app, page }) => {
  const a = await app({ auth: true })
  let exchanges = 0
  page.on('request', (r) => {
    if (new URL(r.url()).pathname === '/api/session/bootstrap') exchanges++
  })
  await page.goto(a.loginURL!)
  const canvas = page.locator('[data-card="Fig1_kinetics.pdf"]')
  await expect(canvas).toBeVisible({ timeout: 30_000 })
  const current = () => page.evaluate(() => sessionStorage.getItem('tavotto:project'))
  const original = await current()
  expect(original).toBeTruthy()
  // 同一进程中另一标签页让 B 成为默认项目。两份目录都在夹具自己清理的临时目录下。
  const other = path.join(a.home, 'another-project')
  mkdirSync(other)
  const opened = await page.request.post(`${a.baseURL}/api/projects/open`, {
    data: { path: other, default: true },
  })
  expect(opened.ok()).toBe(true)
  const next = (await opened.json()).id
  expect(next).toBeTruthy()
  expect(next).not.toBe(original)
  expect((await (await page.request.get(`${a.baseURL}/api/project`)).json()).id).toBe(next)
  const probes: (string | null)[] = []
  await page.route((url) => url.pathname === '/api/project', async (route) => {
    probes.push(new URL(route.request().url()).searchParams.get('pj'))
    if (probes.length === 1) {
      await route.fulfill({ status: 503, json: { error: 'unavailable' } })
    } else {
      await route.continue()
    }
  })
  await page.reload()
  const retry = page.locator('[data-project-check-retry]')
  await expect(retry).toBeVisible({ timeout: 15_000 })
  await expect(page.locator('[data-rail="settings"]')).toHaveCount(0)
  expect(await current(), `The original tab must not switch to the server default ${next}`).toBe(original)
  expect(probes).toEqual([original])
  await retry.click()
  await expect(canvas).toBeVisible({ timeout: 30_000 })
  expect(probes).toEqual([original, original])
  expect(await current()).toBe(original)
  expect(exchanges).toBe(1)
})
