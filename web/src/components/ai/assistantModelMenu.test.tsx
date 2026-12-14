/**
 * 输入框下的模型菜单（「AI 与模型」弹层）：选中型号就收起、按 Esc 收起、收起后焦点回到输入框（#2900）；
 * 开关一次菜单之后输入并单击发送，一次点击就发出（#2899）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import '@/hooks/useServerEvents'
import { aiRun, ApiError, createChangePlan, fetchAiRequest, fetchAiSession } from '@/lib/api'
import { __resetWriteStampForTests } from '@/lib/aiDraft'
import { createDraftBackend } from '@/test/aiDraftBackend'
import { setCurrentProjectId } from '@/lib/session'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { connectCapsOf, connection } from '@/components/settings/testCaps'
import { useAiStore } from '@/store/aiStore'
import { useChangePlanStore } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiRun: vi.fn(),
  fetchAiRequest: vi.fn(),
  fetchAiSession: vi.fn(),
  createChangePlan: vi.fn(),
}))

Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const DS = connection('p_ds', {
  vendor: 'deepseek', label: 'DeepSeek', logo: 'deepseek',
  models: ['ds-chat', 'ds-reason'], default_model: 'ds-chat',
})

let root: Root | null = null
let host: HTMLDivElement
let be: ReturnType<typeof createDraftBackend>

const settle = async () => {
  for (let i = 0; i < 20; i++) await act(async () => Promise.resolve())
}
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root!.render(<TooltipProvider><AssistantPanel /></TooltipProvider>))
  await settle()
}
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)
const input = () => q<HTMLTextAreaElement>('[data-ai-input]')!
const pill = () => q<HTMLElement>('[data-ai-pill="model"]')!
const menu = () => document.body.querySelector<HTMLElement>('[data-popover]')
const openMenu = async () => {
  await act(async () => {
    pill().dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerType: 'mouse' }))
    pill().click()
  })
  await settle()
}
const typeText = async (text: string) => {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(input(), text)
    input().dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const pick = async (model: string) => {
  const item = document.body.querySelector<HTMLElement>(`[data-ai-model-item="${model}"]`)!
  await act(async () => item.click())
  await settle()
}
const panelOf = (): PanelObject =>
  ({
    id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75,
    fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 100, nativeH: 75,
    name: 'Fig1.pdf', script: 'p1.py', overrides: [],
  }) as unknown as PanelObject

beforeEach(async () => {
  __resetWriteStampForTests()
  be = createDraftBackend()
  globalThis.fetch = (async (url: unknown, init?: RequestInit) => be.handle(String(url), init) ?? new Response('{}')) as typeof fetch
  localStorage.clear()
  setCurrentProjectId('pa')
  vi.mocked(aiRun).mockReset().mockResolvedValue({ session: 's-1', script: 'p1.py' })
  vi.mocked(fetchAiRequest).mockReset().mockRejectedValue(new TypeError('down'))
  vi.mocked(fetchAiSession).mockReset().mockRejectedValue(new ApiError('nf', 404, {}))
  vi.mocked(createChangePlan).mockReset().mockRejectedValue(new TypeError('off'))
  useChangePlanStore.getState().clear()
  useUiStore.setState({ status: null, confirm: null, elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({
    sessions: [], submissions: {}, scope: 'figure',
    caps: connectCapsOf([DS], { change_plan_enabled: false }), agent: null, connection: 'p_ds', models: {}, efforts: {},
  })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_ai_model_menu')
  useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [panelOf()] } }) as never)
  useSelectionStore.setState({ ids: ['p1'] } as never)
})
afterEach(async () => {
  if (root) await act(async () => root!.unmount())
  root = null
  document.body.innerHTML = ''
})

describe('模型菜单（#2900）', () => {
  it('选中一个型号：写进 aiStore，菜单收起，焦点回到输入框', async () => {
    await mount()
    await openMenu()
    expect(menu()).toBeTruthy()
    await pick('ds-reason')
    expect(useAiStore.getState().models['p_ds']).toBe('ds-reason')
    expect(menu()).toBeNull()
    expect(document.activeElement).toBe(input())
  })

  it('按 Esc 收起菜单，焦点回到输入框', async () => {
    await mount()
    await openMenu()
    expect(menu()).toBeTruthy()
    await act(async () => {
      document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    })
    await settle()
    expect(menu()).toBeNull()
    await vi.waitFor(() => expect(document.activeElement).toBe(input()))
  })
})

describe('开关一次模型菜单之后发送（#2899）', () => {
  it('选好型号、输入、单击发送：一次点击就发出一次请求', async () => {
    await mount()
    await openMenu()
    await pick('ds-reason')
    await typeText('把线条加粗')
    await act(async () => q('[data-ai-send="send"]')!.click())
    await settle()
    expect(aiRun).toHaveBeenCalledOnce()
    expect(input().value).toBe('')
  })
})
