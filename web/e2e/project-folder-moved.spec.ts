import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { addSecondFigure, expect, freePort, moveDir, test, waitForDocumentReady } from './fixtures'

/**
 * 项目文件夹被改名 / 挪走之后（B4）：后端不再把原路径重建成只有 `tavottofile/` 的空壳，
 * 顶栏给「重新选择文件夹」，选了新位置之后当前内容带过去、继续写进项目。
 *
 * 真后端、真页面、真文件系统；不按任何键。
 */

const layoutDirs = (project: string): string[] => {
  const store = path.join(project, 'tavottofile')
  return existsSync(store) ? readdirSync(store).filter((n) => n.endsWith('.tavotto')) : []
}
const objectCount = (project: string, dir: string): number =>
  (JSON.parse(readFileSync(path.join(project, 'tavottofile', dir, 'layout.json'), 'utf8')) as { canvases: { objects: unknown[] }[] }).canvases.reduce(
    (n, c) => n + c.objects.length,
    0,
  )

test('改名项目文件夹后继续编辑：原路径不被重建；重新选择文件夹后内容带过去', { tag: '@feature:file.autosave-restore' }, async ({ app, browser }) => {
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-project-moved-'))
  const started: { stop: () => Promise<void> }[] = []
  try {
    const project = path.join(root, 'proj')
    const renamed = path.join(root, 'proj-renamed')
    cpSync(path.join(import.meta.dirname, '..', '..', 'examples', 'figures'), project, { recursive: true })
    const data = path.join(root, 'data')
    mkdirSync(data, { recursive: true })
    const a = await app({ figures: project, env: { TAVOTTO_CONFIG_DIR: path.join(root, 'config'), TAVOTTO_DATA_DIR: data }, port: await freePort() })
    started.push(a)
    const ctx = await browser.newContext()
    const page = await ctx.newPage()
    await page.goto(a.baseURL)
    await waitForDocumentReady(page)
    await page.locator('[data-card="Fig1_kinetics.pdf"]').dblclick({ timeout: 30_000 })
    await expect(page.locator('[data-object-id]')).toHaveCount(1)
    await expect.poll(() => layoutDirs(project).length, { timeout: 30_000 }).toBe(1)
    const dir = layoutDirs(project)[0]
    await expect.poll(() => objectCount(project, dir), { timeout: 30_000 }).toBe(1)

    // ---- 打开之后在访达里改名 ----
    await moveDir(project, renamed, 30_000)

    // ---- 接着改：顶栏给出口，原路径不被重建 ----
    await addSecondFigure(page)
    await expect(page.locator('[data-object-id]')).toHaveCount(2)
    const choose = page.locator('[data-folder-missing-action]')
    await expect(choose).toBeVisible({ timeout: 30_000 })
    expect(existsSync(project), '原路径不该被重建成空壳').toBe(false)
    // 本机槽位照常存：刷新页面（同一份本机数据）仍是两张图
    // ---- 重新选择文件夹：浏览器版目录浏览器里输入新位置 ----
    await choose.click()
    const input = page.locator('[data-dir-browser-path]')
    // 从原位置的上一级开始找：改名后的文件夹就在列表里
    await expect(page.getByRole('dialog').getByText('proj-renamed', { exact: true })).toBeVisible({ timeout: 30_000 })
    await input.fill(renamed)
    await input.press('Enter')
    await page.locator('[data-dir-browser-confirm]').click()
    await expect(page.locator('[data-object-id]')).toHaveCount(2, { timeout: 30_000 })
    await expect(choose).toHaveCount(0, { timeout: 30_000 })
    // 内容带过去了：新位置里的工作副本是两张图，原路径依旧不存在
    await expect.poll(() => objectCount(renamed, layoutDirs(renamed)[0]), { timeout: 30_000 }).toBe(2)
    if (existsSync(project)) throw new Error('原路径被重建：' + JSON.stringify(readdirSync(project, { recursive: true })))
  } finally {
    for (const s of started) await s.stop().catch(() => undefined)
    rmSync(root, { recursive: true, force: true })
  }
})
