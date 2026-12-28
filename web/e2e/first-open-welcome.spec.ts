import { copyFileSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test } from './fixtures'
import { card, primary } from './prepCard'

/**
 * 首次打开的欢迎状态与批量生成（体验报告 v3.1 第 1 条，ADR 0124 修订「批量认领」）——真后端、真 worker、真浏览器。
 *
 * 夹具：9 个绘图脚本，3 个旁边已有输出（PDF），5 个没有输出、1 个会出错（`fig8_broken`）。
 * 判据的主语是页面上的稳定 `data-*`（欢迎状态标题 / 主按钮 / 画布对象）与状态行的句子，不是 toast 的样式：
 *   1. 打开文件夹：空画布中央是「此文件夹包含 9 张图」，右下角「准备」卡不自动弹出；
 *   2. 点一次「全部添加到画布」：已有的 3 张立即出现，其余在后台逐张出现在**同一张画布**（只有一张画布标签、没有进入图内编辑、
 *      不弹卡）；出错的那个不挡别的，状态行说「已添加 8 张图，1 张未能生成」，只有一张没成时按钮是「去处理」、打开它的卡片；
 *   3. 撤销一次：本批加入的图一次回到点击之前；
 *   4. 只有 1 张图的文件夹：主按钮是「打开」，点它直接进单图编辑。
 */

const FIG = path.resolve(process.cwd(), '../examples/figures/Fig1_kinetics.pdf')

const plot = (name: string, broken = false): string =>
  [
    'import matplotlib',
    'matplotlib.use("Agg")',
    'import matplotlib.pyplot as plt',
    ...(broken ? ['values = {"a": 1}["missing_column"]'] : []),
    'fig, ax = plt.subplots(figsize=(3, 2))',
    'ax.plot([1, 2, 3], [1, 4, 9])',
    `fig.savefig("${name}.pdf")`,
    '',
  ].join('\n')

function nineProject(): string {
  const project = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-welcome-')), 'proj')
  mkdirSync(project, { recursive: true })
  const names = ['fig1_growth', 'fig2_dose', 'fig3_time', 'fig4_umap', 'fig5_heat', 'fig6_violin', 'fig7_roc', 'fig8_broken', 'fig9_bar']
  for (const [i, n] of names.entries()) {
    writeFileSync(path.join(project, `${n}.py`), plot(n, n === 'fig8_broken'), 'utf-8')
    if (i < 3) copyFileSync(FIG, path.join(project, `${n}.pdf`))
  }
  return project
}

/** 状态行的通知胶囊（data-toast-layout="pill"）里带这句话的那一个：恰好一个（读屏用的 live 区另有一份文字，不认它） */
const toast = (page: import('@playwright/test').Page, text: string) =>
  page.locator('[data-toast-layout="pill"]').filter({ hasText: text })

const objects = (page: import('@playwright/test').Page) => page.locator('[data-canvas-stage] [data-object-id]')

test(
  '首次打开：欢迎状态列出 9 张图、不弹准备卡；全部添加后已有的立即出现、其余逐张出现在同一张画布，出错的不挡别人；撤销一次回到点击之前',
  { tag: '@feature:canvas.welcome-batch' },
  async ({ app, page }) => {
    const a = await app({ figures: nineProject() })
    await page.setViewportSize({ width: 1600, height: 1000 })
    const requests: string[] = []
    page.on('request', (r) => {
      if (r.method() === 'POST') requests.push(new URL(r.url()).pathname)
    })
    await page.goto(a.baseURL)

    // 1. 欢迎状态：计数 9，待生成 6 个，列出的项数与「查看另外 N 张 ›」之和恒等于 9
    const title = page.locator('[data-welcome-title]')
    await expect(title).toBeVisible({ timeout: 60_000 })
    const root = page.locator('[data-empty-pick]')
    await expect(root).toHaveAttribute('data-welcome-count', '9')
    const shown = await page.locator('[data-pick-slot]').count()
    const moreEl = page.locator('[data-welcome-more]')
    const more = (await moreEl.count()) > 0 ? Number(await moreEl.getAttribute('data-welcome-more')) : 0
    expect(shown + more).toBe(9)
    await expect(card(page)).toHaveCount(0)
    // 打开项目零执行：欢迎状态出现之前没有任何准备会话请求
    expect(requests.filter((p) => p.includes('/preparation-sessions'))).toEqual([])

    // 2. 点一次：已有的 3 张立即在画布上，之后其余 5 张逐张出现，出错的 1 张不挡别人
    await page.locator('[data-welcome-primary="add-all"]').click()
    await expect(objects(page)).toHaveCount(3, { timeout: 30_000 })
    await expect(page.locator('[data-welcome-title]')).toHaveCount(0)
    await expect(objects(page)).toHaveCount(8, { timeout: 240_000 })
    await expect(page.locator('[data-canvas-tab]')).toHaveCount(1)
    await expect(card(page)).toHaveCount(0)
    await expect(toast(page, '已添加 8 张图，1 张未能生成')).toBeVisible({ timeout: 60_000 })

    // 按格放：8 张图两两不相交、都在页面（data-page-sheet）之内；落地后不选中任何图，也没有「双击进入图内编辑」提示
    const boxes = await objects(page).evaluateAll((els) =>
      els.map((e) => {
        const r = e.getBoundingClientRect()
        return { x: r.left, y: r.top, w: r.width, h: r.height }
      }),
    )
    expect(boxes).toHaveLength(8)
    await expect(page.locator('[data-page-sheet]')).toHaveCount(1)
    const sheet = await page.locator('[data-page-sheet]').boundingBox()
    expect(sheet).not.toBeNull()
    for (const b of boxes) {
      expect(b.x).toBeGreaterThanOrEqual(sheet!.x - 1)
      expect(b.y).toBeGreaterThanOrEqual(sheet!.y - 1)
      expect(b.x + b.w).toBeLessThanOrEqual(sheet!.x + sheet!.width + 1)
      expect(b.y + b.h).toBeLessThanOrEqual(sheet!.y + sheet!.height + 1)
    }
    for (let i = 0; i < boxes.length; i++)
      for (let j = i + 1; j < boxes.length; j++) {
        const p = boxes[i]
        const q = boxes[j]
        const overlap = p.x < q.x + q.w - 0.5 && p.x + p.w > q.x + 0.5 && p.y < q.y + q.h - 0.5 && p.y + p.h > q.y + 0.5
        expect(overlap, `第 ${i} 张与第 ${j} 张重叠`).toBe(false)
      }
    await expect(page.locator('[data-canvas-stage] [data-handle]')).toHaveCount(0)
    await expect(page.getByText('双击进入图内编辑。')).toHaveCount(0)

    // 「去处理」打开出错脚本的卡片（只有一张没成时按钮是「去处理」，不止一张才是「查看」）
    await page.getByRole('button', { name: '去处理' }).click()
    await expect(card(page)).toBeVisible()
    await expect(card(page)).toHaveAttribute('aria-label', /fig8_broken\.py/)

    // 3. ⌘Z / Ctrl+Z 一次：本批加入的图一次回到点击之前
    await page.locator('[data-canvas-stage]').click({ position: { x: 5, y: 5 } }).catch(() => undefined)
    await page.keyboard.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z')
    await expect(objects(page)).toHaveCount(0)
  },
)

test(
  '只有 1 张图的文件夹：主按钮是「打开」，点它直接进单图编辑（不先放进画布）',
  { tag: '@feature:canvas.welcome-batch' },
  async ({ app, page }) => {
    const project = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-welcome1-')), 'proj')
    mkdirSync(project, { recursive: true })
    writeFileSync(path.join(project, 'fig1_growth.py'), plot('fig1_growth'), 'utf-8')
    copyFileSync(FIG, path.join(project, 'fig1_growth.pdf'))
    const a = await app({ figures: project })
    await page.setViewportSize({ width: 1400, height: 900 })
    await page.goto(a.baseURL)
    await expect(page.locator('[data-empty-pick]')).toHaveAttribute('data-welcome-count', '1', { timeout: 60_000 })
    await expect(page.locator('[data-welcome-choose]')).toHaveCount(0)
    await expect(card(page)).toHaveCount(0)
    await page.locator('[data-welcome-primary="open"]').click()
    await expect(page.locator('[data-element-svg]:has(svg)')).toHaveCount(1, { timeout: 120_000 })
    // 单图编辑：没有画布标签栏里的多余标签，欢迎状态已收
    await expect(page.locator('[data-welcome-title]')).toHaveCount(0)
    await expect(objects(page)).toHaveCount(1)
  },
)

/** 画布上图的外框（屏幕坐标）与页面（data-page-sheet）外框 */
async function figureBoxes(page: import('@playwright/test').Page) {
  const boxes = await objects(page).evaluateAll((els) =>
    els.map((e) => {
      const r = e.getBoundingClientRect()
      return { x: r.left, y: r.top, w: r.width, h: r.height }
    }),
  )
  await expect(page.locator('[data-page-sheet]')).toHaveCount(1)
  const sheet = (await page.locator('[data-page-sheet]').boundingBox())!
  return { boxes, sheet }
}
/** 页面按 3×3 分格后，一张图的中心落在哪一格（行 * 3 + 列） */
const slotOf = (b: { x: number; y: number; w: number; h: number }, s: { x: number; y: number; width: number; height: number }) =>
  Math.floor(((b.y + b.h / 2 - s.y) / s.height) * 3) * 3 + Math.floor(((b.x + b.w / 2 - s.x) / s.width) * 3)

test(
  '批后补落：出错的脚本改好后从卡片重新运行，图回到原画布的原格（不新建画布、不进图内编辑、不选中），九张两两不相交',
  { tag: '@feature:canvas.welcome-batch' },
  async ({ app, page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const project = nineProject()
    const a = await app({ figures: project })
    await page.setViewportSize({ width: 1600, height: 1000 })
    await page.goto(a.baseURL)
    await expect(page.locator('[data-welcome-title]')).toBeVisible({ timeout: 60_000 })
    await page.locator('[data-welcome-primary="add-all"]').click()
    await expect(objects(page)).toHaveCount(8, { timeout: 240_000 })
    await expect(toast(page, '已添加 8 张图，1 张未能生成')).toBeVisible({ timeout: 60_000 })
    await expect(page.locator('[data-canvas-tab]')).toHaveCount(1)
    const before = await figureBoxes(page)
    const taken = new Set(before.boxes.map((b) => slotOf(b, before.sheet)))
    expect(taken.size).toBe(8)
    const empty = [0, 1, 2, 3, 4, 5, 6, 7, 8].find((i) => !taken.has(i))!

    // 「去处理」打开出错的卡；用户改好脚本，从这张出错的卡里重新运行（先复制修复说明，再「重新运行」）
    await page.getByRole('button', { name: '去处理' }).click()
    await expect(card(page)).toHaveAttribute('aria-label', /fig8_broken\.py/)
    await expect(card(page)).toHaveAttribute('data-prep-state', 'failed', { timeout: 60_000 })
    writeFileSync(path.join(project, 'fig8_broken.py'), plot('fig8_broken'), 'utf-8')
    // 从这张卡一路点主按钮：复制修复说明 →（改完脚本会先「重新检查」）→ 重新运行 / 打开并运行；正在跑（「放到后台」）时不点
    await expect
      .poll(
        async () => {
          if ((await objects(page).count()) === 9) return true
          if (await card(page).count()) {
            // 重跑成功时卡会在任意两步之间自己收起：`textContent()` / `click()` 会一直等那个已经没了的按钮，
            // 把整个 poll 卡到用例超时（图早就到了画布上）。所以先用不等待的 `count()` 认按钮，点击另限时，点空了下一轮重看
            const action = primary(page).filter({ hasText: /^\s*(复制修复说明|重新检查|重新运行|打开并运行)\s*$/ })
            if (await action.count()) await action.click({ timeout: 5_000 }).catch(() => undefined)
          }
          return false
        },
        { timeout: 240_000, intervals: [1500] },
      )
      .toBe(true)
    await expect(objects(page)).toHaveCount(9, { timeout: 240_000 })
    // 卡照常收起；还在同一张画布：没有新画布标签、没进图内编辑、没选中任何图
    await expect(card(page)).toHaveCount(0)
    await expect(page.locator('[data-canvas-tab]')).toHaveCount(1)
    await expect(page.locator('[data-element-svg] svg')).toHaveCount(0)
    await expect(page.locator('[data-canvas-stage] [data-handle]')).toHaveCount(0)
    await expect(toast(page, '已添加 9 张图')).toBeVisible({ timeout: 30_000 })
    const after = await figureBoxes(page)
    expect(after.boxes).toHaveLength(9)
    // 原来那 8 张没动；新来的一张落在原来空着的那一格；九张两两不相交
    expect(new Set(after.boxes.map((b) => slotOf(b, after.sheet))).size).toBe(9)
    expect(after.boxes.some((b) => slotOf(b, after.sheet) === empty)).toBe(true)
    for (const b of before.boxes) {
      expect(after.boxes.some((c) => Math.abs(c.x - b.x) < 1 && Math.abs(c.y - b.y) < 1)).toBe(true)
    }
    for (let i = 0; i < after.boxes.length; i++)
      for (let j = i + 1; j < after.boxes.length; j++) {
        const p = after.boxes[i]
        const q = after.boxes[j]
        const overlap = p.x < q.x + q.w - 0.5 && p.x + p.w > q.x + 0.5 && p.y < q.y + q.h - 0.5 && p.y + p.h > q.y + 0.5
        expect(overlap, `第 ${i} 张与第 ${j} 张重叠`).toBe(false)
      }
  },
)

test(
  '批后补落：要先选运行目录的脚本，处理完后图回到它自己的格（不真装依赖）',
  { tag: '@feature:canvas.welcome-batch' },
  async ({ app, page }) => {
    const project = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-welcome-wd-')), 'proj')
    mkdirSync(path.join(project, 'tools'), { recursive: true })
    mkdirSync(path.join(project, 'data'), { recursive: true })
    writeFileSync(path.join(project, 'data', 'values.txt'), '3 1 4\n', 'utf-8')
    writeFileSync(path.join(project, 'fig_a.py'), plot('fig_a'), 'utf-8')
    writeFileSync(path.join(project, 'fig_b.py'), plot('fig_b'), 'utf-8')
    writeFileSync(
      path.join(project, 'tools', 'fig_data.py'),
      [
        'import matplotlib',
        'matplotlib.use("Agg")',
        'import matplotlib.pyplot as plt',
        'values = [float(x) for x in open("data/values.txt", encoding="utf-8").read().split()]',
        'fig, ax = plt.subplots(figsize=(3, 2))',
        'ax.plot(values)',
        'fig.savefig("fig_data.pdf")',
        '',
      ].join('\n'),
      'utf-8',
    )
    const a = await app({ figures: project })
    await page.setViewportSize({ width: 1600, height: 1000 })
    await page.goto(a.baseURL)
    await expect(page.locator('[data-welcome-title]')).toBeVisible({ timeout: 60_000 })
    await page.locator('[data-welcome-primary="add-all"]').click()
    await expect(objects(page)).toHaveCount(2, { timeout: 240_000 })
    // 只有一张没加上：主句只说张数，原因在第二行（就是它那张准备卡的那一句）
    const notice = toast(page, '已添加 2 张图；1 张需要处理')
    await expect(notice).toBeVisible({ timeout: 60_000 })
    await expect(notice.locator('[data-toast-subline]')).toHaveText('在哪个目录运行？')
    const before = await figureBoxes(page)

    await page.getByRole('button', { name: '去处理' }).click()
    await expect(card(page)).toHaveAttribute('data-prep-state', 'workdir', { timeout: 60_000 })
    await primary(page).click() // 用项目根目录
    await expect(card(page)).toHaveAttribute('data-prep-state', 'ready', { timeout: 60_000 })
    await primary(page).click() // 打开并运行

    await expect(objects(page)).toHaveCount(3, { timeout: 240_000 })
    await expect(card(page)).toHaveCount(0)
    await expect(page.locator('[data-canvas-tab]')).toHaveCount(1)
    await expect(page.locator('[data-element-svg] svg')).toHaveCount(0)
    const after = await figureBoxes(page)
    expect(after.boxes).toHaveLength(3)
    // 原来那两张没动；新来的一张落在自己的格里、不压它们
    for (const b of before.boxes) expect(after.boxes.some((c) => Math.abs(c.x - b.x) < 1 && Math.abs(c.y - b.y) < 1)).toBe(true)
    for (let i = 0; i < 3; i++)
      for (let j = i + 1; j < 3; j++) {
        const p = after.boxes[i]
        const q = after.boxes[j]
        expect(p.x < q.x + q.w - 0.5 && p.x + p.w > q.x + 0.5 && p.y < q.y + q.h - 0.5 && p.y + p.h > q.y + 0.5).toBe(false)
      }
    await expect(toast(page, '已添加 3 张图')).toBeVisible({ timeout: 30_000 })
  },
)

test(
  '拖动中有图生成完：不并进那次拖动，松手后图落进自己的格；撤销先撤图、再撤拖动',
  { tag: '@feature:canvas.welcome-batch' },
  async ({ app, page }) => {
    const project = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-welcome-drag-')), 'proj')
    mkdirSync(project, { recursive: true })
    const hold = path.join(project, '..', 'HOLD')
    const done = path.join(project, '..', 'DONE')
    writeFileSync(hold, '1', 'utf-8')
    writeFileSync(path.join(project, 'fig1_growth.py'), plot('fig1_growth'), 'utf-8')
    copyFileSync(FIG, path.join(project, 'fig1_growth.pdf'))
    writeFileSync(path.join(project, 'fig3_dose.py'), plot('fig3_dose'), 'utf-8')
    copyFileSync(FIG, path.join(project, 'fig3_dose.pdf'))
    // 这个脚本在闸门文件存在时停住：测试决定它什么时候生成完
    writeFileSync(
      path.join(project, 'fig2_gated.py'),
      [
        'import os, time',
        'import matplotlib',
        'matplotlib.use("Agg")',
        'import matplotlib.pyplot as plt',
        `while os.path.exists(${JSON.stringify(hold)}):`,
        '    time.sleep(0.2)',
        'fig, ax = plt.subplots(figsize=(3, 2))',
        'ax.plot([1, 2, 3], [1, 4, 9])',
        'fig.savefig("fig2_gated.pdf")',
        `open(${JSON.stringify(done)}, "w").write("1")`,
        '',
      ].join('\n'),
      'utf-8',
    )
    const a = await app({ figures: project })
    await page.setViewportSize({ width: 1600, height: 1000 })
    await page.goto(a.baseURL)
    await expect(page.locator('[data-welcome-title]')).toBeVisible({ timeout: 60_000 })
    await page.locator('[data-welcome-primary="add-all"]').click()
    await expect(objects(page)).toHaveCount(2, { timeout: 30_000 })

    // 按住并拖动已有的那张图，手不松
    const ids = await objects(page).evaluateAll((els) => els.map((e) => e.getAttribute('data-object-id')))
    const id = ids[0] // 此刻只有两张已有的：拖其中一张
    const mine = page.locator(`[data-canvas-stage] [data-object-id="${id}"]`)
    // 位置按「相对页面」量（撤销后取景可能重新适配，屏幕坐标会变）
    const rel = async () => {
      const b = (await mine.boundingBox())!
      const sh = (await page.locator('[data-page-sheet]').boundingBox())!
      return { x: (b.x - sh.x) / sh.width, y: (b.y - sh.y) / sh.height }
    }
    const first = await mine.boundingBox()
    const start = await rel()
    // 按住并拖动已有的那张图，手不松
    expect(first).not.toBeNull()
    const cx = first!.x + first!.width / 2
    const cy = first!.y + first!.height / 2
    await page.mouse.move(cx, cy)
    await page.mouse.down()
    await page.mouse.move(cx + 30, cy + 10, { steps: 6 })
    // 拖动中让脚本跑完：图不许落进这次拖动
    rmSync(hold)
    await expect.poll(() => existsSync(done), { timeout: 120_000 }).toBe(true)
    await page.waitForTimeout(2500)
    await page.mouse.move(cx + 40, cy + 14, { steps: 3 })
    await expect(objects(page)).toHaveCount(2)
    // 松手：图落进自己的格，原来那张停在松手的位置
    await page.mouse.up()
    await expect(objects(page)).toHaveCount(3, { timeout: 60_000 })
    const moved = await rel()
    expect(Math.abs(moved.x - start.x)).toBeGreaterThan(0.02)
    // 撤销先撤图、再撤拖动
    await page.locator('[data-canvas-stage]').click({ position: { x: 5, y: 5 } }).catch(() => undefined)
    const undo = process.platform === 'darwin' ? 'Meta+z' : 'Control+z'
    await page.keyboard.press(undo)
    await expect(objects(page)).toHaveCount(2)
    expect(Math.abs((await rel()).x - moved.x)).toBeLessThan(0.005)
    await page.keyboard.press(undo)
    await expect.poll(async () => Math.abs((await rel()).x - start.x)).toBeLessThan(0.005)
  },
)
