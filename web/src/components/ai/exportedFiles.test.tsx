/** 助手导出之后：文件名与位置由后端事实写出，问题数与「未保存改动不在其中」照实说。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it } from 'vitest'

import { t } from '@/i18n'
import type { AiExport } from '@/lib/api'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ExportedFiles } from './ExportedFiles'
import { markExportedWhileUnsaved } from './exportNotes'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const ai = (k: string, v?: Record<string, unknown>) => t(k, { ns: 'ai', ...(v ?? {}) })
const record = (over: Partial<AiExport> = {}): AiExport => ({
  dir: '/p/figures/tavottofile/export',
  files: ['a.pdf'],
  failed: [],
  errors: 0,
  warnings: 0,
  not_verifiable: 0,
  ...over,
})

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})
const show = (sessionId: string, exports: AiExport[]) =>
  act(() => root.render(<TooltipProvider><ExportedFiles sessionId={sessionId} exports={exports} /></TooltipProvider>))

it('写出文件名与全路径；没问题、没有未保存改动时不多说', () => {
  show('clean', [record()])
  expect(host.textContent).toContain(ai('exported.files', { files: 'a.pdf' }))
  expect(host.querySelector('[title="/p/figures/tavottofile/export"]')).not.toBeNull()
  expect(host.textContent).not.toContain(ai('exported.issues', { count: 0 }))
  expect(host.querySelector('[data-ai-export-unsaved]')).toBeNull()
})

it('检查问题、失败的格式、未保存改动都照实说', () => {
  markExportedWhileUnsaved('dirty')
  show('dirty', [record({ errors: 1, warnings: 1, not_verifiable: 1, failed: ['svg'] })])
  expect(host.textContent).toContain(ai('exported.issues', { count: 3 }))
  expect(host.textContent).toContain(ai('exported.failed', { formats: 'SVG' }))
  expect(host.querySelector('[data-ai-export-unsaved]')?.textContent).toBe(ai('exported.unsaved'))
})
