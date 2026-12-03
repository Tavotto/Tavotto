/**
 * 数据页的「反馈绘图问题」入口（ADR 0231 一期）：后端开关（能力字段 `data_feedback_available`）与「发送问题反馈」都开着才出现；
 * 点它只打开现有的发送确认框，不预选任何东西。接口全 mock，不发网络请求。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { i18n } from '@/i18n'
import { fetchAiCapabilities } from '@/lib/api'
import { useAiStore } from '@/store/aiStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { DataFeedbackLink, INLINE_TEXT_BUTTON } from './DataFeedbackLink'
import { resetDataFeedbackProbe } from './useDataFeedbackAvailable'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchAiCapabilities: vi.fn(),
}))

let root: Root
let host: HTMLDivElement
const caps = vi.mocked(fetchAiCapabilities)
const q = () => host.querySelector<HTMLButtonElement>('[data-studio-feedback]')
const flush = () => act(async () => { await Promise.resolve() })

beforeEach(() => {
  resetDataFeedbackProbe()
  useAiStore.setState({ caps: null })
  useDiagSendStore.setState({ capability: { enabled: true } as never, open: false })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.clearAllMocks()
})

const mount = async () => {
  await act(async () => root.render(<DataFeedbackLink />))
  await flush()
}

describe('DataFeedbackLink', () => {
  it('开关开着：出现一个行内文字按钮，文案是已登记的那句；点击只打开发送确认框', async () => {
    caps.mockResolvedValue({ data_feedback_available: true } as never)
    await mount()
    expect(q()?.textContent).toBe(i18n.t('dataFigureV2.feedback.entry', { ns: 'ai' }))
    expect(useDiagSendStore.getState().open).toBe(false)
    await act(async () => q()!.click())
    expect(useDiagSendStore.getState().open).toBe(true)
  })

  it('反证：后端开关关着 / 字段缺失（老后端）/ 读不到能力：都不出现', async () => {
    for (const reply of [{ data_feedback_available: false }, {}, null]) {
      resetDataFeedbackProbe()
      caps.mockResolvedValue(reply as never)
      await mount()
      expect(q(), JSON.stringify(reply)).toBeNull()
    }
    resetDataFeedbackProbe()
    caps.mockRejectedValue(new Error('offline'))
    await mount()
    expect(q()).toBeNull()
  })

  it('反证：「发送问题反馈」被关掉时不出现（那是用户自己关的）', async () => {
    useDiagSendStore.setState({ capability: null })
    caps.mockResolvedValue({ data_feedback_available: true } as never)
    await mount()
    expect(q()).toBeNull()
  })

  it('助手面板已经探测过：直接用它的结果，不再多问一次', async () => {
    useAiStore.setState({ caps: { data_feedback_available: true } as never })
    await mount()
    expect(q()).not.toBeNull()
    expect(caps).not.toHaveBeenCalled()
  })

  it('入口不带手型光标与底色块 / 左竖线（行内文字按钮）', async () => {
    caps.mockResolvedValue({ data_feedback_available: true } as never)
    await mount()
    const cls = q()!.className
    expect(cls).not.toMatch(/cursor-pointer|border-l|bg-warn|bg-amber|bg-yellow/)
  })

  it('与「仍然绘图」共用同一组行内按钮 class（不换行、不被挤走）；结果行右端的 flush 才带 -mr-2.5', async () => {
    caps.mockResolvedValue({ data_feedback_available: true } as never)
    await mount()
    const cls = q()!.className.split(/\s+/)
    for (const c of INLINE_TEXT_BUTTON.split(/\s+/)) expect(cls).toContain(c)
    expect(INLINE_TEXT_BUTTON).toMatch(/whitespace-nowrap/)
    expect(cls).not.toContain('-mr-2.5')
    await act(async () => root.render(<DataFeedbackLink flush />))
    expect(q()!.className.split(/\s+/)).toContain('-mr-2.5')
  })
})
