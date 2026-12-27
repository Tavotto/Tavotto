import { isDeepStrictEqual } from 'node:util'
import type { Page, Request } from '@playwright/test'
import { expect } from './fixtures'
import { responseAfterNavigation } from './responseAfterNavigation'

/** Listen before the last edit. A save from a prior undo or an unpaired
 * first write cannot stand in for the saved figure we will reopen. */
export async function saveFigureAfter(page: Page, id: string, act: () => Promise<void>) {
  let render: Request | undefined
  let write: Request | undefined
  const watch = (req: Request) => {
    const path = new URL(req.url()).pathname
    if (path === '/api/engine/render' && req.method() === 'POST' && req.postDataJSON().id === id) render = req
    if (path.startsWith('/api/autosave/') && req.method() === 'PUT') write = req
  }
  page.on('request', watch)
  try {
    await act()
    const latest = async () => {
      const request = write
      if (!request) return
      const response = await request.response()
      if (!response?.ok()) return
      const panel = request.postDataJSON().canvases[0].objects[0]
      const ref = (await response.json()).figure_snapshots?.[panel.id]
      if (request !== write || panel.fileId !== id || ref?.sourceId !== id || !/^[a-f0-9]{64}$/.test(ref.snapshotId)) return
      // A preceding drag's timer may fire *during* this drag. Undo/redo can also reuse a cached render.
      if (render && !isDeepStrictEqual(panel.overrides, render.postDataJSON().patches)) return
      return { request, ref }
    }
    let saved: Awaited<ReturnType<typeof latest>>
    await expect.poll(async () => {
      saved = await latest()
      return !!saved
    }, { timeout: 60_000, message: '等待最后一次编辑的自动保存和归档完成' }).toBe(true)
    return saved!
  } finally {
    page.off('request', watch)
  }
}

/** The single saved figure has two observable phases. No execution before the
 * user enters the editor. Prove the mounted image came from that archive.
 * `open` must navigate the page: only the new document's preview read counts. */
export async function reopenSavedFigure(page: Page, saved: Awaited<ReturnType<typeof saveFigureAfter>>, open: () => Promise<unknown>) {
  const id = saved.ref.sourceId
  const requests: string[] = []
  const watch = (request: Request) => {
    if (new URL(request.url()).pathname === '/api/engine/render') requests.push(request.method())
  }
  page.on('request', watch)
  try {
    const response = await responseAfterNavigation(page, request =>
      new URL(request.url()).pathname === '/api/figure-preview' &&
      request.method() === 'POST' && request.postDataJSON().id === id, open)
    expect(response.status()).toBe(200)
    const input = response.request().postDataJSON()
    const archive = await response.json()
    expect(archive.preview_source).toBe('figure_snapshot')
    expect(input.figure_snapshot).toEqual(saved.ref)
    expect(archive.figure_snapshot).toEqual(input.figure_snapshot)
    expect(input.figure_snapshot.sourceId).toBe(id)
    expect(input.figure_snapshot.snapshotId).toMatch(/^[a-f0-9]{64}$/)
    expect(archive.svg).toContain('<svg')
    const panel = page.locator('[data-canvas-stage] [data-object-id]')
    await expect(panel).toHaveCount(1, { timeout: 60_000 })
    await expect(panel).toBeVisible()
    await expect.poll(() => panel.evaluate(async (root, expected: string) => {
      const visible = [...root.querySelectorAll('img')].filter(el =>
        el.currentSrc.startsWith('blob:') && el.complete && el.naturalWidth > 0 && el.naturalHeight > 0 &&
        el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }))
      if (visible.length !== 1) return false
      const image = visible[0]
      const src = image.currentSrc
      try {
        const text = await (await fetch(src)).text()
        return image.isConnected && image.currentSrc === src && text === expected
      } catch { return false }
    }, archive.svg), { timeout: 60_000, message: 'mounted archive must be the exact saved SVG' }).toBe(true)
    expect(requests, 'reopen must not run the script before editing').toEqual([])
    return { panel, input }
  } finally {
    page.off('request', watch)
  }
}
