import { expect, test, waitForDocumentReady } from './fixtures'
import type { Locator } from '@playwright/test'

/**
 * 画布页签条：只许横滚，不许纵向溢出，也不画滚动条。
 *
 * 页签条是 `overflow-x-auto`；CSS 规定 overflow-x 不是 visible 时 overflow-y 被算成 auto，
 * 于是里面任何一个子元素纵向多出一点，条就多出一段纵向滚动。此前条的内容盒 35px（h-9 减
 * border-b），页签却写死 h-9 = 36px，多出 1px——桌面版（WKWebView）在「Figure 1」与「+」
 * 之间常驻一根灰色竖滚动条，没有任何用处（用户截图，2026-09-26）。
 *
 * 横滚条也不画（`scrollbar-none`，2026-09-27 用户拍板）：全局的 10px 自定义滚动条在 WebKit
 * 里占掉条内 10px、页签被压到 25px。不画之后滚动靠触控板横滑 / Shift+滚轮，以及激活时
 * 自动滚进视野——这几件都要在这里量到。
 *
 * 几何只有真布局量得出，jsdom 恒真，所以这里用真浏览器；webkit 腿是用户那台引擎。
 */

/**
 * 窄窗口（<1024）里左抽屉是覆盖式的，首开时素材抽屉开着。2026-09-30 重设计后画布标签行在白色工作面板
 * 里（不再横跨整个窗口顶上），覆盖式抽屉与它的遮罩会盖住标签行的开头——与盖住画布同一个语义，
 * 点遮罩就收起。这组用例量的是标签条本身，先把覆盖着的抽屉收掉
 */
async function closeOverlayDrawer(page: import('@playwright/test').Page) {
  const scrim = page.locator('[data-scrim]')
  if (await scrim.count()) {
    await scrim.click({ position: { x: 5, y: 5 } })
    await expect(scrim).toHaveCount(0)
  }
}

async function verticalOverflow(strip: Locator) {
  return strip.evaluate((el) => ({
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
    overflowY: getComputedStyle(el).overflowY,
  }))
}

/** 激活的页签整颗落在条的可视范围里 */
async function activeTabInView(strip: Locator) {
  return strip.evaluate((el) => {
    const tab = el.querySelector('[data-canvas-tab][data-active]') as HTMLElement
    const s = el.getBoundingClientRect()
    const r = tab.getBoundingClientRect()
    return {
      inView: r.left >= s.left - 1 && r.right <= s.right + 1,
      tab: [Math.round(r.left), Math.round(r.right)],
      strip: [Math.round(s.left), Math.round(s.right)],
      scrollLeft: el.scrollLeft,
      name: tab.title,
    }
  })
}

/**
 * 每个页签的左缘、宽度与关闭钮的左缘。× 是 opacity-0 常驻布局里的，boundingBox 量得到。
 * 激活一个页签不许改变其中任何一个：双击改名的第二下要落在第一下的同一个东西上
 */
async function tabGeometry(strip: Locator) {
  return strip.evaluate((el) =>
    [...el.querySelectorAll('[data-canvas-tab]')].map((t) => {
      const r = t.getBoundingClientRect()
      const close = t.querySelector('button')?.getBoundingClientRect()
      return { x: r.left, w: r.width, closeX: close ? close.left : null }
    }),
  )
}

/** 点一个非当前页签，前后几何必须逐项相同（0.5px 以内） */
async function expectActivationKeepsGeometry(strip: Locator, index: number) {
  const tabs = strip.getByRole('tab')
  await expect(tabs.nth(index)).toHaveAttribute('aria-selected', 'false')
  const before = await tabGeometry(strip)
  await tabs.nth(index).click()
  await expect(tabs.nth(index)).toHaveAttribute('aria-selected', 'true')
  const after = await tabGeometry(strip)
  const msg = JSON.stringify({ before, after })
  expect(after.length, msg).toBe(before.length)
  for (const [i, b] of before.entries()) {
    const a = after[i]
    expect(Math.abs(a.x - b.x), msg).toBeLessThanOrEqual(0.5)
    expect(Math.abs(a.w - b.w), msg).toBeLessThanOrEqual(0.5)
    expect(a.closeX === null, msg).toBe(b.closeX === null)
    if (a.closeX !== null && b.closeX !== null) expect(Math.abs(a.closeX - b.closeX), msg).toBeLessThanOrEqual(0.5)
  }
}

test('画布页签条没有纵向溢出、不画滚动条，页签多了仍能横滚', async ({ app, page }) => {
  // 窄一点的窗口：十几个默认名页签就放不下，横滚才真的发生
  await page.setViewportSize({ width: 900, height: 700 })
  const a = await app()
  await page.goto(a.baseURL)
  await waitForDocumentReady(page)
  await closeOverlayDrawer(page)

  const strip = page.locator('[data-canvas-tabs]')
  await expect(strip).toHaveCount(1)
  await expect(strip.getByRole('tab')).toHaveCount(1)

  // 一个页签：用户截图那一幕
  const one = await verticalOverflow(strip)
  expect(one.scrollHeight, JSON.stringify(one)).toBeLessThanOrEqual(one.clientHeight)

  const newCanvas = page.getByRole('button', { name: '新建画布', exact: true }).first()
  for (let i = 0; i < 14; i++) await newCanvas.click()
  await expect(strip.getByRole('tab')).toHaveCount(15)

  // 新建的画布排在最后并被激活：它必须已经滚进视野
  const created = await activeTabInView(strip)
  expect(created.inView, JSON.stringify(created)).toBe(true)

  // 滚动条不占高度：条的内容盒仍是 43（44 减 border-b），每个页签都是这么高。
  // 画出 10px 横滚条时 WebKit 里这里是 25
  const box = await strip.evaluate((el) => ({
    clientHeight: el.clientHeight,
    tabHeights: [
      ...new Set(
        [...el.querySelectorAll('[data-canvas-tab]')].map(
          (t) => (t as HTMLElement).getBoundingClientRect().height,
        ),
      ),
    ],
  }))
  // 条 44（2026-09-30 与属性栏页签条同高）减 border-b = 内容盒 43，页签正好填满
  expect(box.clientHeight, JSON.stringify(box)).toBe(43)
  expect(box.tabHeights, JSON.stringify(box)).toEqual([43])

  // 横向：放不下时仍然能滚——scrollWidth 超出，scrollLeft 真的改得动。
  // 光看 scrollLeft 不够：overflow-x: hidden 的盒子脚本照样能改 scrollLeft，用户却滚不动，
  // 所以一并钉住 overflowX 是可滚的那两档
  const h = await strip.evaluate((el) => {
    el.scrollLeft = 0
    const atStart = el.scrollLeft
    el.scrollLeft = el.scrollWidth
    const overflowX = getComputedStyle(el).overflowX
    return { sw: el.scrollWidth, cw: el.clientWidth, overflowX, atStart, atEnd: el.scrollLeft }
  })
  expect(['auto', 'scroll'], JSON.stringify(h)).toContain(h.overflowX)
  expect(h.sw, JSON.stringify(h)).toBeGreaterThan(h.cw)
  expect(h.atStart, JSON.stringify(h)).toBe(0)
  expect(h.atEnd, JSON.stringify(h)).toBeGreaterThan(0)

  // 溢出边缘的渐隐（ui/scrollFade）：还能往哪边滚，哪边就有 data-fade-*（并真的挂了 mask）；滚到头那一侧就收
  const maskOf = () =>
    strip.evaluate((el) => {
      const cs = getComputedStyle(el)
      return cs.maskImage || cs.getPropertyValue('-webkit-mask-image') || 'none'
    })
  await strip.evaluate((el) => (el.scrollLeft = 0))
  await expect(strip).toHaveAttribute('data-fade-end', 'true')
  await expect(strip).not.toHaveAttribute('data-fade-start')
  expect(await maskOf(), '起点：只有终点侧渐隐').toContain('linear-gradient')
  await strip.evaluate((el) => (el.scrollLeft = el.scrollWidth))
  await expect(strip).not.toHaveAttribute('data-fade-end')
  await expect(strip).toHaveAttribute('data-fade-start', 'true')
  await strip.evaluate((el) => (el.scrollLeft = (el.scrollWidth - el.clientWidth) / 2))
  await expect(strip).toHaveAttribute('data-fade-end', 'true')
  await expect(strip).toHaveAttribute('data-fade-start', 'true')

  // 横滚条藏起来之后，纵向照样不许溢出
  const many = await verticalOverflow(strip)
  expect(many.scrollHeight, JSON.stringify(many)).toBeLessThanOrEqual(many.clientHeight)

  // 真的滚轮输入也滚得动（触控板横滑 = 带 deltaX 的 wheel）
  await strip.evaluate((el) => (el.scrollLeft = 0))
  const sb = (await strip.boundingBox())!
  await page.mouse.move(sb.x + sb.width / 2, sb.y + sb.height / 2)
  await page.mouse.wheel(200, 0)
  await expect.poll(() => strip.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0)
  // Shift+滚轮这里量不了：macOS 上是系统把它换成 deltaX 再交给浏览器（到这里就和上面的
  // 横滑是同一条路），合成的 Shift + deltaY 在 chromium / webkit 两腿实测都不滚

  // 回到第一页，再从「全部画布」菜单切到最后一个：它在条外，切过去要自动滚进来
  await strip.evaluate((el) => (el.scrollLeft = 0))
  await strip.getByRole('tab').first().click()
  await expect(strip.getByRole('tab').first()).toHaveAttribute('aria-selected', 'true')
  // 菜单项认 `data-all-canvases-item=<画布 id>`（2026-10-07 起打开着的那组是 radio 组，role 是 menuitemradio）
  const lastId = (await strip.locator('[data-canvas-tab]').last().getAttribute('data-canvas-tab'))!
  const before = await activeTabInView(strip)
  expect(before.scrollLeft, JSON.stringify(before)).toBe(0)
  await page.locator('[data-all-canvases]').click()
  await page.locator(`[data-all-canvases-item="${lastId}"]`).click()
  await expect(strip.getByRole('tab').last()).toHaveAttribute('aria-selected', 'true')
  await expect.poll(async () => JSON.stringify(await activeTabInView(strip))).toContain('"inView":true')
})

test('页签少但放不下时也给「全部画布」菜单，能切到条外的页签', async ({ app, page }) => {
  // 4 个画布、全都打开：原来的两个条件（有未打开的 / 多于 6 个）都不成立，
  // 只剩「条放不下」这一条能让菜单出现
  await page.setViewportSize({ width: 600, height: 700 })
  const a = await app()
  await page.goto(a.baseURL)
  await waitForDocumentReady(page)
  await closeOverlayDrawer(page)

  const strip = page.locator('[data-canvas-tabs]')
  const menu = page.locator('[data-all-canvases]')
  const newCanvas = page.getByRole('button', { name: '新建画布', exact: true }).first()
  for (let i = 0; i < 3; i++) await newCanvas.click()
  const tabs = strip.getByRole('tab')
  await expect(tabs).toHaveCount(4)
  await expect(menu, '默认短名放得下：没有菜单').toHaveCount(0)

  // 激活不改几何：此前「未保存」的点只长在当前页签的 flex 里，激活就宽 10px、× 右移；
  // 双击非当前页签改名时第二下落到挪过来的 × 上，把页签关了（WebKit 6 次红 5 次）
  await expectActivationKeepsGeometry(strip, 1)

  // 双击刚改完名的邻居：改名让后面的页签开始 FLIP 滑动，Playwright 的「稳定」判据放行时
  // 滑动常常还在收尾。此前激活那一下的重渲染会把半路的 translate 当成位置、从半路再起一段
  // 反向滑动，第二下落到挪走之后的空白上（WebKit 8 次红 3 次）。改名框必须每次都出来
  for (let i = 0; i < 4; i++) {
    await tabs.nth(i).dblclick()
    const input = strip.getByRole('textbox')
    await expect(input, `双击第 ${i + 1} 个页签应进入改名`).toBeVisible()
    await input.fill(`很长很长的画布名字第${i + 1}个`)
    await input.press('Enter')
    await expect(strip.getByRole('textbox')).toHaveCount(0)
  }
  const sizes = await strip.evaluate((el) => ({ sw: el.scrollWidth, cw: el.clientWidth }))
  expect(sizes.sw, JSON.stringify(sizes)).toBeGreaterThan(sizes.cw)
  await expect(menu, '放不下：菜单出现').toHaveCount(1)
  // 长名（被 max-w 截断、加粗宽度更大）同样不许动
  await strip.evaluate((el) => (el.scrollLeft = 0))
  await expectActivationKeepsGeometry(strip, 0)

  // 回到第一页、条滚回开头，再从菜单切到条外的最后一个
  await strip.evaluate((el) => (el.scrollLeft = 0))
  await tabs.first().click()
  await expect(tabs.first()).toHaveAttribute('aria-selected', 'true')
  const lastId = (await strip.locator('[data-canvas-tab]').last().getAttribute('data-canvas-tab'))!
  expect((await activeTabInView(strip)).scrollLeft).toBe(0)
  await menu.click()
  await page.locator(`[data-all-canvases-item="${lastId}"]`).click()
  await expect(tabs.last()).toHaveAttribute('aria-selected', 'true')
  await expect.poll(async () => JSON.stringify(await activeTabInView(strip))).toContain('"inView":true')

  // 当前页签没换、窗口变窄：它贴着条的右端，条一窄右半截就出界。activeId / openTabs 都没变，
  // 只有 ResizeObserver 知道——横滚条不画，这里不滚回来用户就看不到当前是哪一页
  await page.setViewportSize({ width: 480, height: 700 })
  await expect.poll(() => strip.evaluate((el) => el.clientWidth)).toBeLessThan(sizes.cw)
  await expect.poll(async () => JSON.stringify(await activeTabInView(strip))).toContain('"inView":true')
})

/**
 * 加粗不一定更宽：Windows 的 Segoe UI Semibold 配微软雅黑 Bold 里「第1个」「11」加粗反而窄 1–2px。
 * 别的系统上没有这套字体，这里用 `size-adjust` 造一个「400 放大、600 缩小」的字族，把同一个
 * 形状摆到任何平台上：页签激活不许改宽度，条滚到最右不许被量宽夹回、终点侧不许还画着渐隐。
 */
const NARROW_BOLD_FACES = `
  @font-face { font-family: 'e2e-narrow-bold'; font-weight: 400; size-adjust: 112%;
    src: local('Arial'), local('DejaVu Sans'), local('Liberation Sans'); }
  @font-face { font-family: 'e2e-narrow-bold'; font-weight: 600 700; size-adjust: 92%;
    src: local('Arial Bold'), local('DejaVu Sans Bold'), local('Liberation Sans Bold'); }
  :root, :root:lang(zh-CN) { --font-sans: 'e2e-narrow-bold', sans-serif; }
`

test('加粗比常规窄的字体里：激活页签不改宽度，滚到最右就没有终点侧渐隐', async ({ app, page }) => {
  await page.setViewportSize({ width: 600, height: 700 })
  const a = await app()
  await page.goto(a.baseURL)
  await waitForDocumentReady(page)
  await closeOverlayDrawer(page)
  await page.addStyleTag({ content: NARROW_BOLD_FACES })
  await page.evaluate(() => document.fonts.load("12px 'e2e-narrow-bold'").then(() => document.fonts.load("600 12px 'e2e-narrow-bold'")))

  const strip = page.locator('[data-canvas-tabs]')
  const newCanvas = page.getByRole('button', { name: '新建画布', exact: true }).first()
  for (let i = 0; i < 9; i++) await newCanvas.click()
  await expect(strip.getByRole('tab')).toHaveCount(10)

  // 前提：这套字在本机真的装上了、加粗确实更窄——否则下面两条断言什么都没考
  const widths = await page.evaluate(() => {
    const ctx = document.createElement('canvas').getContext('2d')!
    return ['400', '600'].map((w) => {
      ctx.font = `${w} 12px e2e-narrow-bold`
      return ctx.measureText('Figure 10').width
    })
  })
  expect(widths[1], JSON.stringify(widths)).toBeLessThan(widths[0] - 1)

  await strip.evaluate((el) => (el.scrollLeft = 0))
  await expectActivationKeepsGeometry(strip, 0)

  await strip.evaluate((el) => (el.scrollLeft = el.scrollWidth))
  await expect(strip).toHaveAttribute('data-fade-start', 'true')
  await expect(strip).not.toHaveAttribute('data-fade-end')
  // 滚到头之后的重渲染（量宽重跑）也不许把条夹回来
  const atEnd = () => strip.evaluate((el) => el.scrollWidth - el.clientWidth - el.scrollLeft)
  expect(await atEnd()).toBeLessThanOrEqual(1)
})

/**
 * 「条放不下」这一条让菜单出现之后，窗口再拉宽，菜单要能收起来（#688）。
 *
 * 菜单自己占着条右边一截：按含菜单的宽度判「放不放得下」的话，宽度落在「不带菜单放得下、
 * 带菜单放不下」那一段时菜单撑着自己不走。判据不借实现的算式：从行的几何独立推——页签条按
 * 内容宽（小数几何）排开时「+」的右缘落在哪里，落在行的内容盒里 = 不带菜单放得下。
 */
async function fitsWithoutMenu(strip: Locator) {
  return strip.evaluate((el) => {
    const row = el.parentElement!
    const plus = row.querySelector('[data-new-canvas-tab]') as HTMLElement
    const zoom = row.lastElementChild as HTMLElement
    const gap = parseFloat(getComputedStyle(row).columnGap)
    // 条按内容宽排开时「+」的右缘（小数几何：最后一个页签的右缘 + 条的右内边距，换算到「+」的位置）
    const last = el.lastElementChild!
    const box = el.getBoundingClientRect()
    // 页签重排动画（useFlip）期间最后一个页签带 translate：同样把它的平移减回去，量布局位置
    const shift = new DOMMatrix(getComputedStyle(last).transform).m41
    const content =
      last.getBoundingClientRect().right - shift - box.left + el.scrollLeft + parseFloat(getComputedStyle(el).paddingRight)
    const plusRight = plus.getBoundingClientRect().right + (content - box.width)
    // 行最右是缩放菜单（2026-09-30 搬进标签行）：它右贴行尾，不随「画布菜单」撤掉而挪位。撤掉菜单后「+」之后
    // 依次是 gap、（可能为 0 宽的）弹性空白、gap，才是缩放菜单——「+」右缘最多到缩放菜单左缘退两道 gap。
    // （此前写成退一道，比真实几何宽松一个 gap；实现的判据是精确的，两边在边上就差出了几 px 的模糊带）
    const rowRight = zoom.getBoundingClientRect().left - 2 * gap
    return { fits: plusRight <= rowRight + 0.5, slack: rowRight - plusRight }
  })
}

test('「条放不下」的判定不受最后一个页签的 transform 影响（重排动画期间量布局位置，不量视觉位置）', async ({ app, page }) => {
  await page.setViewportSize({ width: 600, height: 700 })
  const a = await app()
  await page.goto(a.baseURL)
  await waitForDocumentReady(page)
  await closeOverlayDrawer(page)
  const strip = page.locator('[data-canvas-tabs]')
  const menu = page.locator('[data-all-canvases]')
  const newCanvas = page.locator('[data-new-canvas-tab]')
  for (let i = 0; i < 3; i++) await newCanvas.click()
  const tabs = strip.locator('[data-canvas-tab]')
  await expect(tabs).toHaveCount(4)
  for (let i = 0; i < 4; i++) {
    await tabs.nth(i).dblclick()
    const input = strip.locator('[data-canvas-tab-rename]')
    await input.fill(`很长很长的画布名字第${i + 1}个`)
    await input.press('Enter')
    await expect(strip.locator('[data-canvas-tab-rename]')).toHaveCount(0)
  }
  const start = await fitsWithoutMenu(strip)
  const exact = 600 - start.slack
  const lastTab = () => strip.locator('[data-canvas-tab]').last()
  const settle = () => page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
  // 放不下（slack ≈ -20）：把最后一个页签平移 -40，视觉位置看上去「放得下」——判定仍应是放不下（菜单在）
  // 放得下（slack ≈ +20）：平移 +40，视觉上看上去「放不下」——判定仍应是放得下（菜单收起）
  for (const [width, shift, expectMenu] of [[Math.round(exact - 20), -40, 1], [Math.round(exact + 20), 40, 0]] as const) {
    await lastTab().evaluate((el) => el.style.removeProperty('transform'))
    await page.setViewportSize({ width: 600, height: 700 })
    await settle()
    await lastTab().evaluate((el, s) => el.style.setProperty('transform', `translateX(${s}px)`), shift)
    await page.setViewportSize({ width, height: 700 })
    await settle()
    const f = await fitsWithoutMenu(strip)
    expect(f.fits, `宽 ${width}：${JSON.stringify(f)}`).toBe(expectMenu === 0)
    await expect(menu, `宽 ${width} 平移 ${shift}`).toHaveCount(expectMenu)
  }
})

test('「条放不下」出现的菜单：窗口拉宽到不带菜单放得下时收起，再变窄时回来（宽度扫描）', async ({ app, page }) => {
  await page.setViewportSize({ width: 600, height: 700 })
  const a = await app()
  await page.goto(a.baseURL)
  await waitForDocumentReady(page)
  await closeOverlayDrawer(page)

  const strip = page.locator('[data-canvas-tabs]')
  const menu = page.locator('[data-all-canvases]')
  await expect(strip).toHaveCount(1)
  // 定位全认稳定 data-*（web/AGENTS.md）：「+」与改名框各是单例，locator 的严格模式在多于一个时直接报错
  const newCanvas = page.locator('[data-new-canvas-tab]')
  await expect(newCanvas).toHaveCount(1)
  for (let i = 0; i < 3; i++) await newCanvas.click()
  const tabs = strip.locator('[data-canvas-tab]')
  await expect(tabs).toHaveCount(4)
  for (let i = 0; i < 4; i++) {
    await tabs.nth(i).dblclick()
    const input = strip.locator('[data-canvas-tab-rename]')
    await expect(input).toBeVisible()
    await input.fill(`很长很长的画布名字第${i + 1}个`)
    await input.press('Enter')
    await expect(strip.locator('[data-canvas-tab-rename]')).toHaveCount(0)
  }
  await expect(menu, '放不下：菜单出现').toHaveCount(1)

  // 从「刚好放得下」往两边各扫几档：左边放不下，右边放得下，中间那段（差不到菜单 + gap
  // 那么宽）正是原来菜单撑着不走的地方——扫描必须真的落进这段，否则这条用例是空的
  const start = await fitsWithoutMenu(strip)
  expect(start.fits, JSON.stringify(start)).toBe(false)
  const exact = 600 - start.slack
  // 那一段的宽 = 菜单 + 它前面那道 gap（按量到的算，不抄 Tailwind 的数）
  const band =
    (await menu.evaluate((m) => m.getBoundingClientRect().width)) +
    (await strip.evaluate((el) => parseFloat(getComputedStyle(el.parentElement!).columnGap)))
  const seen: string[] = []
  let inBand = 0
  const up = Array.from({ length: 15 }, (_, i) => Math.round(exact - 8 + 4 * i))
  for (const w of [...up, ...up.slice().reverse()]) {
    await page.setViewportSize({ width: w, height: 700 })
    // 窗口改宽之后等页签条量完（ResizeObserver 一帧之后才回调）
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    const f = await fitsWithoutMenu(strip)
    seen.push(`${w}:${f.fits ? 'fit' : 'over'}`)
    // 正好卡在边上（±0.5px，即上面 fits 的容差）：两边都按小数几何量，只剩浮点边界这一档不判
    if (Math.abs(f.slack) < 0.5) continue
    if (f.fits && f.slack < band) inBand++
    await expect(menu, `宽 ${w}：${JSON.stringify(f)}`).toHaveCount(f.fits ? 0 : 1)
  }
  expect(seen.some((x) => x.endsWith('fit')), seen.join(' ')).toBe(true)
  expect(seen.some((x) => x.endsWith('over')), seen.join(' ')).toBe(true)
  expect(inBand, `扫描没落进「不带菜单放得下、带菜单放不下」那一段：${seen.join(' ')}`).toBeGreaterThan(0)
})
