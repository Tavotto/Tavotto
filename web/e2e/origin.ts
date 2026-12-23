import type { Page } from '@playwright/test'
import path from 'node:path'
import { expect } from './fixtures'

/** Origin items live in the 「Origin 集成」 submenu of the document menu. */
export async function openOriginMenu(page: Page) {
  await page.locator('[data-document-menu]').click()
  await page.locator('[data-origin-menu]').click()
}

// Reopening keeps the original on the canvas. Its exact image cannot prove
// that the newly imported panel has rendered. Allow page/layer choices in between.
export async function chooseOriginFile(page: Page, file: string, graph?: string) {
  const panels = '[data-canvas-stage] [data-object-id]'
  const exclude = await page.locator(panels).evaluateAll(nodes => nodes
    .map(node => `:not([data-object-id="${CSS.escape(node.getAttribute('data-object-id')!)}"])`)
    .join(''))
  const added = page.locator(`${panels}${exclude}:visible`)
  const stem = path.basename(file, '.opju')
  await openOriginMenu(page)
  const choosing = page.waitForEvent('filechooser')
  await page.getByRole('menuitem', { name: /打开 Origin 图|Open Origin graph/ }).click()
  const render = page.waitForResponse(response => {
    const request = response.request()
    if (request.method() !== 'POST' || new URL(request.url()).pathname !== '/api/engine/render') return false
    const id = request.postDataJSON()?.id
    if (graph) return id === `${stem} - ${graph}.svg`
    return id === `${stem}.svg` || id?.startsWith(`${stem} - `)
  })
  await (await choosing).setFiles(file)
  return async () => {
    const response = await render
    expect(response.status(), stem).toBe(200)
    await expect(added).toHaveCount(1, { timeout: 60_000 })
    await expect(added.locator('[data-display="exact"]')).toBeVisible({ timeout: 60_000 })
    await expect(added.locator('[data-panel-badge="busy"], [data-panel-badge="error"]')).toHaveCount(0)
    return response
  }
}

export async function openOrigin(page: Page, file: string, graph?: string) {
  const waitForPanel = await chooseOriginFile(page, file, graph)
  if (graph) await page.getByRole('dialog').getByRole('button', { name: graph, exact: true }).click()
  return (await waitForPanel()).json()
}

export async function saveOriginCopy(page: Page, allPages?: { screenshot: string }) {
  await openOriginMenu(page)
  const saving = page.waitForResponse(r => new URL(r.url()).pathname === '/api/assets/origin-copy')
  const command = page.locator(allPages ? '[data-save-origin-pages]' : '[data-save-origin-copy]')
  if (allPages) {
    await expect(command).toBeEnabled({ timeout: 60_000 })
    await page.screenshot({ path: allPages.screenshot })
  }
  await command.click({ timeout: 60_000 })
  return saving
}
