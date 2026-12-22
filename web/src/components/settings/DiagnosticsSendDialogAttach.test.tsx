/**
 * 「发送问题反馈」窗口里数据页入口才有的两个可选附件（ADR 0231 二期）：「数据文件」与「与 AI 的对话和整理脚本」。
 *
 * 判据的主语：**窗口里出现了什么、备包请求带了什么**——没有表上下文的入口（设置 / 反馈卡 / 联系作者）打开的窗口两项都不出现、
 * 请求与以前逐字相同；有上下文时两项默认不勾、不进「全选」、勾选才进请求；说明句与不可选句是维护者 2026-12-04 批准的原文。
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

describe('没有表上下文的入口：两项都不出现，请求与以前逐字相同', () => {
  it('没有上下文：即使引擎回了 attach 也不画两项；备包只发三个参数、选项只有原来的三项', async () => {
    await mount(withAttach({ data_files: 'ok', prepare_log: true }), null)
    expect(box('data_files')).toBeNull()
    expect(box('prepare_log')).toBeNull()
    expect(prepareMock).toHaveBeenCalledTimes(1)
    expect(prepareMock.mock.calls[0]).toHaveLength(3)
    expect(prepareMock.mock.calls[0][1]).toEqual({ source: false, crash_reports: false, corrupt_sessions: false })
  })

  it('上下文属于别的项目（点击之后项目换了）：不采用', async () => {
    useDiagSendStore.setState({ dataContext: { pj: 'OLD', ctx: CTX } })
    setCurrentProjectId('NEW')
    prepareMock.mockResolvedValue(withAttach({ data_files: 'ok', prepare_log: true }))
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
    expect(box('data_files')).toBeNull()
    expect(prepareMock.mock.calls[0]).toHaveLength(3)
  })

  it('store：普通打开 / 带说明打开 / 关窗都清掉表上下文；只有 openForData 才带', () => {
    const s = useDiagSendStore.getState()
    s.openForData('P1', CTX)
    expect(useDiagSendStore.getState().dataContext).toEqual({ pj: 'P1', ctx: CTX })
    useDiagSendStore.getState().setOpen(true)
    expect(useDiagSendStore.getState().dataContext).toBeNull()
    useDiagSendStore.getState().openForData('P1', CTX)
    useDiagSendStore.getState().openWithNote('x')
    expect(useDiagSendStore.getState().dataContext).toBeNull()
    useDiagSendStore.getState().openForData('P1', CTX)
    useDiagSendStore.getState().setOpen(false)
    expect(useDiagSendStore.getState().dataContext).toBeNull()
  })
})

describe('带表上下文：两项默认不勾，勾选才进请求', () => {
  it('首次备包带上下文与五项选项（全 false）；两项出现在三项之后，选项名是批准的原文', async () => {
    await mount(withAttach({ data_files: 'ok', prepare_log: true }))
    expect(prepareMock.mock.calls[0][3]).toEqual(CTX)
    expect(prepareMock.mock.calls[0][1]).toEqual({
      source: false,
      crash_reports: false,
      corrupt_sessions: false,
      prepare_log: false,
      data_files: false,
    })
    const keys = [...document.body.querySelectorAll('[data-diag-send-extra]')].map((e) => e.getAttribute('data-diag-send-extra'))
    expect(keys).toEqual(['source', 'crash_reports', 'corrupt_sessions', 'prepare_log', 'data_files'])
    expect(box('prepare_log')!.checked).toBe(false)
    expect(box('data_files')!.checked).toBe(false)
    const label = (k: string) => box(k)!.closest('label')!.querySelector('span.flex-col > span')!.textContent
    expect(label('prepare_log')).toBe('与 AI 的对话和整理脚本')
    expect(label('data_files')).toBe('数据文件')
  })

  it('「全选」只作用于原来的三项，不含这两项；再点「全不选」也不碰它们', async () => {
    await mount(withAttach({ data_files: 'ok', prepare_log: true }))
    prepareMock.mockResolvedValue(withAttach({ data_files: 'ok', prepare_log: true }, { source: true, crash_reports: true, corrupt_sessions: true }))
    await click(q('[data-diag-send-extras-all]'))
    expect(box('source')!.checked && box('crash_reports')!.checked && box('corrupt_sessions')!.checked).toBe(true)
    expect(box('prepare_log')!.checked).toBe(false)
    expect(box('data_files')!.checked).toBe(false)
    await tick()
    expect(prepareMock.mock.calls.at(-1)![1]).toMatchObject({ source: true, prepare_log: false, data_files: false })
  })

  it('勾「数据文件」：重新备包的选项里它为真；其下方出现批准的说明句；副标题换成「及你勾选的额外内容」', async () => {
    await mount(withAttach({ data_files: 'ok', prepare_log: false }))
    expect(box('prepare_log')).toBeNull() // 整理会话不在：该项不出现
    expect(q('[data-diag-send-extra-hint="data_files"]')).toBeNull()
    prepareMock.mockResolvedValue(withAttach({ data_files: 'ok', prepare_log: false }, { data_files: true }, { id: 'pid-2' }))
    await click(box('data_files'))
    expect(box('data_files')!.checked).toBe(true)
    await tick()
    expect(prepareMock.mock.calls.at(-1)![1]).toMatchObject({ data_files: true, prepare_log: false })
    expect(q('[data-diag-send-extra-hint="data_files"]')!.textContent).toBe(
      '所附数据文件将由维护者长期保存，仅用于复现问题与内部测试，不会公开，也不会发送给任何 AI 服务；可来信要求删除。',
    )
    expect(q('[data-diag-send-sentence]')!.textContent).toBe(ds('sentenceExtras'))
  })

  it('整理对话与脚本：勾上不出说明句（没有批准的文案）', async () => {
    await mount(withAttach({ data_files: 'none', prepare_log: true }))
    expect(box('data_files')).toBeNull()
    prepareMock.mockResolvedValue(withAttach({ data_files: 'none', prepare_log: true }, { prepare_log: true }, { id: 'pid-2' }))
    await click(box('prepare_log'))
    await tick()
    expect(box('prepare_log')!.checked).toBe(true)
    expect(q('[data-diag-send-extra-hint="prepare_log"]')).toBeNull()
  })

  it('超过 32 MB：该项显示为不可选，旁边是批准的那句；点它没有反应', async () => {
    await mount(withAttach({ data_files: 'too_large', prepare_log: false }))
    expect(box('data_files')!.disabled).toBe(true)
    expect(q('[data-diag-send-extra-disabled="data_files"]')!.textContent).toBe('文件超过 32 MB，无法附上。')
    const calls = prepareMock.mock.calls.length
    await click(box('data_files'))
    await tick()
    expect(box('data_files')!.checked).toBe(false)
    expect(prepareMock.mock.calls.length).toBe(calls)
  })

  it('勾了却被体积上限整份移除：沿用「附加内容太大，这次没能附上」；没有被移除（核对没过）则不出这句', async () => {
    await mount(withAttach({ data_files: 'ok', prepare_log: false }))
    prepareMock.mockResolvedValue(
      withAttach({ data_files: 'ok', prepare_log: false }, { data_files: false }, { id: 'pid-2', truncated: [{ kind: 'data_files', original_bytes: 9, kept_bytes: 0 }] }),
    )
    await click(box('data_files'))
    await tick()
    expect(q('[data-diag-send-options-lost]')!.textContent).toBe(ds('optionsLost'))
    expect(box('data_files')!.checked).toBe(false)
    // 核对没过（引擎没附、也没说被截）：该项消失，不出任何句子
    prepareMock.mockResolvedValue(withAttach({ data_files: 'none', prepare_log: false }, { data_files: false }, { id: 'pid-3' }))
    await click(box('data_files'))
    await tick()
    expect(box('data_files')).toBeNull()
    expect(q('[data-diag-send-options-lost]')).toBeNull()
  })
})

describe('文案：批准的原文逐字（zh-CN）与同源', () => {
  const zh = (zhDialogs as any).settings.diagnostics.send
  const en = (enDialogs as any).settings.diagnostics.send
  it('zh-CN 逐字', () => {
    expect(zh.extra.prepare_log).toBe('与 AI 的对话和整理脚本')
    expect(zh.extra.data_files).toBe('数据文件')
    expect(zh.extraHint.data_files).toBe('所附数据文件将由维护者长期保存，仅用于复现问题与内部测试，不会公开，也不会发送给任何 AI 服务；可来信要求删除。')
    expect(zh.dataFilesTooLarge).toBe('文件超过 32 MB，无法附上。')
    expect(zh.kind.detail_prepare_log).toBe('与 AI 的对话和整理脚本（你勾选了）')
    expect(zh.kind.detail_data_files).toBe('数据文件（你勾选了；将长期保存，仅用于复现问题与内部测试）')
    expect(zh.short.prepare_log).toBe('与 AI 的对话和整理脚本')
    expect(zh.short.data_files).toBe('数据文件')
  })
  it('未批准的句子没有被加进来（风险句、体积超预算句）', () => {
    for (const d of [zh, en]) {
      expect(Object.keys(d.extraHint)).not.toContain('prepare_log')
      expect(JSON.stringify(d)).not.toMatch(/报告体积超过上限，数据文件未附上|请勿勾选含个人信息的数据|脱敏不能保证抹净/)
    }
  })
  it('en-US 有同样的键（不比 zh-CN 少）', () => {
    for (const k of ['prepare_log', 'data_files']) {
      expect(en.extra[k]).toBeTruthy()
      expect(en.short[k]).toBeTruthy()
    }
    for (const k of ['detail_prepare_log', 'detail_data_files']) expect(en.kind[k]).toBeTruthy()
    expect(en.extraHint.data_files).toBeTruthy()
    expect(en.dataFilesTooLarge).toBeTruthy()
  })
  it('两个附件名与引擎的 OPTION_KEYS / ENTRY_KINDS 同源', () => {
    const py = readFileSync(resolve(__dirname, '../../../../src/tavotto/engine/diagsend.py'), 'utf-8')
    expect(py).toContain('"optional-prepare-log.zip": "detail_prepare_log"')
    expect(py).toContain('"optional-data.zip": "detail_data_files"')
  })
})
