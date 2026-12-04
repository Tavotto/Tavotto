/**
 * 附件项被体积上限整份移除时窗口里的句子（ADR 0231 二期后续）。
 *
 * 判据的主语：**窗口里出现了哪几句**——整份取舍的类别（`whole`）被移除只由「附加内容太大，这次没能附上」表达，
 * 不再同时列进「已按优先级截短：…」；真被截短的类别照旧列出；没有 `whole` 的引擎回包（老引擎）行为不变。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  prepareDiagSend: vi.fn(),
  startDiagSend: vi.fn(),
  fetchDiagSendStatus: vi.fn(),
  cancelDiagSend: vi.fn(),
  discardDiagSend: vi.fn(),
  fetchDiagSendBundle: vi.fn(),
}))
vi.mock('./diagnosticsSave', () => ({ saveDiagnosticsZip: vi.fn(), stampForFilename: () => '20260101-000000' }))

import { discardDiagSend, prepareDiagSend, type DiagDataContext, type DiagSendCapability, type DiagSendPrepared } from '@/lib/api'
import { t } from '@/i18n'
import { setCurrentProjectId } from '@/lib/session'
import { useDiagSendStore } from '@/store/diagSendStore'
import enDialogs from '@/i18n/locales/en-US/dialogs.json'
import zhDialogs from '@/i18n/locales/zh-CN/dialogs.json'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { DiagnosticsSendDialog } from './DiagnosticsSendDialog'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as never

const prepareMock = vi.mocked(prepareDiagSend)
const ds = (key: string, v?: Record<string, unknown>) => t(`settings.diagnostics.send.${key}`, { ns: 'dialogs', ...(v ?? {}) })

const CAP: DiagSendCapability = { enabled: true, max_bytes: 64 * 1024 * 1024, note_max_chars: 1000, retention_days: 30, categories: ['other'] }
const BASE: DiagSendPrepared = {
  id: 'pid-1',
  size: 20480,
  sha256: 'a'.repeat(64),
  schema: 21,
  max_bytes: CAP.max_bytes!,
  too_large: false,
  entries: [{ name: 'report.json', kind: 'environment' }],
  options: { source: false, crash_reports: false, corrupt_sessions: false, prepare_log: false, data_files: false },
}
const withAttach = (attach: DiagSendPrepared['attach'], options: Partial<NonNullable<DiagSendPrepared['options']>> = {}, extra: Partial<DiagSendPrepared> = {}): DiagSendPrepared => ({
  ...BASE,
  attach,
  options: { ...BASE.options!, ...options },
  ...extra,
})
const CTX: DiagDataContext = { table: 'data/t.csv' }

let host: HTMLDivElement
let root: Root

async function mount(prepared: DiagSendPrepared, ctx: DiagDataContext | null = CTX, pj: string | null = 'P1') {
  setCurrentProjectId(pj)
  useDiagSendStore.setState({ dataContext: ctx ? { pj, ctx } : null })
  prepareMock.mockResolvedValue(prepared)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <DiagnosticsSendDialog open onOpenChange={() => {}} capability={CAP} />
      </TooltipProvider>,
    )
  })
  await act(async () => {})
}

const q = <T extends Element = HTMLElement>(sel: string): T | null => {
  // 单例控件：至多一个（多渲染出一份时用例应当红，而不是悄悄取第一个）；没有则 null
  const all = document.body.querySelectorAll<T>(sel)
  expect(all.length).toBeLessThanOrEqual(1)
  return all.length ? all[0] : null
}
const box = (key: string) => q<HTMLInputElement>(`[data-diag-send-extra="${key}"]`)
const click = async (el: Element | null) => {
  expect(el).not.toBeNull()
  await act(async () => {
    ;(el as HTMLElement).click()
  })
}
const tick = async (ms = 400) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: false })
  prepareMock.mockReset()
  vi.mocked(discardDiagSend).mockResolvedValue({ ok: true })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useDiagSendStore.setState({ dataContext: null, open: false })
  setCurrentProjectId(null)
  vi.useRealTimers()
})


const cutRow = (kind: string, whole = false) => ({ kind, original_bytes: 900, kept_bytes: whole ? 0 : 400, ...(whole ? { whole: true as const } : {}) })
const lostOf = (truncated: NonNullable<DiagSendPrepared['truncated']>) =>
  withAttach({ data_files: 'ok', prepare_log: false }, { data_files: false }, { id: 'pid-2', truncated })

async function tickWith(second: DiagSendPrepared) {
  await mount(withAttach({ data_files: 'ok', prepare_log: false }))
  prepareMock.mockResolvedValue(second)
  await click(box('data_files'))
  await tick()
}

describe('数据文件被整份移除：不再说「截短」', () => {
  it('只有数据文件被整份移除：只有「太大」那句，「已按优先级截短」整行不出现', async () => {
    await tickWith(lostOf([cutRow('data_files', true)]))
    expect(q('[data-diag-send-options-lost]')!.textContent).toBe(ds('optionsLost'))
    expect(q('[data-diag-send-truncated]')).toBeNull()
  })

  it('同时还有别的类别被截短：那一行只列别的类别', async () => {
    await tickWith(lostOf([cutRow('data_files', true), cutRow('source')]))
    expect(q('[data-diag-send-options-lost]')!.textContent).toBe(ds('optionsLost'))
    const line = q('[data-diag-send-truncated]')!.textContent
    expect(line).toBe(ds('truncated', { kinds: ds('short.source') }))
    expect(line).not.toContain(ds('short.data_files'))
  })

  it('没有整份取舍的类别：截短那一行照旧（含不带 whole 的老回包）', async () => {
    await mount(withAttach({ data_files: 'ok', prepare_log: false }, {}, { truncated: [cutRow('source'), cutRow('console')] }))
    expect(q('[data-diag-send-truncated]')!.textContent).toBe(ds('truncated', { kinds: [ds('short.source'), ds('short.console')].join(ds('listSeparator')) }))
    expect(q('[data-diag-send-options-lost]')).toBeNull()
  })
})
