import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test, waitForDocumentReady } from './fixtures'
import { chooseOriginFile } from './origin'

// 打开 Origin 工程时的三句核对提示：走真实导入接口，从选文件到界面出字。
// 没有原样能触发的真样本时改工程文件里的一个字节（偏移与取值写在这里）。
const fixtures = path.resolve(import.meta.dirname, '../../tests/fixtures/origin')
const cases: { name: string; file: string; byte?: [offset: number, value: number]; said: Record<string, string> }[] = [
  {
    name: 'ball-symbols', file: 'originlab/glStackedLineSymb.opju',
    said: { 'zh-CN': '{name} 的部分符号以简化样式显示，请核对。', 'en-US': 'Some symbols in {name} are shown in a simplified style.' },
  },
  {
    // 节点形状记录（圆 = 2）改成别的形状
    name: 'network-node-shape', file: 'originlab/CorrelationNetwork.opju', byte: [89218, 3],
    said: { 'zh-CN': '{name} 的部分符号以简化样式显示，请核对。', 'en-US': 'Some symbols in {name} are shown in a simplified style.' },
  },
  {
    // 一条曲线记录的结束字节改坏，叠放次序读不出
    name: 'plot-order', file: 'iris.opju', byte: [38105, 1],
    said: { 'zh-CN': '{name} 的图形叠放次序可能与 Origin 不同，请核对。', 'en-US': 'The stacking order of plots in {name} may differ from Origin.' },
  },
  {
    // 均值参考线的记录改坏
    name: 'reference-lines', file: 'originlab/MeanRef.opju', byte: [52276, 255],
    said: { 'zh-CN': '{name} 的参考线未能读取，请在 Origin 中查看。', 'en-US': 'Reference lines in {name} could not be read. View them in Origin.' },
  },
]

for (const c of cases) for (const locale of ['zh-CN', 'en-US']) {
  test(`opening ${c.name} says what to check (${locale})`, async ({ browser, app }) => {
    test.setTimeout(240_000)
    const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-notices-'))
    const picked = mkdtempSync(path.join(os.tmpdir(), 'tavotto-notices-file-'))
    const instance = await app({ figures: project })
    const context = await browser.newContext({ locale, viewport: { width: 1360, height: 840 }, deviceScaleFactor: 2 })
    const page = await context.newPage()
    try {
      await page.goto(instance.baseURL)
      await waitForDocumentReady(page)
      const bytes = readFileSync(path.join(fixtures, c.file))
      if (c.byte) bytes[c.byte[0]] = c.byte[1]
      const file = path.join(picked, path.basename(c.file))
      writeFileSync(file, bytes)
      const imported = page.waitForResponse(r => new URL(r.url()).pathname === '/api/assets/import', { timeout: 120_000 })
      await chooseOriginFile(page, file)
      await expect.poll(async () => (await imported).status(), { timeout: 120_000 }).toBeLessThan(500)
      const sentence = new RegExp(c.said[locale].replace(/[.]/g, '\\.').replace('{name}', '\\S+?'))
      const toast = page.locator('[data-toast-layout][data-state="open"]', { hasText: sentence }).first()
      await expect(toast).toBeVisible({ timeout: 120_000 })
      // 几秒后自己收起：停在上面把计时停住
      await toast.hover()
      if (process.env.SHOTS) {
        const hint = page.locator('[data-toast-layout]', { hasText: /连接源脚本后|source script/ }).filter({ hasNotText: sentence })
        if (await hint.count()) await hint.first().getByRole('button').last().click()
        await toast.hover()
        await page.waitForTimeout(900)
        const box = (await toast.boundingBox())!
        await page.screenshot({ path: path.join(process.env.SHOTS, `card-${c.name}-${locale}.png`), clip: { x: box.x - 8, y: box.y - 8, width: box.width + 16, height: box.height + 16 } })
      }
    } finally {
      await context.close()
      await instance.stop()
      rmSync(project, { recursive: true, force: true })
      rmSync(picked, { recursive: true, force: true })
    }
  })
}
