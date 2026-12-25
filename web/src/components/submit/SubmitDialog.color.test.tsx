/** 投稿核对的 CMYK（ADR 0256）：起步页「色彩」那一行何时出现，结果页与已保存页那一行写什么 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { SubmissionCheckRequirement } from '@/lib/api'
import { judgeSavedColorRows } from '@/lib/journalColors'
import { useDocumentStore } from '@/store/documentStore'
import { openSubmitDialog, useSubmitStore } from '@/store/submissionCheckActions'
import { useSubmitSaveStore } from '@/store/submissionSaveActions'
import { emptyProject } from '@/types/document'
import { SubmitDialog } from './SubmitDialog'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let container: HTMLDivElement
let root: Root

beforeEach(async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => Response.json({}))
  document.body.innerHTML = ''
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_submit_color')
  openSubmitDialog()
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => root.render(<TooltipProvider><SubmitDialog /></TooltipProvider>))
})

afterEach(async () => {
  await act(async () => root.unmount())
  container.remove()
  vi.restoreAllMocks()
})

const text = () => document.body.textContent ?? ''
const colorRow = () => document.querySelector('[data-submit-color]')

it('只收 CMYK 的刊才有「色彩」一行，存 PNG 时收起', async () => {
  await act(async () => (document.querySelector('[data-submit-files] button') as HTMLElement).click())
  expect(document.querySelector('[data-submit-files]')!.textContent).toContain('格式')
  expect(colorRow()).toBeNull()
  await act(async () => useSubmitSaveStore.setState({ cmykOnly: true, format: 'pdf' }))
  expect(colorRow()!.textContent).toBe('色彩CMYKRGB')
  await act(async () => useSubmitSaveStore.setState({ format: 'png' }))
  expect(colorRow()).toBeNull()
})

it('结果页写保存时转；存完仍是 RGB 时点名，看过了也照写', async () => {
  const req: SubmissionCheckRequirement = {
    id: 'v2:c', aliases: [], check: null, relation: 'in', value: ['CMYK'], unit: null, strength: 'required', stage: 'any',
    source_state: 'confirm', state: 'confirm', conditions: {}, color_mode: 'cmyk', per_canvas: [],
    origin: { catalog: 'v2', subject: 'color_mode', fact_id: 'a', quote: 'q', link: 'https://example.invalid' },
  }
  await act(async () =>
    useSubmitStore.setState({
      journal: { id: 'x', label: 'X', binding: { id: 'journal-base-v1' } },
      phase: 'result',
      canvases: [{ id: 'c1', name: '图', fromW: 89 }],
      requirements: [req],
      done: {},
    }),
  )
  const row = () => document.querySelector('[data-submit-req="v2:c"]')!.textContent
  expect(row()).toContain('保存时自动转换，颜色略有变化')
  expect(row()).not.toContain('需另行转为 CMYK')
  const files = [{ canvasId: 'c1', name: 'Figure 1.pdf', status: 'done' as const, manifest: null, mm: null, colorSpace: 'rgb' as const }]
  await act(async () =>
    useSubmitStore.setState((s) => ({ requirements: judgeSavedColorRows(s.requirements, files), done: { 'v2:c': 'acked' } })),
  )
  expect(row()).toContain('未能转为 CMYK')
  await act(async () => useSubmitSaveStore.setState({ view: 'saved', files, folder: '/tmp/out' }))
  expect(document.querySelector('[data-submit-not-met]')!.textContent).toContain('未能转为 CMYK')
  expect(text()).not.toContain('符合 · 颜色略有变化')
})
